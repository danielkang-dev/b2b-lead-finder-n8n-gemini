-- 0002_phase_2_discover_classify.sql: what Phase 2 needs (Phase 2 step 2, 20 Oct 2026).
--
-- Applied once by scripts/migrate.sh, in one transaction, as postgres. The rules
-- at the top of 0001_initial.sql apply here too: the data login adds and changes
-- rows column by column, never deletes, never chooses an id; functions run with
-- the caller's rights; every table grants its own rights here.
--
-- What it adds (STATUS.md, gate 0 decisions and the Phase 2 plan):
--   * searches.is_test: a marker on test runs, written once (open item 21).
--   * "other" as a fifth verdict (gate 0).
--   * Map points on source records, and on the six centres (open item 26).
--   * The merge rule (P12): a duplicate company is marked as merged into the
--     company that survives; nothing is deleted or renumbered. The website is the
--     company key; with no website, the same name at the same postal code is the
--     same company.
--   * Daniel's own verdicts, ranked above the model's (P14), and current_verdicts.
--   * website_checks: what each website search found (nothing from Brave is kept).
--   * Prices (open items 15 and 28): the database works out every hold from the
--     units of a call and the price for that day, and decides the free tier
--     itself. The data login can no longer write a hold.


-- ============================================================================
-- Test runs (open item 21). Set when the run-log row is added, never changed:
-- reports leave these rows out.
-- ============================================================================

ALTER TABLE searches ADD COLUMN is_test boolean NOT NULL DEFAULT false;

GRANT INSERT (is_test) ON searches TO leadgen_app;


-- ============================================================================
-- "Other" as a fifth verdict (gate 0, 20 Oct 2026). Like every verdict except
-- unclear, it needs its quote and page.
-- ============================================================================

ALTER TABLE classifications DROP CONSTRAINT classifications_verdict_check;
ALTER TABLE classifications ADD CONSTRAINT classifications_verdict_check
  CHECK (verdict IN ('formulator', 'applicator', 'distributor', 'other', 'unclear'));


-- ============================================================================
-- Map points. A source record's point is set together with how exact it is:
--   exact        the source's own map point
--   postal_code  the centre of its postal code
--   city_centre  the centre of its municipality (not exact)
-- ============================================================================

ALTER TABLE company_sources
  ADD COLUMN latitude         numeric(9,6) CHECK (latitude BETWEEN -90 AND 90),
  ADD COLUMN longitude        numeric(9,6) CHECK (longitude BETWEEN -180 AND 180),
  ADD COLUMN location_quality text CHECK (location_quality IN ('exact', 'postal_code', 'city_centre')),
  ADD CONSTRAINT company_sources_point_complete
    CHECK (num_nulls(latitude, longitude, location_quality) IN (0, 3));

GRANT INSERT (latitude, longitude, location_quality) ON company_sources TO leadgen_app;
GRANT UPDATE (latitude, longitude, location_quality) ON company_sources TO leadgen_app;

-- The six centres: each one's CITY point in the Canadian Geographical Names
-- Database (Natural Resources Canada), the same kind of point Phase 0 used for
-- Toronto. Read 14 Oct 2026 (Toronto) and 15 Oct 2026 (the other five).
UPDATE centres SET latitude = 43.741700, longitude = -79.373300,
                   location_source = 'CGNDB FEUZB (NRCan), CITY point, read 14 Oct 2026'
 WHERE name = 'Toronto, ON';
UPDATE centres SET latitude = 43.585660, longitude = -79.657110,
                   location_source = 'CGNDB FEAKO (NRCan), CITY point, read 15 Oct 2026'
 WHERE name = 'Mississauga, ON';
UPDATE centres SET latitude = 43.242778, longitude = -79.989444,
                   location_source = 'CGNDB FEVNS (NRCan), CITY point, read 15 Oct 2026'
 WHERE name = 'Hamilton, ON';
UPDATE centres SET latitude = 43.418611, longitude = -80.472778,
                   location_source = 'CGNDB FEBWC (NRCan), CITY point, read 15 Oct 2026'
 WHERE name = 'Kitchener, ON';
