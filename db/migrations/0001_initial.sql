-- 0001_initial.sql: the lead-gen database, first version (Gate S step 5, 13 Oct 2026).
--
-- Applied once by scripts/migrate.sh, in one transaction, as postgres, who owns
-- everything here. Never edit this file after it has been applied: migrate.sh
-- refuses to run if its checksum changes. Changes go in a new numbered file.
--
-- Rules for every table (STATUS.md decisions, 12 and 13 Oct 2026):
--   * The data login, leadgen_app, can read, add and change rows. It can never
--     delete, truncate, create, alter or drop anything.
--   * Its add and change rights are granted column by column. They leave out
--     every id, every parent id, every column of a two-part key and every date
--     the database sets, so it can never choose or change an id. Upserts set
--     only columns it may change, so they still work.
--   * Ids are GENERATED ALWAYS identity columns. Nothing is deleted, so no id is
--     ever reused. (Rolled-back inserts leave gaps in the numbers; that's normal.)
--   * Keys that can start empty (companies.domain, contacts.email,
--     contacts.full_name) can be filled in once, never changed or cleared,
--     except by postgres.
--   * One standard format per kind of value, enforced by the types below.
--   * Money is numeric, never float.
--   * Foreign keys are plain, with no cascade: a clean-up has to delete on
--     purpose, children first.
--   * Functions run with the caller's own rights (SECURITY INVOKER). Only the
--     data login can run them.
--   * Every table and function grants its own rights here, in the migration
--     that creates it.
--
-- Needs Postgres 17 or later.


-- ============================================================================
-- Formats
-- ============================================================================

-- Web domain: lowercase, no scheme, no www., no path or port. Example: acme-coatings.ca
CREATE DOMAIN web_domain AS text
  CHECK (length(VALUE) <= 253
         AND VALUE ~ '^([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]([a-z0-9-]{0,61}[a-z0-9])?$'
         AND VALUE !~ '^www\.');

-- Email: lowercase throughout. Example: pat.lee@acme-coatings.ca
CREATE DOMAIN email_address AS text
  CHECK (length(VALUE) <= 254
         AND VALUE = lower(VALUE)
         AND VALUE ~ '^[^@[:space:]]+@([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]([a-z0-9-]{0,61}[a-z0-9])?$');

-- Phone: E.164, a plus sign then up to 15 digits. Example: +14165550100
CREATE DOMAIN phone_number AS text
  CHECK (VALUE ~ '^\+[1-9][0-9]{1,14}$');

-- Extension: digits only, kept in its own column because E.164 has no room for one.
CREATE DOMAIN phone_extension AS text
  CHECK (VALUE ~ '^[0-9]{1,6}$');

-- Canadian postal code: capitals with one space. Example: M5V 3L9
CREATE DOMAIN postal_code_ca AS text
  CHECK (VALUE ~ '^[A-Z][0-9][A-Z] [0-9][A-Z][0-9]$');

-- Two-letter codes. Examples: CA, ON
CREATE DOMAIN country_code AS text
  CHECK (VALUE ~ '^[A-Z]{2}$');
CREATE DOMAIN province_code AS text
  CHECK (VALUE ~ '^[A-Z]{2}$');

-- Short codes for sources, services, profiles and units. Example: npri
CREATE DOMAIN slug AS text
  CHECK (VALUE ~ '^[a-z0-9][a-z0-9_-]{0,62}$');

-- The one way names are compared: lowercase; every run of anything that isn't a
-- letter or digit becomes one space; trimmed; empty becomes NULL.
--   '  Dr. JOHN  o''Brien-Smith '  ->  'dr john o brien smith'
-- The database computes every name key with this, so n8n can't normalise a name
-- differently.
CREATE FUNCTION normalise_name(p_name text) RETURNS text
  LANGUAGE sql IMMUTABLE STRICT PARALLEL SAFE SECURITY INVOKER
AS $$
  SELECT nullif(btrim(regexp_replace(lower(p_name), '[^[:alnum:]]+', ' ', 'g')), '')
$$;

-- Keys that can start empty: filled in once, never changed or cleared afterwards.
-- The trigger names the columns it guards. postgres (Daniel) can still correct
-- a value by hand.
CREATE FUNCTION keep_keys_once_set() RETURNS trigger
  LANGUAGE plpgsql SECURITY INVOKER
AS $$
DECLARE
  key_column text;
  old_value  jsonb;
BEGIN
  IF (SELECT r.rolsuper FROM pg_roles r WHERE r.rolname = current_user) THEN
    RETURN NEW;
  END IF;
  FOREACH key_column IN ARRAY TG_ARGV LOOP
    old_value := to_jsonb(OLD) -> key_column;
    IF old_value <> 'null'::jsonb
       AND old_value IS DISTINCT FROM (to_jsonb(NEW) -> key_column) THEN
      RAISE EXCEPTION '%.% is already set, so it can''t be changed or cleared',
        TG_TABLE_NAME, key_column
        USING ERRCODE = 'check_violation';
    END IF;
  END LOOP;
  RETURN NEW;
END
$$;


-- ============================================================================
-- Server settings (contract section 2). Read-only to the data login; only
-- Daniel changes them, as postgres.
-- ============================================================================

CREATE TABLE settings (
  id                       boolean PRIMARY KEY DEFAULT true CHECK (id),  -- one row only
  max_spend_per_search_usd numeric(10,2) NOT NULL CHECK (max_spend_per_search_usd >= 0),
  dry_run_cap_usd          numeric(10,2) NOT NULL CHECK (dry_run_cap_usd >= 0),
  allowed_countries        text[] NOT NULL,
  allowed_provinces        text[] NOT NULL,
  CONSTRAINT settings_dry_run_cap_within_limit
    CHECK (dry_run_cap_usd <= max_spend_per_search_usd),
  CONSTRAINT settings_countries_are_codes
    CHECK (array_position(allowed_countries, NULL) IS NULL
           AND array_to_string(allowed_countries, ',') ~ '^[A-Z]{2}(,[A-Z]{2})*$'),
  CONSTRAINT settings_provinces_are_codes
    CHECK (array_position(allowed_provinces, NULL) IS NULL
           AND array_to_string(allowed_provinces, ',') ~ '^[A-Z]{2}(,[A-Z]{2})*$')
);

INSERT INTO settings (max_spend_per_search_usd, dry_run_cap_usd, allowed_countries, allowed_provinces)
VALUES (10.00, 1.00, ARRAY['CA'], ARRAY['ON'])
ON CONFLICT (id) DO NOTHING;

GRANT SELECT ON settings TO leadgen_app;


-- The centres a request may name. Map points come in Phase 0 from a named
-- source (review P18); a point and its source are set together or not at all.
CREATE TABLE centres (
  name            text PRIMARY KEY,                -- exactly as a request names it: 'Toronto, ON'
  city            text NOT NULL,
  province        province_code NOT NULL,
  country         country_code NOT NULL,
  list_order      smallint NOT NULL UNIQUE CHECK (list_order > 0),  -- order in error messages
  latitude        numeric(9,6) CHECK (latitude BETWEEN -90 AND 90),
  longitude       numeric(9,6) CHECK (longitude BETWEEN -180 AND 180),
  location_source text CHECK (btrim(location_source) <> ''),
  CONSTRAINT centres_name_is_city_and_province CHECK (name = city || ', ' || province),
  CONSTRAINT centres_point_complete
    CHECK (num_nulls(latitude, longitude, location_source) IN (0, 3))
);

INSERT INTO centres (name, city, province, country, list_order) VALUES
  ('Toronto, ON',     'Toronto',     'ON', 'CA', 1),
  ('Mississauga, ON', 'Mississauga', 'ON', 'CA', 2),
  ('Hamilton, ON',    'Hamilton',    'ON', 'CA', 3),
  ('Kitchener, ON',   'Kitchener',   'ON', 'CA', 4),
  ('London, ON',      'London',      'ON', 'CA', 5),
  ('Ottawa, ON',      'Ottawa',      'ON', 'CA', 6)
ON CONFLICT (name) DO NOTHING;

GRANT SELECT ON centres TO leadgen_app;


-- ============================================================================
-- Run log (review M8, M9): one row per search request, accepted or not.
-- A rejected request still gets a row: the raw request is kept exactly as sent
-- (any JSON, even one that isn't an object), and the checked fields stay blank
-- unless they passed the check.
-- ============================================================================

CREATE TABLE searches (
  search_id                bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  request                  jsonb NOT NULL,
  profile                  slug,
  country                  country_code,
  centre                   text REFERENCES centres (name),
  radius_km                integer CHECK (radius_km BETWEEN 1 AND 500),
  province                 province_code,
  segments                 text[] CHECK (cardinality(segments) >= 1
                                         AND array_position(segments, NULL) IS NULL),
  spend_cap_usd            numeric CHECK (spend_cap_usd >= 0),  -- as sent, never rounded up
  max_contacts_per_company smallint CHECK (max_contacts_per_company BETWEEN 1 AND 5),
  dry_run                  boolean,
  status                   text NOT NULL
                           CHECK (status IN ('running', 'completed', 'failed', 'rejected')),
  errors                   jsonb,  -- rejected: [{"field": ..., "message": ...}, ...]
  counts                   jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(counts) = 'object'),
  failure_summary          text,
  n8n_execution_id         text,
  started_at               timestamptz NOT NULL DEFAULT now(),
  finished_at              timestamptz,
  CONSTRAINT searches_accepted_has_request CHECK (
    status NOT IN ('running', 'completed')
    OR (profile IS NOT NULL AND country IS NOT NULL AND segments IS NOT NULL
        AND spend_cap_usd IS NOT NULL AND max_contacts_per_company IS NOT NULL
        AND dry_run IS NOT NULL
        AND ((centre IS NOT NULL AND radius_km IS NOT NULL AND province IS NULL)
             OR (centre IS NULL AND radius_km IS NULL AND province IS NOT NULL)))),
  CONSTRAINT searches_rejected_has_errors CHECK (
    status <> 'rejected'
    OR (errors IS NOT NULL AND jsonb_typeof(errors) = 'array' AND errors <> '[]'::jsonb)),
  CONSTRAINT searches_finished_has_end CHECK (status = 'running' OR finished_at IS NOT NULL),
  CONSTRAINT searches_end_after_start CHECK (finished_at >= started_at)
);

-- Status rule: a search starts as running, rejected or failed. Running can become
-- completed or failed; a finished status never changes. With the request fields
-- written only once (see the grants), this means a dry run can't become a full
-- run and a rejected request can never spend.
CREATE FUNCTION searches_status_rule() RETURNS trigger
  LANGUAGE plpgsql SECURITY INVOKER
AS $$
BEGIN
  IF (SELECT r.rolsuper FROM pg_roles r WHERE r.rolname = current_user) THEN
    RETURN NEW;  -- postgres (Daniel) can correct a row by hand
  END IF;
  IF TG_OP = 'INSERT' THEN
    IF NEW.status NOT IN ('running', 'rejected', 'failed') THEN
      RAISE EXCEPTION 'A new search starts as running, rejected or failed, not %', NEW.status
        USING ERRCODE = 'check_violation';
    END IF;
  ELSIF NEW.status IS DISTINCT FROM OLD.status
        AND NOT (OLD.status = 'running' AND NEW.status IN ('completed', 'failed')) THEN
    RAISE EXCEPTION 'Search % can''t go from % to %', OLD.search_id, OLD.status, NEW.status
      USING ERRCODE = 'check_violation';
  END IF;
  RETURN NEW;
END
$$;

CREATE TRIGGER searches_status_rule
  BEFORE INSERT OR UPDATE OF status ON searches
  FOR EACH ROW EXECUTE FUNCTION searches_status_rule();

GRANT SELECT ON searches TO leadgen_app;
GRANT INSERT (request, profile, country, centre, radius_km, province, segments, spend_cap_usd,
              max_contacts_per_company, dry_run, status, errors, counts, failure_summary,
              n8n_execution_id, finished_at)
  ON searches TO leadgen_app;
GRANT UPDATE (status, counts, failure_summary, finished_at)
  ON searches TO leadgen_app;


-- ============================================================================
-- Companies and where they were found
-- ============================================================================

-- One row per company. A company's location comes from the first source that
-- found it; later sources fill blanks only (save_company). Matching companies
-- with no website (review P12) is decided at gate 0: name_key and postal_code
-- are kept now so that rule needs no backfill. The merge column comes with that
-- rule, in a new migration. No unique rule on name or postal code yet.
CREATE TABLE companies (
  company_id       bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  name             text NOT NULL CHECK (btrim(name) <> ''),
  name_key         text NOT NULL GENERATED ALWAYS AS (normalise_name(name)) STORED,
  domain           web_domain UNIQUE,         -- unique where present
  main_phone       phone_number,
  city             text,
  province         province_code,
  country          country_code,
  postal_code      postal_code_ca,
  employees        integer CHECK (employees >= 0),
  revenue          numeric(14,2) CHECK (revenue >= 0),  -- never estimated
  revenue_currency text CHECK (revenue_currency ~ '^[A-Z]{3}$'),
  ownership        text CHECK (ownership IN ('independent', 'multinational')),  -- blank = unknown
  first_found_at   timestamptz NOT NULL DEFAULT now(),
  last_seen_at     timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT companies_revenue_has_currency CHECK ((revenue IS NULL) = (revenue_currency IS NULL)),
  CONSTRAINT companies_postal_code_is_canadian
    CHECK (postal_code IS NULL OR country IS NOT DISTINCT FROM 'CA')
);

CREATE INDEX companies_name_key ON companies (name_key);
CREATE INDEX companies_postal_code ON companies (postal_code);

CREATE TRIGGER companies_domain_set_once
  BEFORE UPDATE OF domain ON companies
  FOR EACH ROW EXECUTE FUNCTION keep_keys_once_set('domain');

GRANT SELECT ON companies TO leadgen_app;
GRANT INSERT (name, domain, main_phone, city, province, country, postal_code,
              employees, revenue, revenue_currency, ownership)
  ON companies TO leadgen_app;
GRANT UPDATE (name, domain, main_phone, city, province, country, postal_code,
              employees, revenue, revenue_currency, ownership, last_seen_at)
  ON companies TO leadgen_app;


-- Where each company was found, and when. One source record belongs to one
-- company. Each keeps the name and address as the source wrote them, so
-- plant-level detail (NPRI lists plants) isn't lost.
CREATE TABLE company_sources (
  company_source_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  company_id        bigint NOT NULL REFERENCES companies,
  source            slug NOT NULL,
  source_record_id  text NOT NULL CHECK (btrim(source_record_id) <> ''),  -- the source's own id, or the URL
  source_url        text,
  name_as_found     text NOT NULL CHECK (btrim(name_as_found) <> ''),
  street            text,
  city              text,
  province          province_code,
  postal_code       postal_code_ca,
  country           country_code,
  first_search_id   bigint REFERENCES searches,
  first_found_at    timestamptz NOT NULL DEFAULT now(),
  last_seen_at      timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT company_sources_one_company_per_record UNIQUE (source, source_record_id),
  CONSTRAINT company_sources_postal_code_is_canadian
    CHECK (postal_code IS NULL OR country IS NOT DISTINCT FROM 'CA')
);

CREATE INDEX company_sources_company ON company_sources (company_id);

GRANT SELECT ON company_sources TO leadgen_app;
GRANT INSERT (company_id, source, source_record_id, source_url, name_as_found,
              street, city, province, postal_code, country, first_search_id)
  ON company_sources TO leadgen_app;
GRANT UPDATE (source_url, name_as_found, street, city, province, postal_code, country, last_seen_at)
  ON company_sources TO leadgen_app;


-- The AI check's verdict per company, profile and model. Any verdict except
-- unclear must carry the quote and page it relied on.
CREATE TABLE classifications (
  classification_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  company_id        bigint NOT NULL REFERENCES companies,
  profile           slug NOT NULL,
  model             text NOT NULL CHECK (btrim(model) <> ''),  -- exact model version
  verdict           text NOT NULL
                    CHECK (verdict IN ('formulator', 'applicator', 'distributor', 'unclear')),
  segment           slug,
  confidence        numeric(4,3) NOT NULL CHECK (confidence BETWEEN 0 AND 1),
  quote             text,
  page_url          text,
  search_id         bigint REFERENCES searches,
  classified_at     timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT classifications_one_per_company_profile_model UNIQUE (company_id, profile, model),
  CONSTRAINT classifications_verdict_has_evidence
    CHECK (verdict = 'unclear'
           OR (quote IS NOT NULL AND btrim(quote) <> '' AND page_url IS NOT NULL))
);

GRANT SELECT ON classifications TO leadgen_app;
GRANT INSERT (company_id, profile, model, verdict, segment, confidence, quote, page_url, search_id)
  ON classifications TO leadgen_app;
GRANT UPDATE (verdict, segment, confidence, quote, page_url, search_id, classified_at)
  ON classifications TO leadgen_app;


-- ============================================================================
-- Contacts
--
-- Match rule: two rows are the same person when they have
--   the same company and the same normalised name (name_key), or
--   the same company and the same email.
-- n8n saves contacts with save_contact() (below), which checks both keys and
-- returns a clear outcome instead of failing. The two unique indexes are the
-- backstop if anything skips it.
-- ============================================================================

CREATE TABLE contacts (
  contact_id       bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  company_id       bigint NOT NULL REFERENCES companies,
  full_name        text CHECK (full_name IS NULL OR normalise_name(full_name) IS NOT NULL),
  name_key         text GENERATED ALWAYS AS (normalise_name(full_name)) STORED,
  title            text,
  title_group      text CHECK (title_group IN ('technical', 'purchasing', 'owner')),
  email            email_address,
  email_status     text NOT NULL DEFAULT 'none'
                   CHECK (email_status IN ('verified', 'unverified', 'none')),
  direct_phone     phone_number,
  direct_phone_ext phone_extension,
  source           slug NOT NULL,
  source_url       text,
  casl_basis       text CHECK (casl_basis IN ('published', 'vendor')),
  first_found_at   timestamptz NOT NULL DEFAULT now(),
  last_seen_at     timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT contacts_name_or_email CHECK (full_name IS NOT NULL OR email IS NOT NULL),
  CONSTRAINT contacts_email_status_matches CHECK ((email IS NULL) = (email_status = 'none')),
  CONSTRAINT contacts_casl_basis_with_email CHECK (email IS NULL OR casl_basis IS NOT NULL),
  CONSTRAINT contacts_extension_needs_phone CHECK (direct_phone_ext IS NULL OR direct_phone IS NOT NULL)
);

CREATE UNIQUE INDEX contacts_match_name  ON contacts (company_id, name_key) WHERE name_key IS NOT NULL;
CREATE UNIQUE INDEX contacts_match_email ON contacts (company_id, email)    WHERE email IS NOT NULL;

COMMENT ON TABLE contacts IS
  'Match rule: same company + same normalised name, or same company + same email. Save through save_contact().';

CREATE TRIGGER contacts_keys_set_once
  BEFORE UPDATE OF full_name, email ON contacts
  FOR EACH ROW EXECUTE FUNCTION keep_keys_once_set('full_name', 'email');

GRANT SELECT ON contacts TO leadgen_app;
GRANT INSERT (company_id, full_name, title, title_group, email, email_status,
              direct_phone, direct_phone_ext, source, source_url, casl_basis)
  ON contacts TO leadgen_app;
GRANT UPDATE (full_name, title, title_group, email, email_status,
              direct_phone, direct_phone_ext, source, source_url, casl_basis, last_seen_at)
  ON contacts TO leadgen_app;


-- ============================================================================
-- Do not contact (review P10). Add-only for the data login; only Daniel removes
-- an entry. Exactly one key per row: an email, a phone (with an optional
-- extension), a domain, or a person (person name + company name, together).
-- No foreign keys, so an entry outlives what it blocks and can be added before
-- the company is ever found. Same formats as contacts and companies, and the
-- same normalise_name(), so matching compares like with like.
-- A phone entry without an extension blocks every extension on that number;
-- with one, only that extension. save_company() and save_contact() refuse to
-- save anyone on this list (outcome 'blocked').
-- ============================================================================

CREATE TABLE do_not_contact (
  dnc_id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  email            email_address,
  phone            phone_number,
  phone_ext        phone_extension,
  domain           web_domain,
  person_name      text CHECK (person_name IS NULL OR normalise_name(person_name) IS NOT NULL),
  company_name     text CHECK (company_name IS NULL OR normalise_name(company_name) IS NOT NULL),
  person_name_key  text GENERATED ALWAYS AS (normalise_name(person_name)) STORED,
  company_name_key text GENERATED ALWAYS AS (normalise_name(company_name)) STORED,
  reason           text,
  added_by         slug NOT NULL,  -- who or what added it, e.g. daniel, sheet, reply
  added_at         timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT dnc_exactly_one_key CHECK (num_nonnulls(email, phone, domain, person_name) = 1),
  CONSTRAINT dnc_person_needs_company CHECK ((person_name IS NULL) = (company_name IS NULL)),
  CONSTRAINT dnc_extension_needs_phone CHECK (phone_ext IS NULL OR phone IS NOT NULL)
);

-- Each key once, so adding the same entry again (ON CONFLICT DO NOTHING) changes nothing.
CREATE UNIQUE INDEX dnc_email  ON do_not_contact (email) WHERE email IS NOT NULL;
CREATE UNIQUE INDEX dnc_phone  ON do_not_contact (phone, coalesce(phone_ext::text, '')) WHERE phone IS NOT NULL;
CREATE UNIQUE INDEX dnc_domain ON do_not_contact (domain) WHERE domain IS NOT NULL;
CREATE UNIQUE INDEX dnc_person ON do_not_contact (person_name_key, company_name_key) WHERE person_name IS NOT NULL;

GRANT SELECT ON do_not_contact TO leadgen_app;
GRANT INSERT (email, phone, phone_ext, domain, person_name, company_name, reason, added_by)
  ON do_not_contact TO leadgen_app;


-- ============================================================================
-- Spend (review P8, decision B): one row per paid call.
--
-- n8n can't hold a database lock while it waits on an outside service, so each
-- paid call is two add-only rows:
--   spend         written BEFORE the call: the hold (the most the call can cost)
--   spend_actual  written AFTER the call: what it really cost
-- The cap check runs on every insert into spend (trigger below), locked per
-- search, so calls running side by side take turns. reserve_spend() is the
-- normal way in. Money already spent is never refused: spend_actual has no cap
-- check, and an actual above its hold is recorded in full. A call that crashed
-- before its actual was recorded keeps its hold, so the cap errs on the safe side.
--
-- For now n8n says the hold and the free-tier flag. Before the first paid call,
-- the prices migration moves both into the database (STATUS.md open item 15).
-- ============================================================================

CREATE TABLE spend (
  spend_id   bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  search_id  bigint NOT NULL REFERENCES searches,
  service    slug NOT NULL,          -- gemini, brave, the contact finder, the email verifier
  operation  slug NOT NULL,          -- what the call was for, e.g. classify, find_website
  company_id bigint REFERENCES companies,
  contact_id bigint REFERENCES contacts,
  hold_usd   numeric(12,6) NOT NULL CHECK (hold_usd >= 0),
  hold_basis text NOT NULL CHECK (btrim(hold_basis) <> ''),  -- how the hold was worked out
  free_tier  boolean NOT NULL DEFAULT false,
  held_at    timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT spend_free_tier_holds_nothing CHECK (free_tier = (hold_usd = 0))
);

CREATE INDEX spend_search ON spend (search_id);

CREATE TABLE spend_actual (
  spend_id    bigint PRIMARY KEY REFERENCES spend,  -- written once per call
  cost_usd    numeric(12,6) NOT NULL CHECK (cost_usd >= 0),
  units       numeric(14,4) NOT NULL CHECK (units >= 0),
  unit        slug NOT NULL,                        -- tokens, credits, requests
  cost_basis  text NOT NULL CHECK (btrim(cost_basis) <> ''),
  recorded_at timestamptz NOT NULL DEFAULT now()
);

-- Per search: actual spend, holds not yet settled, and the committed total the
-- cap check uses (actual costs plus open holds).
CREATE VIEW search_spend WITH (security_invoker = true) AS
SELECT s.search_id,
       count(*)                                                       AS calls,
       count(*) FILTER (WHERE a.spend_id IS NULL)                     AS open_holds,
       coalesce(sum(s.hold_usd) FILTER (WHERE a.spend_id IS NULL), 0) AS open_holds_usd,
       coalesce(sum(a.cost_usd), 0)                                   AS actual_usd,
       coalesce(sum(coalesce(a.cost_usd, s.hold_usd)), 0)             AS committed_usd
FROM spend s
LEFT JOIN spend_actual a ON a.spend_id = s.spend_id
GROUP BY s.search_id;

-- A search's spend limit, read from settings at the time of the call: the lower
-- of the request's cap and max_spend_per_search_usd, and on a dry run also
-- dry_run_cap_usd. The request's cap and dry-run flag are written once, when the
-- search is added, so nothing n8n writes later can lift the limit.
CREATE FUNCTION spend_limit_usd(p_search_id bigint) RETURNS numeric
  LANGUAGE plpgsql STABLE SECURITY INVOKER
AS $$
DECLARE
  v_cap     numeric;
  v_dry_run boolean;
  v_max     numeric;
  v_dry_cap numeric;
BEGIN
  SELECT s.spend_cap_usd, s.dry_run INTO v_cap, v_dry_run
    FROM searches s WHERE s.search_id = p_search_id;
  IF NOT FOUND THEN
    RAISE EXCEPTION 'Search % doesn''t exist', p_search_id USING ERRCODE = 'no_data_found';
  END IF;
  IF v_cap IS NULL OR v_dry_run IS NULL THEN
    RAISE EXCEPTION 'Search % has no spend cap or dry-run flag, so it can''t spend', p_search_id
      USING ERRCODE = 'LG002';
  END IF;
  SELECT st.max_spend_per_search_usd, st.dry_run_cap_usd INTO STRICT v_max, v_dry_cap
    FROM settings st;
  RETURN least(v_cap, v_max, CASE WHEN v_dry_run THEN v_dry_cap END);
END
$$;

-- The cap check, on every insert into spend. Error codes:
--   LG001  the hold doesn't fit under the limit (nothing written)
--   LG002  the search isn't running, so it can't spend
CREATE FUNCTION spend_check_cap() RETURNS trigger
  LANGUAGE plpgsql SECURITY INVOKER
AS $$
DECLARE
  v_status    text;
  v_limit     numeric;
  v_committed numeric;
BEGIN
  -- Lock this search's row until the transaction ends: calls for the same
  -- search take turns from here.
  SELECT s.status INTO v_status
    FROM searches s WHERE s.search_id = NEW.search_id
    FOR NO KEY UPDATE;
  IF NOT FOUND THEN
    RAISE EXCEPTION 'Search % doesn''t exist', NEW.search_id USING ERRCODE = 'foreign_key_violation';
  END IF;
  IF v_status <> 'running' THEN
    RAISE EXCEPTION 'Search % is %, so it can''t spend', NEW.search_id, v_status
      USING ERRCODE = 'LG002';
  END IF;
  IF NEW.free_tier THEN
    RETURN NEW;  -- costs nothing, so allowed even at the limit; still recorded
  END IF;
  v_limit := spend_limit_usd(NEW.search_id);
  SELECT coalesce((SELECT ss.committed_usd FROM search_spend ss WHERE ss.search_id = NEW.search_id), 0)
    INTO v_committed;
  IF v_committed + NEW.hold_usd > v_limit THEN
    RAISE EXCEPTION 'Spend cap reached for search %: US$% committed of US$%, this call needs US$%',
      NEW.search_id, v_committed, v_limit, NEW.hold_usd
      USING ERRCODE = 'LG001';
  END IF;
  RETURN NEW;
END
$$;

CREATE TRIGGER spend_check_cap
  BEFORE INSERT ON spend
  FOR EACH ROW EXECUTE FUNCTION spend_check_cap();

-- Before every call to a metered service (Gemini, Brave, the contact finder,
-- the email verifier): ask for a hold. Returns allowed with the new spend_id,
-- or not allowed with the reason and nothing written. A free-tier call: hold 0
-- and p_free_tier true; it still gets a row, so monthly free-tier use can be
-- added up from spend_actual.units.
CREATE FUNCTION reserve_spend(
  p_search_id  bigint,
  p_service    text,
  p_operation  text,
  p_hold_usd   numeric,
  p_hold_basis text,
  p_free_tier  boolean DEFAULT false,
  p_company_id bigint  DEFAULT NULL,
  p_contact_id bigint  DEFAULT NULL)
RETURNS TABLE (allowed boolean, spend_id bigint, limit_usd numeric, committed_usd numeric, reason text)
  LANGUAGE plpgsql VOLATILE SECURITY INVOKER
AS $$
#variable_conflict use_column
DECLARE
  v_spend_id bigint;
BEGIN
  BEGIN
    INSERT INTO spend (search_id, service, operation, company_id, contact_id,
                       hold_usd, hold_basis, free_tier)
    VALUES (p_search_id, p_service, p_operation, p_company_id, p_contact_id,
            p_hold_usd, p_hold_basis, p_free_tier)
    RETURNING spend.spend_id INTO v_spend_id;
  EXCEPTION
    WHEN SQLSTATE 'LG001' THEN
      RETURN QUERY SELECT false, NULL::bigint, spend_limit_usd(p_search_id),
        coalesce((SELECT ss.committed_usd FROM search_spend ss WHERE ss.search_id = p_search_id), 0),
        SQLERRM;
      RETURN;
    WHEN SQLSTATE 'LG002' THEN
      RETURN QUERY SELECT false, NULL::bigint, NULL::numeric, NULL::numeric, SQLERRM;
      RETURN;
  END;
  RETURN QUERY SELECT true, v_spend_id, spend_limit_usd(p_search_id),
    (SELECT ss.committed_usd FROM search_spend ss WHERE ss.search_id = p_search_id),
    NULL::text;
END
$$;

GRANT SELECT ON spend, spend_actual, search_spend TO leadgen_app;
GRANT INSERT (search_id, service, operation, company_id, contact_id, hold_usd, hold_basis, free_tier)
  ON spend TO leadgen_app;
GRANT INSERT (spend_id, cost_usd, units, unit, cost_basis)
  ON spend_actual TO leadgen_app;


-- ============================================================================
-- Paid lookups cache. Every row has an expiry. Reads go through
-- lookups_cache_current, which hides expired rows, and a refresh overwrites the
-- row, so nothing in the pipeline ever needs to delete. The cost lives in the
-- linked spend row, not here.
-- ============================================================================

CREATE TABLE lookups_cache (
  lookup_id  bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  provider   slug NOT NULL,
  query      jsonb NOT NULL,
  -- md5 of the query in jsonb's one fixed text form (keys in a fixed order, no
  -- extra spaces), so the same lookup always matches its cache row. md5 is fine
  -- here: it's a lookup key, not a security check.
  query_hash text NOT NULL GENERATED ALWAYS AS (md5(query::text)) STORED,
  result     jsonb NOT NULL,
  spend_id   bigint REFERENCES spend,  -- the paid call that produced this result
  fetched_at timestamptz NOT NULL DEFAULT now(),
  expires_at timestamptz NOT NULL,
  CONSTRAINT lookups_cache_one_row_per_query UNIQUE (provider, query_hash),
  CONSTRAINT lookups_cache_expires_after_fetch CHECK (expires_at > fetched_at)
);

