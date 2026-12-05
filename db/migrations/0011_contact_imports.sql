-- 0011_contact_imports.sql: the contact importer's database side (MVP session 3 step 6, 11 Nov 2026).
--
-- Contacts come from Daniel's Clay and Apollo exports (MVP plan, 9 Nov 2026), read by
-- scripts/import_contacts.py, which cleans each row (title group, email status, work details only) and hands
-- the rows here in one call per file.
--
-- 1. contact_imports: the import's run log, one row per run of a file (file name and sha256, source, profile,
--    counts, the titles that matched no group, when). Re-running a file adds a new row and no new contacts.
-- 2. save_contact_rows(import, rows): one transaction per file. Each row's company is found by company_id
--    (following merges) or by website, never by name alone (Daniel, 11 Nov 2026); a row with both must agree
--    (the website is one of that company's own: the survivor's or a merged record's), else it's set aside
--    and counted. Each contact is saved by save_contact() (0010: do-not-contact, match rule). Returns the
--    summary it wrote: per-outcome counts, and per-row outcomes (row number, outcome, reason, ids; no names).


CREATE TABLE contact_imports (
  contact_import_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  source            slug NOT NULL,
  profile           slug NOT NULL,
  file_name         text NOT NULL CHECK (btrim(file_name) <> ''),
  file_sha256       text NOT NULL CHECK (file_sha256 ~ '^[0-9a-f]{64}$'),
  counts            jsonb NOT NULL,
  unmatched_titles  jsonb NOT NULL DEFAULT '{}',   -- title as found -> how many (titles only, never names)
  imported_at       timestamptz NOT NULL DEFAULT now()
);

GRANT SELECT ON contact_imports TO leadgen_app;
GRANT INSERT (source, profile, file_name, file_sha256, counts, unmatched_titles) ON contact_imports TO leadgen_app;


-- p_import: { source, profile, file_name, file_sha256, counts (the file-side counts), unmatched_titles }
-- p_rows:   [ { row, company_id, domain, full_name, title, title_group, email, email_status, direct_phone,
--               direct_phone_ext } ]  (cleaned by the importer; any of them may be null except row)
CREATE FUNCTION save_contact_rows(p_import jsonb, p_rows jsonb)
RETURNS jsonb
  LANGUAGE plpgsql VOLATILE SECURITY INVOKER
AS $$
DECLARE
  r        jsonb;
  v_given  bigint;
  v_cid    bigint;
  v_owner  bigint;
  v_domain text;
  s        record;
  v_contact bigint;
  v_rows   jsonb := '[]';
  v_counts jsonb;
  v_id     bigint;
  n        jsonb := '{}';
  outcome  text;
  why      text;
BEGIN
  IF jsonb_typeof(p_rows) IS DISTINCT FROM 'array' THEN
    RAISE EXCEPTION 'save_contact_rows needs a list of rows' USING ERRCODE = 'invalid_parameter_value';
  END IF;
  IF p_import->>'source' NOT IN ('clay', 'apollo') THEN
    RAISE EXCEPTION 'save_contact_rows: source must be clay or apollo' USING ERRCODE = 'invalid_parameter_value';
  END IF;

  FOR r IN SELECT * FROM jsonb_array_elements(p_rows) LOOP
    v_cid := NULL; v_owner := NULL; outcome := NULL; why := NULL; v_contact := NULL;
    v_given  := nullif(r->>'company_id', '')::bigint;
    v_domain := nullif(r->>'domain', '');
    IF v_given IS NOT NULL THEN
      IF EXISTS (SELECT 1 FROM companies c WHERE c.company_id = v_given) THEN
        v_cid := surviving_company(v_given);
      ELSE
        outcome := 'set_aside'; why := 'no company with this company_id';
      END IF;
    END IF;
    IF outcome IS NULL AND v_domain IS NOT NULL THEN
      SELECT surviving_company(c.company_id) INTO v_owner FROM companies c WHERE c.domain = v_domain;
      IF v_cid IS NOT NULL AND v_owner IS DISTINCT FROM v_cid THEN
        outcome := 'set_aside'; why := 'company_id and domain disagree';
      ELSIF v_cid IS NULL AND v_owner IS NULL THEN
        outcome := 'set_aside'; why := 'no company has this website';
      ELSE
        v_cid := v_owner;
      END IF;
    END IF;
    IF outcome IS NULL AND v_cid IS NULL THEN
      outcome := 'set_aside'; why := 'no company_id or website (never matched by name alone)';
    END IF;

    IF outcome IS NULL THEN
      SELECT * INTO s FROM save_contact(
        v_cid, p_import->>'source',
        p_full_name        => nullif(r->>'full_name', ''),
        p_email            => nullif(r->>'email', ''),
        p_email_status     => nullif(r->>'email_status', ''),
        p_casl_basis       => CASE WHEN nullif(r->>'email', '') IS NOT NULL THEN 'vendor' END,
        p_title            => nullif(r->>'title', ''),
        p_title_group      => nullif(r->>'title_group', ''),
        p_direct_phone     => nullif(r->>'direct_phone', ''),
        p_direct_phone_ext => nullif(r->>'direct_phone_ext', ''));
      outcome := s.outcome; why := s.reason; v_contact := s.contact_id;
    END IF;
    n := jsonb_set(n, ARRAY[outcome], to_jsonb(coalesce((n->>outcome)::int, 0) + 1));
    IF outcome = 'set_aside' OR outcome = 'blocked' THEN
      n := jsonb_set(n, ARRAY[outcome || ': ' || coalesce(split_part(why, ':', 1), '')],
                     to_jsonb(coalesce((n->>(outcome || ': ' || coalesce(split_part(why, ':', 1), '')))::int, 0) + 1));
    END IF;
    v_rows := v_rows || jsonb_build_array(jsonb_build_object(
      'row', r->'row', 'outcome', outcome, 'reason', why, 'company_id', v_cid, 'contact_id', v_contact));
  END LOOP;

  v_counts := coalesce(p_import->'counts', '{}') || jsonb_build_object('saved', n);
  INSERT INTO contact_imports (source, profile, file_name, file_sha256, counts, unmatched_titles)
  VALUES (p_import->>'source', p_import->>'profile', p_import->>'file_name', p_import->>'file_sha256',
          v_counts, coalesce(p_import->'unmatched_titles', '{}'))
  RETURNING contact_import_id INTO v_id;
  RETURN jsonb_build_object('contact_import_id', v_id, 'counts', v_counts, 'rows', v_rows);
END
$$;

REVOKE ALL ON FUNCTION save_contact_rows(jsonb, jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION save_contact_rows(jsonb, jsonb) TO leadgen_app;