UPDATE centres SET latitude = 42.967500, longitude = -81.232500,
                   location_source = 'CGNDB FCAEN (NRCan), CITY point, read 15 Oct 2026'
 WHERE name = 'London, ON';
UPDATE centres SET latitude = 45.333390, longitude = -75.584290,
                   location_source = 'CGNDB FEVNT (NRCan), CITY point, read 15 Oct 2026'
 WHERE name = 'Ottawa, ON';


-- ============================================================================
-- The merge rule (review P12, gate 0). A duplicate is marked merged_into the
-- company that survives, with the reason; neither id changes and nothing is
-- deleted, so every company_id ever handed out still means the same company
-- (contract section 6). merged_into is set once and never changed; the
-- database stamps merged_at. Saves and lookups follow merges to the survivor
-- (surviving_company).
-- ============================================================================

ALTER TABLE companies
  ADD COLUMN merged_into  bigint REFERENCES companies,
  ADD COLUMN merge_reason text CHECK (btrim(merge_reason) <> ''),
  ADD COLUMN merged_at    timestamptz,
  ADD CONSTRAINT companies_not_merged_into_itself CHECK (merged_into <> company_id),
  ADD CONSTRAINT companies_merge_complete
    CHECK (num_nulls(merged_into, merge_reason, merged_at) IN (0, 3));

CREATE INDEX companies_merged_into ON companies (merged_into);

CREATE TRIGGER companies_merge_set_once
  BEFORE UPDATE OF merged_into, merge_reason ON companies
  FOR EACH ROW EXECUTE FUNCTION keep_keys_once_set('merged_into', 'merge_reason');

-- Stamps merged_at, and refuses a merge into a company that is itself merged
-- (merge into its survivor instead), so a merge never points at a duplicate.
CREATE FUNCTION companies_merge_stamp() RETURNS trigger
  LANGUAGE plpgsql SECURITY INVOKER
AS $$
BEGIN
  IF NEW.merged_into IS NOT NULL AND OLD.merged_into IS NULL THEN
    IF EXISTS (SELECT 1 FROM companies t WHERE t.company_id = NEW.merged_into AND t.merged_into IS NOT NULL) THEN
      RAISE EXCEPTION 'Company % is itself merged, so nothing can be merged into it', NEW.merged_into
        USING ERRCODE = 'check_violation';
    END IF;
    NEW.merged_at := now();
  END IF;
  RETURN NEW;
END
$$;

CREATE TRIGGER companies_merge_stamp
  BEFORE UPDATE OF merged_into ON companies
  FOR EACH ROW EXECUTE FUNCTION companies_merge_stamp();

GRANT UPDATE (merged_into, merge_reason) ON companies TO leadgen_app;

-- The company a company id stands for now: itself, or the company it was
-- merged into (following any later merges of that one).
CREATE FUNCTION surviving_company(p_company_id bigint) RETURNS bigint
  LANGUAGE plpgsql STABLE SECURITY INVOKER
AS $$
DECLARE
  v_id    bigint := p_company_id;
  v_next  bigint;
  v_steps integer := 0;
BEGIN
  LOOP
    SELECT c.merged_into INTO v_next FROM companies c WHERE c.company_id = v_id;
    EXIT WHEN v_next IS NULL;
    v_id := v_next;
    v_steps := v_steps + 1;
    IF v_steps > 50 THEN
      RAISE EXCEPTION 'Merges from company % go more than 50 steps deep', p_company_id;
    END IF;
  END LOOP;
  RETURN v_id;
END
$$;

-- Merge one company into another. The website is the company key, so when only
-- one of the two has a website, that one survives, whichever way round they were
-- given. Two different websites are never merged: set aside. The survivor keeps
-- its name and details and fills its blanks from the duplicate (the location as
-- a group, as in save_company). Outcomes:
--   merged     done; company_id is the survivor
--   unchanged  they were already the same company
--   set_aside  not merged; the reason says why
CREATE FUNCTION merge_company(p_duplicate bigint, p_survivor bigint, p_reason text)
RETURNS TABLE (company_id bigint, outcome text, reason text)
  LANGUAGE plpgsql VOLATILE SECURITY INVOKER