CREATE VIEW lookups_cache_current WITH (security_invoker = true) AS
SELECT * FROM lookups_cache WHERE expires_at > now();

GRANT SELECT ON lookups_cache, lookups_cache_current TO leadgen_app;
GRANT INSERT (provider, query, result, spend_id, expires_at)
  ON lookups_cache TO leadgen_app;
GRANT UPDATE (result, spend_id, fetched_at, expires_at)
  ON lookups_cache TO leadgen_app;


-- ============================================================================
-- Each company's stage in a search, so a stopped run can resume.
-- ============================================================================

CREATE TABLE stage_status (
  search_id  bigint NOT NULL REFERENCES searches,
  company_id bigint NOT NULL REFERENCES companies,
  stage      text NOT NULL CHECK (stage IN ('discover', 'classify', 'find_people', 'verify_rank')),
  state      text NOT NULL CHECK (state IN ('pending', 'done', 'set_aside')),
  reason     text,
  updated_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (search_id, company_id),
  CONSTRAINT stage_status_set_aside_has_reason
    CHECK (state <> 'set_aside' OR (reason IS NOT NULL AND btrim(reason) <> ''))
);

GRANT SELECT ON stage_status TO leadgen_app;
GRANT INSERT (search_id, company_id, stage, state, reason) ON stage_status TO leadgen_app;
GRANT UPDATE (stage, state, reason, updated_at) ON stage_status TO leadgen_app;


