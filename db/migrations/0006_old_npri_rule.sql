-- 0006_old_npri_rule.sql: old NPRI-only facilities (open item 36; MVP session 2, 10 Nov 2026).
--
-- Phase 0's rule (Daniel, 15 Oct 2026), kept for discovery (Daniel, 10 Nov 2026): a company
-- found only in NPRI, whose newest report is before 2015, may have closed, moved or dropped
-- below the reporting threshold. When it has no website, the website finder doesn't spend a
-- Brave query on it: the main pipeline ("Companies to look up") sets it aside for the search,
-- with the reason, so it still shows in the counts and the Screened out tab. A company with a
-- website, or with any record from another source (the ODB, Daniel's call list), is kept.
--
-- The year comes from source_detail, which scripts/sources/build_source_file.py writes as
-- "NPRI facility <name>, last report <year>; ...". A record with no year there is never
-- counted as old: nothing is guessed. Merged companies are followed to their survivor.

CREATE FUNCTION old_npri_only(p_company_id bigint)
RETURNS integer
  LANGUAGE sql STABLE SECURITY INVOKER
AS $$
  -- The newest NPRI report year when the company counts as old, else NULL.
  WITH recs AS (
    SELECT cs.source,
           substring(cs.source_detail FROM 'last report ([0-9]{4})')::integer AS last_report
      FROM company_sources cs
     WHERE surviving_company(cs.company_id) = surviving_company(p_company_id)
  )
  SELECT CASE WHEN count(*) > 0
               AND bool_and(r.source = 'npri')
               AND bool_and(r.last_report IS NOT NULL)
               AND max(r.last_report) < 2015
              THEN max(r.last_report) END
    FROM recs r
$$;

COMMENT ON FUNCTION old_npri_only(bigint) IS
  'Newest NPRI report year when every source record of the company is NPRI, each has a year, '
  'and the newest is before 2015 (open item 36); NULL otherwise.';

-- Function rights, as 0004: only the data login (and the read-only login, for reports) runs it.
REVOKE ALL ON FUNCTION old_npri_only(bigint) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION old_npri_only(bigint) TO leadgen_app, leadgen_read;