AS $$
#variable_conflict use_column
DECLARE
  d companies%ROWTYPE;  -- the duplicate
  k companies%ROWTYPE;  -- the company that survives
  t companies%ROWTYPE;
BEGIN
  PERFORM pg_advisory_xact_lock(54420, 2);  -- the same lock as company saves

  SELECT * INTO d FROM companies c WHERE c.company_id = surviving_company(p_duplicate) FOR UPDATE;
  SELECT * INTO k FROM companies c WHERE c.company_id = surviving_company(p_survivor) FOR UPDATE;
  IF d.company_id IS NULL OR k.company_id IS NULL THEN
    RAISE EXCEPTION 'Company % or % doesn''t exist', p_duplicate, p_survivor
      USING ERRCODE = 'foreign_key_violation';
  END IF;
  IF d.company_id = k.company_id THEN
    RETURN QUERY SELECT k.company_id, 'unchanged'::text,
      format('company %s is already company %s', p_duplicate, k.company_id);
    RETURN;
  END IF;
  IF d.domain IS NOT NULL AND k.domain IS NOT NULL THEN
    RETURN QUERY SELECT d.company_id, 'set_aside'::text,
      format('companies %s and %s have different websites, so they weren''t merged (P12)',
             d.company_id, k.company_id);
    RETURN;
  END IF;
  IF d.domain IS NOT NULL THEN
    t := d; d := k; k := t;
  END IF;

  UPDATE companies c SET merged_into = k.company_id, merge_reason = p_reason
   WHERE c.company_id = d.company_id;
  UPDATE companies c SET
    main_phone       = coalesce(c.main_phone, d.main_phone),
    city             = CASE WHEN c.city IS NULL AND c.province IS NULL AND c.postal_code IS NULL
                            THEN d.city ELSE c.city END,
    province         = CASE WHEN c.city IS NULL AND c.province IS NULL AND c.postal_code IS NULL
                            THEN d.province ELSE c.province END,
    postal_code      = CASE WHEN c.city IS NULL AND c.province IS NULL AND c.postal_code IS NULL
                            THEN d.postal_code ELSE c.postal_code END,
    country          = coalesce(c.country, d.country),
    employees        = coalesce(c.employees, d.employees),
    revenue          = CASE WHEN c.revenue IS NULL THEN d.revenue ELSE c.revenue END,
    revenue_currency = CASE WHEN c.revenue IS NULL THEN d.revenue_currency ELSE c.revenue_currency END,
    ownership        = coalesce(c.ownership, d.ownership),
    last_seen_at     = now()
  WHERE c.company_id = k.company_id;

  RETURN QUERY SELECT k.company_id, 'merged'::text,
    format('company %s merged into company %s: %s', d.company_id, k.company_id, p_reason);
END
$$;


-- ============================================================================
-- save_company, second version. Changes from 0001 (review P12, gate 0):
--   * every match follows merges to the surviving company;
--   * with no match on source record or website, the same name at the same
--     postal code (as stored, or as any source found it) is the same company,
--     when exactly one company matches;
--   * a source record whose company turns out to have another company's website
--     is merged into that company (the website is the company key), unless it
--     has a different website of its own (set aside, as before);
--   * the source record's map point and how exact it is.
-- ============================================================================

DROP FUNCTION save_company(text, text, text, text, text, text, text, text, text, text, text, text,
                           integer, numeric, text, text, bigint);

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
  p_search_id        bigint  DEFAULT NULL,
  p_latitude         numeric DEFAULT NULL,
  p_longitude        numeric DEFAULT NULL,
  p_location_quality text    DEFAULT NULL)
RETURNS TABLE (company_id bigint, outcome text, reason text)
  LANGUAGE plpgsql VOLATILE SECURITY INVOKER
AS $$
#variable_conflict use_column
DECLARE
  v_by_record bigint;
  v_by_domain bigint;
  v_by_name   bigint;
  v_matches   integer;
  v_target    bigint;
  v_old       companies%ROWTYPE;
  v_blocked   text;
  v_outcome   text;
  v_note      text;
  v_merge     record;
