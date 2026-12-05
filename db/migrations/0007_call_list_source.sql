-- 0007_call_list_source.sql: Daniel's call list as a source (MVP session 2 step 2, 10 Nov 2026).
--
-- scripts/sources/build_call_list.py writes data/sources/<date>-call-list.csv: the source file's
-- columns plus two more, which n8n passes through to save_source_records():
--   domain         the company's website from the call tracker, made a bare domain by n8n's
--                  normalise step (blank when there's none, or it isn't one). save_company()
--                  already matches on it: the call-list record joins the company that has that
--                  website, or brings the website to a new company (so the finder skips it).
--                  A company that already has a different website sets the record aside as a
--                  possible duplicate (P12), as for any source.
--   named_contact  yes or no: does the tracker name a contact at the company. The name itself is
--                  never read. The export uses it for the Clay input file.
-- Other sources send neither, so nothing changes for them.

ALTER TABLE company_sources
  ADD COLUMN named_contact boolean;  -- call-list records only; NULL for every other source

COMMENT ON COLUMN company_sources.named_contact IS
  'Call-list records: whether Daniel''s call tracker names a contact at the company (yes or no only; no name '
  'is stored). NULL for other sources.';

GRANT UPDATE (named_contact) ON company_sources TO leadgen_app;


-- save_source_records, second version: the same as 0004's, plus the row's domain to save_company()
-- and its named_contact to the record.
CREATE OR REPLACE FUNCTION save_source_records(p_search_id bigint, p_rows jsonb)
RETURNS TABLE (source text, source_record_id text, company_id bigint, outcome text, reason text)
  LANGUAGE plpgsql VOLATILE SECURITY INVOKER
AS $$
#variable_conflict use_column
DECLARE
  r jsonb;
  s record;
BEGIN
  IF p_rows IS NULL OR jsonb_typeof(p_rows) <> 'array' THEN
    RAISE EXCEPTION 'The rows must be a JSON list, not %', coalesce(jsonb_typeof(p_rows), 'nothing')
      USING ERRCODE = 'check_violation';
  END IF;
  FOR r IN SELECT e.value FROM jsonb_array_elements(p_rows) e LOOP
    BEGIN
      IF r ? 'named_contact' AND nullif(btrim(r ->> 'named_contact'), '') IS NOT NULL
         AND btrim(r ->> 'named_contact') NOT IN ('yes', 'no') THEN
        RAISE EXCEPTION 'named_contact must be yes or no, not %', r ->> 'named_contact'
          USING ERRCODE = 'check_violation';
      END IF;
      SELECT * INTO s FROM save_company(
        p_source           => nullif(btrim(r ->> 'source'), ''),
        p_source_record_id => nullif(btrim(r ->> 'source_record_id'), ''),
        p_name_as_found    => nullif(btrim(r ->> 'name'), ''),
        p_domain           => nullif(btrim(r ->> 'domain'), ''),
        p_street           => nullif(btrim(r ->> 'street'), ''),
        p_city             => nullif(btrim(r ->> 'city'), ''),
        p_province         => nullif(btrim(r ->> 'province'), ''),
        p_postal_code      => nullif(btrim(r ->> 'postal_code'), ''),
        p_country          => nullif(btrim(r ->> 'country'), ''),
        -- only an exact number fills the company's headcount
        p_employees        => CASE WHEN nullif(r ->> 'employees_low', '') = nullif(r ->> 'employees_high', '')
                                   THEN nullif(r ->> 'employees_low', '')::integer END,
        p_search_id        => p_search_id,
        p_latitude         => nullif(r ->> 'latitude', '')::numeric,
        p_longitude        => nullif(r ->> 'longitude', '')::numeric,
        p_location_quality => nullif(btrim(r ->> 'location_quality'), ''));
      IF s.outcome IN ('added', 'updated') THEN
        UPDATE company_sources cs SET
          industry_code  = nullif(btrim(r ->> 'industry_code'), ''),
          employees_low  = nullif(r ->> 'employees_low', '')::integer,
          employees_high = nullif(r ->> 'employees_high', '')::integer,
          source_detail  = nullif(btrim(r ->> 'source_detail'), ''),
          named_contact  = CASE btrim(r ->> 'named_contact') WHEN 'yes' THEN true WHEN 'no' THEN false END
        WHERE cs.source = btrim(r ->> 'source') AND cs.source_record_id = btrim(r ->> 'source_record_id');
        INSERT INTO stage_status (search_id, company_id, stage, state)
        VALUES (p_search_id, s.company_id, 'discover', 'done')
        ON CONFLICT (search_id, company_id) DO NOTHING;
      END IF;
      RETURN QUERY SELECT r ->> 'source', r ->> 'source_record_id', s.company_id, s.outcome, s.reason;
    EXCEPTION
      -- A bad value in this row: everything it wrote is undone, the rest carry on.
      WHEN check_violation OR not_null_violation OR invalid_text_representation
           OR numeric_value_out_of_range THEN
        RETURN QUERY SELECT r ->> 'source', r ->> 'source_record_id', NULL::bigint, 'set_aside'::text,
          'bad value: ' || SQLERRM;
    END;
  END LOOP;
END
$$;