-- ============================================================================
-- Error log (review M8, M10): the full detail of every system failure. Alerts
-- carry only a short, redacted message. Add-only for the data login. The full
-- text can hold personal data, so its retention is on the P7 list for gate 0.
-- ============================================================================

CREATE TABLE error_log (
  error_id      bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  occurred_at   timestamptz NOT NULL DEFAULT now(),
  workflow_id   text,
  workflow_name text,
  node_name     text,
  execution_id  text,
  search_id     bigint REFERENCES searches,
  message       text NOT NULL,
  detail        jsonb,
  logged_at     timestamptz NOT NULL DEFAULT now()
);

GRANT SELECT ON error_log TO leadgen_app;
GRANT INSERT (occurred_at, workflow_id, workflow_name, node_name, execution_id,
              search_id, message, detail)
  ON error_log TO leadgen_app;


-- ============================================================================
-- Saving companies and contacts. Both lock first, so two saves of the same
-- company or person take turns. Both refuse anyone on the do-not-contact list
-- and write nothing (outcome 'blocked'), so an opted-out person or company is
-- never collected again. Outcomes:
--   added      a new row
--   updated    matched an existing row and updated it
--   set_aside  nothing written; the reason says why (a handled path, not a crash).
--              Also for a bad value from a source (format rule, missing required
--              value): the reason starts 'bad value:'. Unique violations stay loud.
--   blocked    nothing written; on the do-not-contact list
-- ============================================================================

