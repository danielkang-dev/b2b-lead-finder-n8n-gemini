#!/usr/bin/env bash
# A read-only summary of one search, from the database (Phase 2 step 6):
#
#   scripts/search_summary.sh <search_id>
#
# Prints the run-log row (status, test or real, dry run, counts), the companies
# the search found (stage_status) by location quality and industry code, the
# companies it found through more than one source record, its website checks,
# its spend, and its verdicts. Company names only (public business records); no
# contact data. Runs as postgres inside the container, over its own socket; it
# changes nothing.

set -euo pipefail

repo_root="$(cd "$(dirname "$0")/.." && pwd)"
cd "$repo_root"

search_id="${1:-}"
case "$search_id" in
  ''|*[!0-9]*) echo "usage: scripts/search_summary.sh <search_id> (a whole number)" >&2; exit 1 ;;
esac

docker compose exec -T postgres psql -X -q -v ON_ERROR_STOP=1 -v s="$search_id" -U postgres -d leadgen <<'SQL'
\pset footer off
\echo '== Run log'
SELECT search_id, status, is_test, dry_run, profile, coalesce(centre, province) AS area, radius_km,
       spend_cap_usd, started_at::timestamp(0) AS started, finished_at::timestamp(0) AS finished
  FROM searches WHERE search_id = :s;
SELECT jsonb_pretty(counts) AS counts FROM searches WHERE search_id = :s;

\echo '== Companies found (stage_status), by how exactly each is placed'
SELECT coalesce(cs.location_quality, 'no map point') AS location, count(DISTINCT surviving_company(st.company_id)) AS companies
  FROM stage_status st
  JOIN company_sources cs ON surviving_company(cs.company_id) = surviving_company(st.company_id)
 WHERE st.search_id = :s
 GROUP BY 1 ORDER BY 1;

\echo '== Source records of those companies, by source and industry code'
SELECT cs.source, cs.industry_code, count(*) AS records
  FROM stage_status st
  JOIN company_sources cs ON surviving_company(cs.company_id) = surviving_company(st.company_id)
 WHERE st.search_id = :s
 GROUP BY 1, 2 ORDER BY 1, 2;

\echo '== Companies with more than one source record'
SELECT c.company_id, c.name, c.postal_code,
       string_agg(cs.source || ':' || cs.source_record_id, ', ' ORDER BY cs.source, cs.source_record_id) AS records
  FROM stage_status st
  JOIN companies c ON c.company_id = surviving_company(st.company_id)
  JOIN company_sources cs ON surviving_company(cs.company_id) = c.company_id
 WHERE st.search_id = :s
 GROUP BY c.company_id, c.name, c.postal_code
HAVING count(*) > 1
 ORDER BY c.name;

\echo '== Website checks made by this search'
SELECT outcome, how, count(*) AS checks FROM website_checks WHERE search_id = :s GROUP BY 1, 2 ORDER BY 1, 2;

\echo '== Spend'
SELECT service, operation, count(*) AS calls, sum(hold_usd) AS held_usd,
       sum(a.cost_usd) AS actual_usd, count(*) FILTER (WHERE a.spend_id IS NULL) AS open_holds
  FROM spend s LEFT JOIN spend_actual a USING (spend_id)
 WHERE s.search_id = :s
 GROUP BY 1, 2 ORDER BY 1, 2;

\echo '== Verdicts made by this search'
SELECT verdict, count(*) AS companies FROM classifications WHERE search_id = :s GROUP BY 1 ORDER BY 1;
SQL
