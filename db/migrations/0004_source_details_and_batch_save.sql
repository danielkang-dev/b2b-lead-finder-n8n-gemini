-- 0004_source_details_and_batch_save.sql: what the discover stage needs (Phase 2 step 6, 21 Oct 2026).
--
-- Applied once by scripts/migrate.sh, in one transaction, as postgres. The rules
-- at the top of 0001_initial.sql apply here too: the data login adds and changes
-- rows column by column, never deletes, never chooses an id; functions run with
-- the caller's rights.
--
-- What it adds:
--   * Four details on each source record, as the source gives them: its
--     industry code, its headcount (one number, or a band), and where it came
--     from (NPRI's facility and last report; the ODB's original municipal
--     source and its licence). Set by save_source_records().
--   * save_source_records(): saves a batch of source rows for one search in one
--     call (n8n's discover stage), each through save_company(), and lists each
--     company the search found in stage_status. A row with a bad value is set
--     aside with its reason, writing nothing; the rest are saved.
--   * distance_km(): the distance between two map points along the earth's
--     surface (the formula Phase 0 used: scripts/phase0/npri_filter.py).
--
-- stage_status was unused (resuming a stopped run isn't built). It now lists the
-- companies each search found (stage discover, state done), so the later stages
-- and the calling list know which companies belong to which search. Its rights
-- are unchanged.


-- ============================================================================
-- Source record details. A headcount is a band from low to high; one number
-- is a band of one. The company's own employees column is filled only from an
-- exact number, never from a band.
-- ============================================================================

ALTER TABLE company_sources
  ADD COLUMN industry_code  text CHECK (industry_code ~ '^[0-9]{6}$'),
  ADD COLUMN employees_low  integer CHECK (employees_low >= 0),
  ADD COLUMN employees_high integer,
  ADD COLUMN source_detail  text CHECK (btrim(source_detail) <> ''),
  ADD CONSTRAINT company_sources_employees_band
    CHECK (num_nulls(employees_low, employees_high) IN (0, 2) AND employees_high >= employees_low);

GRANT UPDATE (industry_code, employees_low, employees_high, source_detail) ON company_sources TO leadgen_app;


-- ============================================================================
-- Distance in km between two map points (haversine, mean earth radius).
-- ============================================================================

CREATE FUNCTION distance_km(p_lat1 numeric, p_lon1 numeric, p_lat2 numeric, p_lon2 numeric)
RETURNS numeric
  LANGUAGE sql IMMUTABLE STRICT PARALLEL SAFE SECURITY INVOKER
AS $$
  SELECT (2 * 6371.0088 * asin(sqrt(
            power(sin(radians((p_lat2 - p_lat1) / 2)), 2)
            + cos(radians(p_lat1)) * cos(radians(p_lat2)) * power(sin(radians((p_lon2 - p_lon1) / 2)), 2))))::numeric
$$;


-- ============================================================================
-- A batch of source rows for one search. p_rows is a JSON list of objects with
-- the source file's fields (scripts/sources/build_source_file.py), already
-- normalised by n8n: source, source_record_id, name, street, city, province,
-- postal_code, country, latitude, longitude, location_quality, industry_code,
-- employees_low, employees_high, source_detail. Blank text counts as missing.
-- One result row per input row, in order: the outcome save_company() gave
-- (added, updated, set_aside, blocked), or set_aside with "bad value: ..." when
-- a value breaks a rule (that row writes nothing). Other errors stay loud.
-- ============================================================================

CREATE FUNCTION save_source_records(p_search_id bigint, p_rows jsonb)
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
      SELECT * INTO s FROM save_company(
        p_source           => nullif(btrim(r ->> 'source'), ''),
        p_source_record_id => nullif(btrim(r ->> 'source_record_id'), ''),
        p_name_as_found    => nullif(btrim(r ->> 'name'), ''),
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
          source_detail  = nullif(btrim(r ->> 'source_detail'), '')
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


-- ============================================================================
-- Function rights: only the data login can run them (postgres always can).
-- ============================================================================

REVOKE ALL ON ALL FUNCTIONS IN SCHEMA public FROM PUBLIC;
GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA public TO leadgen_app;