-- A company as found in one source record. Matches on source + record id first,
-- then on domain. A matched company keeps its stored name and location; this
-- save fills blanks only, and adds or refreshes the source row.
CREATE FUNCTION save_company(
  p_source           text,
  p_source_record_id text,
  p_name_as_found    text,
  p_name             text    DEFAULT NULL,  -- the company's name; defaults to the name as found
  p_domain           text    DEFAULT NULL,
  p_main_phone       text    DEFAULT NULL,
  p_source_url       text    DEFAULT NULL,
  p_street           text    DEFAULT NULL,
  p_city             text    DEFAULT NULL,
  p_province         text    DEFAULT NULL,
  p_postal_code      text    DEFAULT NULL,
  p_country          text    DEFAULT NULL,
  p_employees        integer DEFAULT NULL,
  p_revenue          numeric DEFAULT NULL,
  p_revenue_currency text    DEFAULT NULL,
  p_ownership        text    DEFAULT NULL,
  p_search_id        bigint  DEFAULT NULL)
RETURNS TABLE (company_id bigint, outcome text, reason text)
  LANGUAGE plpgsql VOLATILE SECURITY INVOKER
AS $$
#variable_conflict use_column
DECLARE
  v_by_record bigint;
  v_by_domain bigint;
  v_target    bigint;
  v_old       companies%ROWTYPE;
  v_blocked   text;
  v_outcome   text;