BEGIN
  -- Company saves take turns (each is quick), so two saves of the same company
  -- can't both add it. A company that doesn't exist yet has no row to lock.
  PERFORM pg_advisory_xact_lock(54420, 2);

  SELECT surviving_company(cs.company_id) INTO v_by_record
    FROM company_sources cs
   WHERE cs.source = p_source AND cs.source_record_id = p_source_record_id;
  IF p_domain IS NOT NULL THEN
    SELECT surviving_company(c.company_id) INTO v_by_domain FROM companies c WHERE c.domain = p_domain;
  END IF;

  -- No website to go by: the same name at the same postal code, if exactly one
  -- company has it.
  IF v_by_record IS NULL AND v_by_domain IS NULL AND p_postal_code IS NOT NULL THEN
    SELECT count(DISTINCT m.root), min(m.root) INTO v_matches, v_by_name
      FROM (SELECT surviving_company(c.company_id) AS root
              FROM companies c
             WHERE c.name_key = normalise_name(coalesce(p_name, p_name_as_found))
               AND c.postal_code = p_postal_code
            UNION
            SELECT surviving_company(cs.company_id)
              FROM company_sources cs
             WHERE normalise_name(cs.name_as_found) = normalise_name(p_name_as_found)
               AND cs.postal_code = p_postal_code) m;
    IF v_matches <> 1 THEN
      v_by_name := NULL;
    END IF;
  END IF;

  v_target := coalesce(v_by_record, v_by_domain, v_by_name);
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

  IF v_by_record IS NOT NULL AND v_by_domain IS NOT NULL AND v_by_record <> v_by_domain THEN
    -- This record's company has another company's website: the same company.
    SELECT * INTO v_merge FROM merge_company(v_by_record, v_by_domain,
      format('source record %s %s has the website %s', p_source, p_source_record_id, p_domain));
    IF v_merge.outcome <> 'merged' THEN
      RETURN QUERY SELECT v_by_record, 'set_aside'::text, v_merge.reason;
      RETURN;
    END IF;
    v_target := v_merge.company_id;
    v_note := v_merge.reason;
    SELECT * INTO v_old FROM companies c WHERE c.company_id = v_target;
  ELSIF v_target IS NOT NULL AND p_domain IS NOT NULL
        AND v_old.domain IS NOT NULL AND v_old.domain <> p_domain THEN
    RETURN QUERY SELECT v_target, 'set_aside'::text,
      format('company %s already has a different domain, possible duplicate (P12)', v_target);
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

  -- A record already on file stays with the company it was first saved under
  -- (which may now be merged into v_target).
  INSERT INTO company_sources AS cs (company_id, source, source_record_id, source_url, name_as_found,
                                     street, city, province, postal_code, country, first_search_id,
                                     latitude, longitude, location_quality)
  VALUES (v_target, p_source, p_source_record_id, p_source_url, p_name_as_found,
          p_street, p_city, p_province, p_postal_code, p_country, p_search_id,
          p_latitude, p_longitude, p_location_quality)
  ON CONFLICT (source, source_record_id) DO UPDATE SET
    source_url       = EXCLUDED.source_url,
    name_as_found    = EXCLUDED.name_as_found,
    street           = EXCLUDED.street,
    city             = EXCLUDED.city,
    province         = EXCLUDED.province,
    postal_code      = EXCLUDED.postal_code,
    country          = EXCLUDED.country,
    latitude         = EXCLUDED.latitude,
    longitude        = EXCLUDED.longitude,
    location_quality = EXCLUDED.location_quality,
    last_seen_at     = now();

  RETURN QUERY SELECT v_target, v_outcome, v_note;
EXCEPTION
  -- A bad value from a source (a format rule, a missing required value): this
  -- record is set aside with the reason and nothing it wrote is kept, so one bad
  -- record never stops the run. Unique violations and anything else stay loud.
  WHEN check_violation OR not_null_violation OR invalid_text_representation THEN
    RETURN QUERY SELECT coalesce(v_by_record, v_by_domain, v_by_name), 'set_aside'::text,
      'bad value: ' || SQLERRM;
END
$$;


