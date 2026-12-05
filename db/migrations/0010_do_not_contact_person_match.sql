-- 0010_do_not_contact_person_match.sql: open item 23 (code review, 14 Oct 2026), fixed before any contact is
-- saved (MVP session 3 step 3, 11 Nov 2026).
--
-- The gap: save_contact() (0001) blocked a person on the do-not-contact list only when the entry's company
-- name matched the company's stored name exactly (after normalise_name). An opt-out entered as "Acme Coatings
-- Inc." didn't block Pat Lee at a company stored as "Acme Coatings Ltd", the names each source found weren't
-- checked, and a contact saved on a merged company went onto the merged record (hidden from every report).
--
-- 1. company_name_core(name): normalise_name() with legal endings dropped from the end (Inc, Ltd, Limited,
--    Corp, Co, ULC, LLC and the like), for this match only. Wider matching errs toward blocking, the safe side
--    for an opt-out.
-- 2. A person entry can carry the company's website (company_domain) as well as, or instead of, its name.
-- 3. save_contact(), second version (same arguments and outcomes):
--    * follows merges first: the contact is saved on the surviving company, and matched against the contacts
--      of the survivor and every company merged into it;
--    * a person entry blocks when its person name matches and its company name matches (core form) any name
--      the company is known by: its stored name, the name of any company merged into it, and every name a
--      source found for them; or its company website is one of theirs, or the contact's email domain;
--    * a company-level entry (website or main phone) blocks for any company in the group, not just the
--      survivor.


-- ============================================================================
-- 1. Company names without legal endings (this match only)
-- ============================================================================

CREATE FUNCTION company_name_core(p_name text) RETURNS text
  LANGUAGE sql IMMUTABLE STRICT PARALLEL SAFE SECURITY INVOKER
AS $$
  SELECT coalesce(
    nullif(btrim(regexp_replace(normalise_name(p_name),
      '( (inc|incorporated|ltd|limited|ltee|ltée|corp|corporation|co|company|ulc|llc|lp|llp|plc|gmbh))+$', '')), ''),
    normalise_name(p_name))
$$;

REVOKE ALL ON FUNCTION company_name_core(text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION company_name_core(text) TO leadgen_app, leadgen_read;


-- ============================================================================
-- 2. A person entry may carry the company's website
-- ============================================================================

ALTER TABLE do_not_contact ADD COLUMN company_domain web_domain;
ALTER TABLE do_not_contact DROP CONSTRAINT dnc_person_needs_company;
ALTER TABLE do_not_contact ADD CONSTRAINT dnc_person_needs_company
  CHECK (CASE WHEN person_name IS NULL THEN company_name IS NULL AND company_domain IS NULL
              ELSE company_name IS NOT NULL OR company_domain IS NOT NULL END);

-- Each person entry once (name and website together), so adding it again changes nothing.
DROP INDEX dnc_person;
CREATE UNIQUE INDEX dnc_person ON do_not_contact
  (person_name_key, coalesce(company_name_key, ''), coalesce(company_domain::text, ''))
  WHERE person_name IS NOT NULL;

GRANT INSERT (company_domain) ON do_not_contact TO leadgen_app;


-- ============================================================================
-- 3. save_contact(), second version
-- ============================================================================

CREATE OR REPLACE FUNCTION save_contact(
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
  v_root     bigint;
  v_company  companies%ROWTYPE;
  v_group    bigint[];  -- the surviving company and every company merged into it
  v_names    text[];    -- every name the group is known by, core form
  v_domains  text[];    -- every website the group has
  v_phones   text[];    -- every main phone the group has
  v_by_email bigint;
  v_by_name  bigint;
  v_target   bigint;
  v_old      contacts%ROWTYPE;
  v_blocked  text;
  v_note     text;
BEGIN
  -- Lock the surviving company: saves for the same company take turns.
  v_root := surviving_company(p_company_id);
  SELECT * INTO v_company FROM companies c WHERE c.company_id = v_root FOR NO KEY UPDATE;
  IF NOT FOUND THEN
    RAISE EXCEPTION 'Company % doesn''t exist', p_company_id USING ERRCODE = 'foreign_key_violation';
  END IF;

  SELECT array_agg(c.company_id ORDER BY c.company_id) INTO v_group
    FROM companies c
   WHERE c.company_id = v_root OR (c.merged_into IS NOT NULL AND surviving_company(c.company_id) = v_root);
  SELECT array_agg(DISTINCT x.n) INTO v_names
    FROM (SELECT company_name_core(c.name) AS n FROM companies c WHERE c.company_id = ANY (v_group)
          UNION
          SELECT company_name_core(cs.name_as_found) FROM company_sources cs WHERE cs.company_id = ANY (v_group)) x
   WHERE x.n IS NOT NULL;
  SELECT array_agg(c.domain::text) FILTER (WHERE c.domain IS NOT NULL),
         array_agg(c.main_phone::text) FILTER (WHERE c.main_phone IS NOT NULL)
    INTO v_domains, v_phones
    FROM companies c WHERE c.company_id = ANY (v_group);

  IF p_email IS NOT NULL THEN
    SELECT k.contact_id INTO v_by_email
      FROM contacts k WHERE k.company_id = ANY (v_group) AND k.email = p_email
     ORDER BY k.contact_id LIMIT 1;
  END IF;
  IF v_name_key IS NOT NULL THEN
    SELECT k.contact_id INTO v_by_name
      FROM contacts k WHERE k.company_id = ANY (v_group) AND k.name_key = v_name_key
     ORDER BY k.contact_id LIMIT 1;
  END IF;
  v_target := coalesce(v_by_email, v_by_name);
  IF v_target IS NOT NULL THEN
    SELECT * INTO v_old FROM contacts k WHERE k.contact_id = v_target;
  END IF;

  -- Do not contact: the person by email, direct phone, or name at this company (any name it's known by, or
  -- its website); or the company by any of its websites (or the email's domain) or main phones.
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
                   AND (company_name_core(d.company_name) = ANY (v_names)
                        OR d.company_domain::text = ANY (v_domains)
                        OR d.company_domain::text IN (split_part(p_email, '@', 2),
                                                      split_part(v_old.email, '@', 2)))) THEN
    v_blocked := 'this person is on the do-not-contact list';
  ELSIF EXISTS (SELECT 1 FROM do_not_contact d
                 WHERE d.domain::text = ANY (v_domains)
                    OR d.domain::text IN (split_part(p_email, '@', 2), split_part(v_old.email, '@', 2))) THEN
    v_blocked := 'the company''s domain is on the do-not-contact list';
  ELSIF EXISTS (SELECT 1 FROM do_not_contact d
                 WHERE d.phone::text = ANY (v_phones) AND d.phone_ext IS NULL) THEN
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
    VALUES (v_root, p_full_name, p_title, p_title_group, p_email,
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
  -- As in the first version: a bad value sets this record aside with the reason, and nothing it wrote is
  -- kept; unique violations and anything else (such as a company that doesn't exist) stay loud.
  WHEN check_violation OR not_null_violation OR invalid_text_representation THEN
    RETURN QUERY SELECT coalesce(v_by_email, v_by_name), 'set_aside'::text,
      'bad value: ' || SQLERRM;
END
$$;