BEGIN
  -- Company saves take turns (each is quick), so two saves of the same company
  -- can't both add it. A company that doesn't exist yet has no row to lock.
  PERFORM pg_advisory_xact_lock(54420, 2);

  SELECT cs.company_id INTO v_by_record
    FROM company_sources cs
   WHERE cs.source = p_source AND cs.source_record_id = p_source_record_id;
  IF p_domain IS NOT NULL THEN
    SELECT c.company_id INTO v_by_domain FROM companies c WHERE c.domain = p_domain;
  END IF;
  v_target := coalesce(v_by_record, v_by_domain);
  IF v_target IS NOT NULL THEN
    SELECT * INTO v_old FROM companies c WHERE c.company_id = v_target;
  END IF;

  -- Do not contact: a company is listed by its domain or its main phone.
  IF EXISTS (SELECT 1 FROM do_not_contact d WHERE d.domain IN (p_domain, v_old.domain)) THEN
    v_blocked := 'domain is on the do-not-contact list';
  ELSIF EXISTS (SELECT 1 FROM do_not_contact d
                 WHERE d.phone IN (p_main_phone, v_old.main_phone) AND d.phone_ext IS NULL) THEN
    v_blocked := 'main phone is on the do-not-contact list';
  END IF;
  IF v_blocked IS NOT NULL THEN
    RETURN QUERY SELECT v_target, 'blocked'::text, v_blocked;
    RETURN;
  END IF;

  -- Two different companies would be joined: set aside for the P12 merge rule.
  IF v_by_record IS NOT NULL AND v_by_domain IS NOT NULL AND v_by_record <> v_by_domain THEN
    RETURN QUERY SELECT v_by_record, 'set_aside'::text,
      format('domain already belongs to company %s, possible duplicate (P12)', v_by_domain);
    RETURN;
  END IF;
  IF v_by_record IS NOT NULL AND p_domain IS NOT NULL
     AND v_old.domain IS NOT NULL AND v_old.domain <> p_domain THEN
    RETURN QUERY SELECT v_by_record, 'set_aside'::text,
      format('company %s already has a different domain, possible duplicate (P12)', v_by_record);
    RETURN;
  END IF;

  IF v_target IS NULL THEN
    INSERT INTO companies (name, domain, main_phone, city, province, country, postal_code,
                           employees, revenue, revenue_currency, ownership)
    VALUES (coalesce(p_name, p_name_as_found), p_domain, p_main_phone, p_city, p_province,
            p_country, p_postal_code, p_employees, p_revenue, p_revenue_currency, p_ownership)
    RETURNING companies.company_id INTO v_target;
    v_outcome := 'added';
  ELSE
    UPDATE companies c SET
      domain           = coalesce(c.domain, p_domain),
      main_phone       = coalesce(c.main_phone, p_main_phone),
      -- the location is filled as a group, so it never mixes two sources' addresses
      city             = CASE WHEN c.city IS NULL AND c.province IS NULL AND c.postal_code IS NULL
                              THEN p_city ELSE c.city END,
      province         = CASE WHEN c.city IS NULL AND c.province IS NULL AND c.postal_code IS NULL
                              THEN p_province ELSE c.province END,
      postal_code      = CASE WHEN c.city IS NULL AND c.province IS NULL AND c.postal_code IS NULL
                              THEN p_postal_code ELSE c.postal_code END,
      country          = coalesce(c.country, p_country),
      employees        = coalesce(c.employees, p_employees),
      revenue          = CASE WHEN c.revenue IS NULL THEN p_revenue ELSE c.revenue END,
      revenue_currency = CASE WHEN c.revenue IS NULL THEN p_revenue_currency ELSE c.revenue_currency END,
      ownership        = coalesce(c.ownership, p_ownership),
      last_seen_at     = now()
    WHERE c.company_id = v_target;
    v_outcome := 'updated';
  END IF;

  INSERT INTO company_sources AS cs (company_id, source, source_record_id, source_url, name_as_found,
                                     street, city, province, postal_code, country, first_search_id)
  VALUES (v_target, p_source, p_source_record_id, p_source_url, p_name_as_found,
          p_street, p_city, p_province, p_postal_code, p_country, p_search_id)
  ON CONFLICT (source, source_record_id) DO UPDATE SET
    source_url    = EXCLUDED.source_url,
    name_as_found = EXCLUDED.name_as_found,
    street        = EXCLUDED.street,
    city          = EXCLUDED.city,
    province      = EXCLUDED.province,
    postal_code   = EXCLUDED.postal_code,
    country       = EXCLUDED.country,
    last_seen_at  = now();

  RETURN QUERY SELECT v_target, v_outcome, NULL::text;