-- ============================================================================
-- Website checks: one row each time a company's website is looked for. Only
-- the outcome is kept: the company's own website when one is confirmed, and
-- how it was found. Nothing from a search engine's results is stored (Brave's
-- terms, desk research 5(d)). Add-only for the data login. A company whose
-- latest check is recent isn't searched again.
-- ============================================================================

CREATE TABLE website_checks (
  website_check_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  company_id       bigint NOT NULL REFERENCES companies,
  search_id        bigint REFERENCES searches,
  outcome          text NOT NULL CHECK (outcome IN ('found', 'none', 'not_readable')),
  how              text NOT NULL CHECK (how IN ('source', 'brave', 'hand')),
  domain           web_domain,
  note             text,
  checked_at       timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT website_checks_found_has_domain CHECK ((outcome = 'found') = (domain IS NOT NULL))
);

CREATE INDEX website_checks_company ON website_checks (company_id, checked_at);

GRANT SELECT ON website_checks TO leadgen_app;
GRANT INSERT (company_id, search_id, outcome, how, domain, note) ON website_checks TO leadgen_app;

-- A company's website, once confirmed (its page names the company). Fills the
-- website in once and records the check. If another company already has that
-- website, the two are the same company and this one is merged into it.
-- Outcomes: updated, merged, blocked (do-not-contact, nothing written) and
-- set_aside (the company already has a different website, or a bad value).
CREATE FUNCTION set_company_website(
  p_company_id bigint,
  p_domain     text,
  p_how        text,
  p_search_id  bigint DEFAULT NULL,
  p_note       text   DEFAULT NULL)
RETURNS TABLE (company_id bigint, outcome text, reason text)
  LANGUAGE plpgsql VOLATILE SECURITY INVOKER
AS $$
#variable_conflict use_column
DECLARE
  v_root    bigint;
  v_owner   bigint;
  v_old     companies%ROWTYPE;
  v_merge   record;
  v_outcome text := 'updated';
  v_reason  text;
BEGIN
  PERFORM pg_advisory_xact_lock(54420, 2);

  v_root := surviving_company(p_company_id);
  SELECT * INTO v_old FROM companies c WHERE c.company_id = v_root;
  IF NOT FOUND THEN
    RAISE EXCEPTION 'Company % doesn''t exist', p_company_id USING ERRCODE = 'foreign_key_violation';
  END IF;
  IF EXISTS (SELECT 1 FROM do_not_contact d WHERE d.domain = p_domain) THEN
    RETURN QUERY SELECT v_root, 'blocked'::text, 'domain is on the do-not-contact list'::text;
    RETURN;
  END IF;

  SELECT surviving_company(c.company_id) INTO v_owner FROM companies c WHERE c.domain = p_domain;
  IF v_owner = v_root THEN
    NULL;  -- already its website: just record the check
  ELSIF v_owner IS NOT NULL THEN
    SELECT * INTO v_merge FROM merge_company(v_root, v_owner, format('both have the website %s', p_domain));
    IF v_merge.outcome <> 'merged' THEN
      RETURN QUERY SELECT v_root, 'set_aside'::text, v_merge.reason;
      RETURN;
    END IF;
    v_root := v_merge.company_id;
    v_outcome := 'merged';
    v_reason := v_merge.reason;
  ELSIF v_old.domain IS NOT NULL THEN
    RETURN QUERY SELECT v_root, 'set_aside'::text,
      format('company %s already has the website %s', v_root, v_old.domain);
    RETURN;
  ELSE
    UPDATE companies c SET domain = p_domain, last_seen_at = now() WHERE c.company_id = v_root;
  END IF;

  INSERT INTO website_checks (company_id, search_id, outcome, how, domain, note)
  VALUES (v_root, p_search_id, 'found', p_how, p_domain, p_note);
  RETURN QUERY SELECT v_root, v_outcome, v_reason;
EXCEPTION
  WHEN check_violation OR not_null_violation OR invalid_text_representation THEN
    RETURN QUERY SELECT v_root, 'set_aside'::text, 'bad value: ' || SQLERRM;
END
$$;


-- ============================================================================
-- Daniel's verdicts (review P14). Add-only: a new verdict for the same company
-- and profile replaces the last one, and the history stays. current_verdicts
-- gives each company's verdict now: Daniel's latest if there is one, otherwise
-- the model's latest, with the model's quote and page kept as evidence. Merged
-- companies are left out (their survivor speaks for them).
-- ============================================================================