EXCEPTION
  -- A bad value from a source (a format rule, a missing required value): this
  -- record is set aside with the reason and nothing it wrote is kept, so one bad
  -- record never stops the run. Unique violations and anything else stay loud.
  WHEN check_violation OR not_null_violation OR invalid_text_representation THEN
    RETURN QUERY SELECT coalesce(v_by_record, v_by_domain), 'set_aside'::text,
      'bad value: ' || SQLERRM;
END
$$;

-- A contact at a company. Email is the stronger key: one mailbox at one company
-- is one person (or one role mailbox).
--   neither key matches                      -> added
--   one contact matches, nothing contradicts -> updated (new details replace old;
--                                               a missing email or name is filled in;
--                                               keys never change)
--   email matches one contact, name another  -> set_aside
--   name matches a contact with another email-> set_aside
--   email matches a contact with another name-> updated, stored name kept (noted)
-- An email given without a status is saved as 'unverified'.
CREATE FUNCTION save_contact(
  p_company_id       bigint,
  p_source           text,
  p_full_name        text DEFAULT NULL,
  p_email            text DEFAULT NULL,
  p_email_status     text DEFAULT NULL,
  p_casl_basis       text DEFAULT NULL,
  p_title            text DEFAULT NULL,
  p_title_group      text DEFAULT NULL,
  p_direct_phone     text DEFAULT NULL,
  p_direct_phone_ext text DEFAULT NULL,
  p_source_url       text DEFAULT NULL)
RETURNS TABLE (contact_id bigint, outcome text, reason text)
  LANGUAGE plpgsql VOLATILE SECURITY INVOKER
AS $$
#variable_conflict use_column
DECLARE
  v_name_key text := normalise_name(p_full_name);
  v_company  companies%ROWTYPE;
  v_by_email bigint;
  v_by_name  bigint;
  v_target   bigint;
  v_old      contacts%ROWTYPE;
  v_blocked  text;
  v_note     text;
BEGIN
  -- Lock the company: saves for the same company take turns.
  SELECT * INTO v_company FROM companies c WHERE c.company_id = p_company_id FOR NO KEY UPDATE;
  IF NOT FOUND THEN
    RAISE EXCEPTION 'Company % doesn''t exist', p_company_id USING ERRCODE = 'foreign_key_violation';
  END IF;

  IF p_email IS NOT NULL THEN
    SELECT k.contact_id INTO v_by_email
      FROM contacts k WHERE k.company_id = p_company_id AND k.email = p_email;
  END IF;
  IF v_name_key IS NOT NULL THEN
    SELECT k.contact_id INTO v_by_name
      FROM contacts k WHERE k.company_id = p_company_id AND k.name_key = v_name_key;
  END IF;
  v_target := coalesce(v_by_email, v_by_name);
  IF v_target IS NOT NULL THEN
    SELECT * INTO v_old FROM contacts k WHERE k.contact_id = v_target;
  END IF;

  -- Do not contact: the person by email, direct phone or name at this company,
  -- or their company by its domain (or their email's domain) or main phone.
  IF EXISTS (SELECT 1 FROM do_not_contact d WHERE d.email IN (p_email, v_old.email)) THEN
    v_blocked := 'email is on the do-not-contact list';
  ELSIF EXISTS (SELECT 1 FROM do_not_contact d
                 WHERE (d.phone = p_direct_phone
                        AND (d.phone_ext IS NULL OR d.phone_ext = p_direct_phone_ext))
                    OR (d.phone = v_old.direct_phone
                        AND (d.phone_ext IS NULL OR d.phone_ext = v_old.direct_phone_ext))) THEN
    v_blocked := 'direct phone is on the do-not-contact list';
  ELSIF EXISTS (SELECT 1 FROM do_not_contact d
                 WHERE d.person_name_key IN (v_name_key, v_old.name_key)
                   AND d.company_name_key = v_company.name_key) THEN
    v_blocked := 'this person is on the do-not-contact list';
  ELSIF EXISTS (SELECT 1 FROM do_not_contact d
                 WHERE d.domain IN (v_company.domain,
                                    split_part(p_email, '@', 2),
                                    split_part(v_old.email, '@', 2))) THEN
    v_blocked := 'the company''s domain is on the do-not-contact list';
  ELSIF EXISTS (SELECT 1 FROM do_not_contact d
                 WHERE d.phone = v_company.main_phone AND d.phone_ext IS NULL) THEN
    v_blocked := 'the company''s main phone is on the do-not-contact list';
  END IF;
  IF v_blocked IS NOT NULL THEN
    RETURN QUERY SELECT v_target, 'blocked'::text, v_blocked;
    RETURN;
  END IF;

  IF v_by_email IS NOT NULL AND v_by_name IS NOT NULL AND v_by_email <> v_by_name THEN
    RETURN QUERY SELECT NULL::bigint, 'set_aside'::text,
      format('email matches contact %s, name matches contact %s', v_by_email, v_by_name);
    RETURN;
  END IF;
  IF v_by_email IS NULL AND v_by_name IS NOT NULL
     AND p_email IS NOT NULL AND v_old.email IS NOT NULL THEN
    RETURN QUERY SELECT v_by_name, 'set_aside'::text,
      format('contact %s has this name and a different email', v_by_name);
    RETURN;
  END IF;
  IF v_by_email IS NOT NULL AND v_name_key IS NOT NULL
     AND v_old.name_key IS NOT NULL AND v_old.name_key <> v_name_key THEN
    v_note := 'name differs from the stored name; stored name kept';
  END IF;

  IF v_target IS NULL THEN
    INSERT INTO contacts (company_id, full_name, title, title_group, email, email_status,
                          direct_phone, direct_phone_ext, source, source_url, casl_basis)
    VALUES (p_company_id, p_full_name, p_title, p_title_group, p_email,
            coalesce(p_email_status, CASE WHEN p_email IS NULL THEN 'none' ELSE 'unverified' END),
            p_direct_phone, p_direct_phone_ext, p_source, p_source_url, p_casl_basis)
    RETURNING contacts.contact_id INTO v_target;
    RETURN QUERY SELECT v_target, 'added'::text, NULL::text;
    RETURN;
  END IF;

  UPDATE contacts k SET
    full_name        = coalesce(k.full_name, p_full_name),
    email            = coalesce(k.email, p_email),
    -- an email given without a status is 'unverified'; a stored status is kept
    email_status     = CASE WHEN p_email IS NULL THEN k.email_status
                            ELSE coalesce(p_email_status,
                                          CASE WHEN k.email IS NULL THEN 'unverified'
                                               ELSE k.email_status END) END,
    casl_basis       = coalesce(k.casl_basis, p_casl_basis),
    title            = coalesce(p_title, k.title),
    title_group      = coalesce(p_title_group, k.title_group),
    direct_phone     = CASE WHEN p_direct_phone IS NULL THEN k.direct_phone ELSE p_direct_phone END,
    direct_phone_ext = CASE WHEN p_direct_phone IS NULL THEN k.direct_phone_ext ELSE p_direct_phone_ext END,
    last_seen_at     = now()
  WHERE k.contact_id = v_target;
  RETURN QUERY SELECT v_target, 'updated'::text, v_note;
EXCEPTION
  -- A bad value from a source (a format rule, a missing required value such as
  -- the CASL basis): this record is set aside with the reason and nothing it
  -- wrote is kept, so one bad record never stops the run. Unique violations and
  -- anything else (such as a company that doesn't exist) stay loud.
  WHEN check_violation OR not_null_violation OR invalid_text_representation THEN
    RETURN QUERY SELECT coalesce(v_by_email, v_by_name), 'set_aside'::text,
      'bad value: ' || SQLERRM;
END
$$;


-- ============================================================================
-- Function rights: only the data login can run them (postgres always can).
-- ============================================================================

REVOKE ALL ON ALL FUNCTIONS IN SCHEMA public FROM PUBLIC;
GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA public TO leadgen_app;