CREATE TABLE human_verdicts (
  human_verdict_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  company_id       bigint NOT NULL REFERENCES companies,
  profile          slug NOT NULL,
  verdict          text NOT NULL
                   CHECK (verdict IN ('formulator', 'applicator', 'distributor', 'other', 'unclear')),
  segment          slug,
  note             text NOT NULL CHECK (btrim(note) <> ''),  -- why
  decided_by       text NOT NULL CHECK (btrim(decided_by) <> ''),
  decided_at       timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX human_verdicts_company ON human_verdicts (company_id, profile, decided_at);

GRANT SELECT ON human_verdicts TO leadgen_app;
GRANT INSERT (company_id, profile, verdict, segment, note, decided_by) ON human_verdicts TO leadgen_app;

CREATE VIEW current_verdicts WITH (security_invoker = true) AS
WITH human AS (
  SELECT DISTINCT ON (h.company_id, h.profile) h.*
    FROM human_verdicts h
   ORDER BY h.company_id, h.profile, h.decided_at DESC, h.human_verdict_id DESC
), model AS (
  SELECT DISTINCT ON (m.company_id, m.profile) m.*
    FROM classifications m
   ORDER BY m.company_id, m.profile, m.classified_at DESC, m.classification_id DESC
)
SELECT coalesce(h.company_id, m.company_id)                         AS company_id,
       coalesce(h.profile, m.profile)                               AS profile,
       CASE WHEN h.company_id IS NOT NULL THEN 'human' ELSE 'model' END AS decided_how,
       coalesce(h.verdict, m.verdict)                               AS verdict,
       CASE WHEN h.company_id IS NOT NULL THEN h.segment ELSE m.segment END AS segment,
       CASE WHEN h.company_id IS NULL THEN m.confidence END         AS confidence,
       coalesce(h.decided_by, m.model)                              AS decided_by,
       coalesce(h.decided_at, m.classified_at)                      AS decided_at,
       h.note                                                       AS human_note,
       m.verdict                                                    AS model_verdict,
       m.quote,
       m.page_url,
       m.model
  FROM human h
  FULL JOIN model m ON m.company_id = h.company_id AND m.profile = h.profile
  JOIN companies c ON c.company_id = coalesce(h.company_id, m.company_id)
 WHERE c.merged_into IS NULL;

GRANT SELECT ON current_verdicts TO leadgen_app;


-- ============================================================================
-- Prices (open items 15 and 28). One row per service, unit and period. Read-only
-- to the data login; Daniel changes prices in a new migration. Gemini's price
-- doubles on 1 Jan 2027, so it has two periods.
-- ============================================================================

CREATE TABLE prices (
  service              slug NOT NULL,     -- as spend.service: gemini-3-8-flash, brave
  unit                 slug NOT NULL,     -- input_tokens, output_tokens, queries, credits
  usd_per_unit         numeric NOT NULL CHECK (usd_per_unit >= 0),
  free_units_per_month numeric CHECK (free_units_per_month >= 0),  -- blank = no free allowance
  valid_from           date NOT NULL,
  valid_to             date,              -- blank = until further notice
  source               text NOT NULL CHECK (btrim(source) <> ''),
  checked_on           date NOT NULL,
  PRIMARY KEY (service, unit, valid_from),
  CONSTRAINT prices_period_in_order CHECK (valid_to IS NULL OR valid_to >= valid_from)
);

INSERT INTO prices (service, unit, usd_per_unit, free_units_per_month, valid_from, valid_to, source, checked_on) VALUES
  ('gemini-3-8-flash', 'input_tokens',  0.00000075, NULL, '2026-10-16', '2026-12-31',
   'Google Gemini API pricing page (updated 16 Oct 2026): US$0.75 per million input tokens to 31 Dec 2026', '2026-10-19'),
  ('gemini-3-8-flash', 'output_tokens', 0.00000375, NULL, '2026-10-16', '2026-12-31',
   'Google Gemini API pricing page (updated 16 Oct 2026): US$3.75 per million output tokens (thinking included) to 31 Dec 2026', '2026-10-19'),
  ('gemini-3-8-flash', 'input_tokens',  0.0000015,  NULL, '2027-01-01', NULL,
   'Google Gemini API pricing page (updated 16 Oct 2026): US$1.50 per million input tokens from 1 Jan 2027', '2026-10-19'),
  ('gemini-3-8-flash', 'output_tokens', 0.0000075,  NULL, '2027-01-01', NULL,
   'Google Gemini API pricing page (updated 16 Oct 2026): US$7.50 per million output tokens from 1 Jan 2027', '2026-10-19'),
  -- Counted at list price even inside Brave's monthly US$5 credit (Phase 2 plan, 20 Oct 2026).
  ('brave', 'queries', 0.005, NULL, '2026-10-15', NULL,
   'Brave Search API pricing, desk research (phase0/2026-10-15-desk-research.md): US$5 per 1,000 queries', '2026-10-15');

GRANT SELECT ON prices TO leadgen_app;

-- The cost of a call: each unit times its price on that day (Toronto date).
-- p_units is an object such as {"input_tokens": 3200, "output_tokens": 410}.
-- A unit with no price for that day, or with two, stops loudly (LG003): a call is
-- never costed by a guess.
CREATE FUNCTION price_usd(p_service text, p_units jsonb,
                          p_on date DEFAULT (now() AT TIME ZONE 'America/Toronto')::date)
RETURNS numeric
  LANGUAGE plpgsql STABLE SECURITY INVOKER
AS $$
DECLARE
  v_unit   text;
  v_amount text;
  v_prices numeric[];
  v_total  numeric := 0;
BEGIN
  IF p_units IS NULL OR jsonb_typeof(p_units) <> 'object' OR p_units = '{}'::jsonb THEN
    RAISE EXCEPTION 'Units must be an object such as {"queries": 1}, not %', p_units
      USING ERRCODE = 'check_violation';
  END IF;
  FOR v_unit, v_amount IN SELECT key, value FROM jsonb_each_text(p_units) LOOP
    IF v_amount IS NULL OR v_amount !~ '^[0-9]+(\.[0-9]+)?$' THEN
      RAISE EXCEPTION 'Units of % must be a number of 0 or more, not %', v_unit, v_amount
        USING ERRCODE = 'check_violation';
    END IF;
    SELECT array_agg(p.usd_per_unit) INTO v_prices
      FROM prices p
     WHERE p.service = p_service AND p.unit = v_unit
       AND p.valid_from <= p_on AND (p.valid_to IS NULL OR p.valid_to >= p_on);
    IF cardinality(v_prices) IS DISTINCT FROM 1 THEN
      RAISE EXCEPTION 'No single price for % % on %: % found', p_service, v_unit, p_on, coalesce(cardinality(v_prices), 0)
        USING ERRCODE = 'LG003';
    END IF;
    v_total := v_total + v_amount::numeric * v_prices[1];
  END LOOP;
  RETURN v_total;
END
$$;


-- ============================================================================
-- Holds worked out by the database. A call is now recorded by its units and
-- tries; the hold, its basis and the free-tier flag are set here, from prices,
-- before the cap check runs (triggers run in name order: apply, then check).
-- The data login can't write them itself.
--   hold = price of the units × tries (n8n's Retry On Fail retries inside one
--   hold, so the hold covers every try), rounded up to a millionth of a dollar.
--   free tier: when every unit has a monthly free allowance and this month's
--   free use (units × tries, Toronto month) plus this call fits in it.
-- ============================================================================

ALTER TABLE spend
  ADD COLUMN units jsonb NOT NULL CHECK (jsonb_typeof(units) = 'object' AND units <> '{}'::jsonb),
  ADD COLUMN tries smallint NOT NULL DEFAULT 1 CHECK (tries BETWEEN 1 AND 5);

CREATE FUNCTION spend_apply_price() RETURNS trigger
  LANGUAGE plpgsql SECURITY INVOKER
AS $$
DECLARE
  v_today date := (now() AT TIME ZONE 'America/Toronto')::date;
  v_month date := date_trunc('month', (now() AT TIME ZONE 'America/Toronto'))::date;
  v_free  boolean := true;
  v_unit  text;
  v_left  numeric;
BEGIN
  NEW.hold_usd := ceil(price_usd(NEW.service, NEW.units, v_today) * NEW.tries * 1000000) / 1000000;

  FOR v_unit IN SELECT jsonb_object_keys(NEW.units) LOOP
    SELECT p.free_units_per_month
             - coalesce((SELECT sum((s.units ->> v_unit)::numeric * s.tries)
                           FROM spend s
                          WHERE s.service = NEW.service AND s.free_tier
                            AND s.held_at >= v_month::timestamp AT TIME ZONE 'America/Toronto'), 0)
      INTO v_left
      FROM prices p
     WHERE p.service = NEW.service AND p.unit = v_unit
       AND p.valid_from <= v_today AND (p.valid_to IS NULL OR p.valid_to >= v_today);
    IF v_left IS NULL OR v_left < (NEW.units ->> v_unit)::numeric * NEW.tries THEN
      v_free := false;
    END IF;
  END LOOP;

  NEW.free_tier := v_free;
  IF v_free THEN
    NEW.hold_usd := 0;
  END IF;
  NEW.hold_basis := format('%s x %s tries at the %s price%s', NEW.units, NEW.tries, v_today,
                           CASE WHEN v_free THEN ', within the monthly free allowance' ELSE '' END);
  RETURN NEW;
END
$$;

CREATE TRIGGER spend_apply_price
  BEFORE INSERT ON spend
  FOR EACH ROW EXECUTE FUNCTION spend_apply_price();

REVOKE INSERT (hold_usd, hold_basis, free_tier) ON spend FROM leadgen_app;
GRANT INSERT (units, tries) ON spend TO leadgen_app;

-- Before every call to a metered service: ask for a hold by units. Returns
-- allowed with the new spend_id and its hold, or not allowed with the reason
-- and nothing written. A unit with no price stops loudly (LG003).
DROP FUNCTION reserve_spend(bigint, text, text, numeric, text, boolean, bigint, bigint);

CREATE FUNCTION reserve_spend(
  p_search_id  bigint,
  p_service    text,
  p_operation  text,
  p_units      jsonb,
  p_tries      integer DEFAULT 1,
  p_company_id bigint  DEFAULT NULL,
  p_contact_id bigint  DEFAULT NULL)
RETURNS TABLE (allowed boolean, spend_id bigint, hold_usd numeric, free_tier boolean,
               limit_usd numeric, committed_usd numeric, reason text)
  LANGUAGE plpgsql VOLATILE SECURITY INVOKER
AS $$
#variable_conflict use_column
DECLARE
  v_row spend%ROWTYPE;
BEGIN
  BEGIN
    INSERT INTO spend (search_id, service, operation, company_id, contact_id, units, tries)
    VALUES (p_search_id, p_service, p_operation, p_company_id, p_contact_id, p_units, p_tries)
    RETURNING * INTO v_row;
  EXCEPTION
    WHEN SQLSTATE 'LG001' THEN
      RETURN QUERY SELECT false, NULL::bigint, NULL::numeric, NULL::boolean, spend_limit_usd(p_search_id),
        coalesce((SELECT ss.committed_usd FROM search_spend ss WHERE ss.search_id = p_search_id), 0),
        SQLERRM;
      RETURN;
    WHEN SQLSTATE 'LG002' THEN
      RETURN QUERY SELECT false, NULL::bigint, NULL::numeric, NULL::boolean, NULL::numeric, NULL::numeric, SQLERRM;
      RETURN;
  END;
  RETURN QUERY SELECT true, v_row.spend_id, v_row.hold_usd, v_row.free_tier, spend_limit_usd(p_search_id),
    (SELECT ss.committed_usd FROM search_spend ss WHERE ss.search_id = p_search_id),
    NULL::text;
END
$$;


-- ============================================================================
-- Function rights: only the data login can run them (postgres always can).
-- ============================================================================

REVOKE ALL ON ALL FUNCTIONS IN SCHEMA public FROM PUBLIC;
GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA public TO leadgen_app;
