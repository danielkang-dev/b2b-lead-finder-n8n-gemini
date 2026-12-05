#!/usr/bin/env bash
# Discovery rules in the database (MVP session 2, 10 Nov 2026), with made-up rows
# saved the way the pipeline saves them (save_source_records), then the main
# pipeline's own "Companies to look up" query, read from workflows/main-pipeline.json,
# run on them. Everything runs as the data login inside BEGIN ... ROLLBACK, so no
# row is left behind. Made-up names (all starting "Zz Test") and .example domains.
#
# Cases:
#   Old NPRI-only facilities (open item 36, 0006_old_npri_rule.sql): a company found
#   only in NPRI, newest report before 2015, no website, is set aside before the
#   finder with the reason; one with a later report, another source, a website or
#   no report year is kept.
#   Call-list records (0007_call_list_source.sql): the row's website matches the
#   company that has it, or comes with a new company (so the finder skips it);
#   named_contact is stored yes or no (anything else sets the row aside); a website
#   that differs from the company's own sets the record aside (P12).
#   Brave websites of call-list companies (0008_call_list_website_merge.sql): a
#   Brave website a call-list company has merges the two (the call-list company
#   survives, Daniel's verdicts follow); any other company's still goes to a hand
#   check; two different websites never merge; recheck_website_reviews() merges a
#   recent hand check the rule now covers, leaves the others, and spends nothing.
#   This part runs as postgres only to back-date one check; the cases run as the
#   data login (SET ROLE).
#   Hand merges (0009_checkpoint_a_merges.sql, 11 Nov 2026): the data login can't run
#   hand_merge_company(); as postgres it merges two companies with different websites
#   into the one named, the duplicate's website follows to the survivor, a blank reason
#   or unknown company is refused, and a second run changes nothing. (The build also
#   checks its own database's hand merges here; left out of the public copy.)
#
# Usage: tests/discover_db_cases.sh    Exit 0 = every case behaved as expected.

set -u

repo_root="$(cd "$(dirname "$0")/.." && pwd)"
cd "$repo_root" || exit 1

if ! docker compose ps --status running --services 2>/dev/null | grep -qx postgres; then
  echo "discover_db_cases: the postgres container isn't running (docker compose up -d)"
  exit 1
fi

passed=0
failed=0
pass () { printf 'pass  %s\n' "$1"; passed=$((passed + 1)); }
fail () { printf 'FAIL  %s\n      %s\n' "$1" "$2"; failed=$((failed + 1)); }

# The pipeline node's query, exactly as n8n runs it.
query="$(python3 - <<'PY'
import json
wf = json.load(open("workflows/main-pipeline.json", encoding="utf-8"))
print(next(n for n in wf["nodes"] if n["name"] == "Companies to look up")["parameters"]["query"])
PY
)" || { echo "discover_db_cases: couldn't read the query from workflows/main-pipeline.json"; exit 1; }
case "$query" in *'$zzq$'*) echo "discover_db_cases: the query holds the quote marker"; exit 1 ;; esac
# The website finder's "Save result" query, exactly as n8n runs it (0008 cases).
save_query="$(python3 - <<'PY'
import json
wf = json.load(open("workflows/find-website.json", encoding="utf-8"))
print(next(n for n in wf["nodes"] if n["name"] == "Save result")["parameters"]["query"])
PY
)" || { echo "discover_db_cases: couldn't read the query from workflows/find-website.json"; exit 1; }
case "$save_query" in *'$zzq$'*) echo "discover_db_cases: the query holds the quote marker"; exit 1 ;; esac

# One made-up source row. row <source> <record id> <name> <postal code> <source_detail>
row () {
  printf '{"source": "%s", "source_record_id": "%s", "name": "%s", "street": "1 Test St", "city": "Toronto",
           "province": "ON", "postal_code": "%s", "country": "CA", "latitude": "43.700000",
           "longitude": "-79.400000", "location_quality": "exact", "industry_code": "325510",
           "employees_low": "", "employees_high": "", "source_detail": "%s"}' "$1" "$2" "$3" "$4" "$5"
}
npri () { row npri "$1" "$2" "$3" "NPRI facility $2 plant, last report $4; Open Government Licence - Canada"; }
rows="[
  $(npri zz-t-1 'Zz Test Old Coatings'   'M5V 0A1' 2009),
  $(npri zz-t-2 'Zz Test Recent Coatings' 'M5V 0A2' 2016),
  $(npri zz-t-3 'Zz Test Both Coatings'  'M5V 0A3' 2009),
  $(row  odb zz-t-4 'Zz Test Both Coatings' 'M5V 0A3' 'ODB, from Zz test provider (test licence)'),
  $(npri zz-t-5 'Zz Test Site Coatings'  'M5V 0A5' 2009),
  $(npri zz-t-6 'Zz Test Two Coatings'   'M5V 0A6' 2009),
  $(npri zz-t-7 'Zz Test Two Coatings'   'M5V 0A6' 2018),
  $(row  npri zz-t-8 'Zz Test Undated Coatings' 'M5V 0A8' 'NPRI facility Undated plant, last report not given; Open Government Licence - Canada'),
  $(npri zz-t-9 'Zz Test Older Coatings' 'M5V 0A9' 2009),
  $(npri zz-t-10 'Zz Test Older Coatings' 'M5V 0A9' 2012)
]"

sql="BEGIN;
DO \$t\$
DECLARE
  s bigint;
  q text := \$zzq\$${query}\$zzq\$;
  r record;
  got jsonb := '{}';
  st jsonb := '{}';
  saved jsonb;
  k text;
BEGIN
  INSERT INTO searches (request, profile, country, centre, radius_km, segments, spend_cap_usd,
                        max_contacts_per_company, dry_run, status, is_test)
  VALUES ('{\"profile\": \"sample\"}', 'sample', 'CA', 'Toronto, ON', 100, ARRAY['coatings'],
          1, 5, true, 'running', true)
  RETURNING search_id INTO s;
  SELECT jsonb_agg(x.outcome || ':' || coalesce(x.reason, '')) INTO saved
    FROM save_source_records(s, \$rows\$${rows}\$rows\$::jsonb) x;
  RAISE NOTICE 'case|the made-up rows all saved|%|%',
    NOT EXISTS (SELECT 1 FROM jsonb_array_elements_text(saved) e WHERE e NOT LIKE 'added:%' AND e NOT LIKE 'updated:%'), saved;
  -- The company with a website: its website is set the way the finder sets one.
  UPDATE companies SET domain = 'zz-test-site.example'
   WHERE company_id = (SELECT surviving_company(cs.company_id) FROM company_sources cs
                        WHERE cs.source = 'npri' AND cs.source_record_id = 'zz-t-5');

  FOR r IN EXECUTE q USING jsonb_build_object('search_id', s, 'centre', 'Toronto, ON') LOOP
    got := got || jsonb_build_object(r.name, jsonb_build_object('old', r.old_npri, 'n', r.set_aside_old_npri));
  END LOOP;
  FOR r IN SELECT c.name, x.state, coalesce(x.reason, '') AS reason
             FROM stage_status x JOIN companies c ON c.company_id = x.company_id
            WHERE x.search_id = s LOOP
    st := st || jsonb_build_object(r.name, r.state || ': ' || r.reason);
  END LOOP;

  RAISE NOTICE 'case|NPRI only, last report 2009, no website: set aside, with the year in the reason|%|%',
    (got -> 'Zz Test Old Coatings' ->> 'old')::boolean
      AND st ->> 'Zz Test Old Coatings' = 'set_aside: NPRI only, last report 2009 (before 2015): website not looked for',
    st ->> 'Zz Test Old Coatings';
  RAISE NOTICE 'case|two old facilities (2009, 2012): set aside under the newer year|%|%',
    st ->> 'Zz Test Older Coatings' LIKE 'set_aside: NPRI only, last report 2012 %', st ->> 'Zz Test Older Coatings';
  FOREACH k IN ARRAY ARRAY['Zz Test Recent Coatings', 'Zz Test Both Coatings', 'Zz Test Two Coatings',
                           'Zz Test Undated Coatings'] LOOP
    RAISE NOTICE 'case|kept and looked for: %|%|%', k,
      (got -> k ->> 'old') = 'false' AND st ->> k = 'done: ', st ->> k;
  END LOOP;
  RAISE NOTICE 'case|kept, not looked for (has a website): Zz Test Site Coatings|%|%',
    NOT (got ? 'Zz Test Site Coatings') AND st ->> 'Zz Test Site Coatings' = 'done: ', st ->> 'Zz Test Site Coatings';
  RAISE NOTICE 'case|the query counts 2 set aside as old NPRI|%|%',
    (got -> 'Zz Test Old Coatings' ->> 'n') = '2', got -> 'Zz Test Old Coatings' ->> 'n';
  RAISE NOTICE 'case|old_npri_only() gives NULL for a company with an ODB record|%|%',
    old_npri_only((SELECT company_id FROM company_sources WHERE source = 'odb' AND source_record_id = 'zz-t-4')) IS NULL, '';
END
\$t\$;
DO \$c\$
DECLARE
  s bigint;
  q text := \$zzq\$${query}\$zzq\$;
  r record;
  out jsonb := '{}';
  npri_co bigint;
  again jsonb;
  looked text[] := '{}';
BEGIN
  INSERT INTO searches (request, profile, country, centre, radius_km, segments, spend_cap_usd,
                        max_contacts_per_company, dry_run, status, is_test)
  VALUES ('{\"profile\": \"sample\"}', 'sample', 'CA', 'Toronto, ON', 100, ARRAY['coatings'],
          1, 5, true, 'running', true)
  RETURNING search_id INTO s;
  -- A public-source company that already has its website.
  PERFORM * FROM save_source_records(s, \$rows\$[$(npri zz-c-1 'Zz Test Known Coatings' 'M5V 1A1' 2024)]\$rows\$::jsonb);
  SELECT surviving_company(company_id) INTO npri_co FROM company_sources WHERE source = 'npri' AND source_record_id = 'zz-c-1';
  UPDATE companies SET domain = 'zz-known.example' WHERE company_id = npri_co;

  FOR r IN SELECT * FROM save_source_records(s, \$rows\$[
      $(row call_list 'zz test known coatings' 'Zz Test Known Coatings Inc' '' "Daniel's call list (test)" | sed 's/}$/, "domain": "zz-known.example", "named_contact": "yes"}/'),
      $(row call_list 'zz test new coatings' 'Zz Test New Coatings' '' "Daniel's call list (test)" | sed 's/}$/, "domain": "zz-new.example", "named_contact": "no"}/'),
      $(row call_list 'zz test maybe coatings' 'Zz Test Maybe Coatings' '' "Daniel's call list (test)" | sed 's/}$/, "domain": "", "named_contact": "maybe"}/')
    ]\$rows\$::jsonb) LOOP
    out := out || jsonb_build_object(r.source_record_id, jsonb_build_object('outcome', r.outcome,
             'company', r.company_id, 'reason', coalesce(r.reason, '')));
  END LOOP;
  -- The next tracker copy gives that new company another website.
  SELECT jsonb_build_object('outcome', x.outcome, 'reason', coalesce(x.reason, '')) INTO again
    FROM save_source_records(s, \$rows\$[$(row call_list 'zz test new coatings' 'Zz Test New Coatings' '' "Daniel's call list (test)" | sed 's/}$/, "domain": "zz-changed.example", "named_contact": "no"}/')]\$rows\$::jsonb) x;
  out := out || jsonb_build_object('zz test other site', again);

  RAISE NOTICE 'case|a call-list website another source''s company has: the record joins that company|%|%',
    (out -> 'zz test known coatings' ->> 'company')::bigint = npri_co
      AND out -> 'zz test known coatings' ->> 'outcome' = 'updated', out -> 'zz test known coatings';
  RAISE NOTICE 'case|a call-list website no company has: a new company with that website|%|%',
    out -> 'zz test new coatings' ->> 'outcome' = 'added'
      AND (SELECT domain FROM companies WHERE company_id = (out -> 'zz test new coatings' ->> 'company')::bigint) = 'zz-new.example',
    out -> 'zz test new coatings';
  RAISE NOTICE 'case|named_contact is stored: yes on the call-list record, no on the other, NULL on the NPRI record|%|%',
    (SELECT named_contact FROM company_sources WHERE source = 'call_list' AND source_record_id = 'zz test known coatings') IS TRUE
      AND (SELECT named_contact FROM company_sources WHERE source = 'call_list' AND source_record_id = 'zz test new coatings') IS FALSE
      AND (SELECT named_contact FROM company_sources WHERE source = 'npri' AND source_record_id = 'zz-c-1') IS NULL, '';
  RAISE NOTICE 'case|a named_contact other than yes or no: that row set aside as a bad value, nothing saved|%|%',
    out -> 'zz test maybe coatings' ->> 'outcome' = 'set_aside'
      AND out -> 'zz test maybe coatings' ->> 'reason' LIKE 'bad value: named_contact must be yes or no%'
      AND NOT EXISTS (SELECT 1 FROM company_sources WHERE source = 'call_list' AND source_record_id = 'zz test maybe coatings'),
    out -> 'zz test maybe coatings';
  RAISE NOTICE 'case|a later call-list website that differs from the company''s own: set aside as a possible duplicate|%|%',
    out -> 'zz test other site' ->> 'outcome' = 'set_aside'
      AND out -> 'zz test other site' ->> 'reason' LIKE '%already has a different domain, possible duplicate%',
    out -> 'zz test other site';

  FOR r IN EXECUTE q USING jsonb_build_object('search_id', s, 'centre', 'Toronto, ON') LOOP
    looked := looked || r.name::text;
  END LOOP;
  RAISE NOTICE 'case|the finder isn''t asked to look for a call-list company that brought its website|%|%',
    NOT ('Zz Test New Coatings' = ANY (looked)) AND NOT ('Zz Test Known Coatings' = ANY (looked)), looked;
END
\$c\$;
ROLLBACK;"

out="$(printf '%s\n' "$sql" | docker compose exec -T postgres \
         psql -X -q -t -A -v ON_ERROR_STOP=1 -v VERBOSITY=terse -U leadgen_app -d leadgen 2>&1)"; code=$?
if [ "$code" -ne 0 ]; then
  fail "the cases ran" "$(printf '%s\n' "$out" | grep -m1 -E 'ERROR|FATAL' || printf '%s\n' "$out" | head -n 3)"
fi

echo "Old NPRI-only facilities (open item 36), then call-list records (0007):"
while IFS='|' read -r _ label ok detail; do
  if [ "$ok" = t ] || [ "$ok" = true ]; then pass "$label"; else fail "$label" "got: $detail"; fi
done < <(printf '%s\n' "$out" | grep -E '^NOTICE: +case\|')

# 0008: Brave websites of call-list companies merge. Runs as postgres only to back-date one website
# check (the data login can't set checked_at); every case itself runs as the data login.
cl () { row call_list "$1" "$2" '' "Daniel's call list (test)" | sed "s/}\$/, \"domain\": \"$3\", \"named_contact\": \"no\"}/"; }
sql8="BEGIN;
SET LOCAL ROLE leadgen_app;
DO \$m\$
DECLARE
  s bigint; a bigint; b bigint; n bigint; o bigint; x bigint; c bigint; d bigint; e bigint; g bigint; d2 bigint;
  r record;
  id_of text := 'SELECT surviving_company(company_id) FROM company_sources WHERE source = \$1 AND source_record_id = \$2';
BEGIN
  INSERT INTO searches (request, profile, country, centre, radius_km, segments, spend_cap_usd,
                        max_contacts_per_company, dry_run, status, is_test)
  VALUES ('{\"zz\": \"0008\"}', 'sample', 'CA', 'Toronto, ON', 100, ARRAY['coatings'], 1, 5, true, 'running', true)
  RETURNING search_id INTO s;
  PERFORM * FROM save_source_records(s, \$rows\$[
    $(npri zz-m-1 'Zz Test A Paint Ltd' 'M5V 2A1' 2024), $(cl 'zz test b paint' 'Zz Test B Paint' zz-b.example),
    $(npri zz-m-2 'Zz Test N Paint' 'M5V 2A2' 2024), $(npri zz-m-3 'Zz Test O Paint' 'M5V 2A3' 2024),
    $(cl 'zz test x paint' 'Zz Test X Paint' zz-x.example),
    $(npri zz-m-4 'Zz Test C Paint' 'M5V 2A4' 2024), $(cl 'zz test d paint' 'Zz Test D Paint' zz-d.example),
    $(npri zz-m-5 'Zz Test E Paint' 'M5V 2A5' 2024),
    $(npri zz-m-6 'Zz Test G Paint' 'M5V 2A6' 2024), $(cl 'zz test d2 paint' 'Zz Test D2 Paint' zz-d2.example)
  ]\$rows\$::jsonb);
  EXECUTE id_of INTO a USING 'npri', 'zz-m-1';   EXECUTE id_of INTO b USING 'call_list', 'zz test b paint';
  EXECUTE id_of INTO n USING 'npri', 'zz-m-2';   EXECUTE id_of INTO o USING 'npri', 'zz-m-3';
  EXECUTE id_of INTO x USING 'call_list', 'zz test x paint';
  EXECUTE id_of INTO c USING 'npri', 'zz-m-4';   EXECUTE id_of INTO d USING 'call_list', 'zz test d paint';
  EXECUTE id_of INTO e USING 'npri', 'zz-m-5';   EXECUTE id_of INTO g USING 'npri', 'zz-m-6';
  PERFORM * FROM set_company_website(o, 'zz-o.example', 'source', s, 'its source gave it');
  INSERT INTO human_verdicts (company_id, profile, verdict, segment, note, decided_by)
  VALUES (a, 'sample', 'formulator', 'coil', 'Zz test verdict', 'daniel');

  SELECT * INTO r FROM set_company_website(a, 'zz-b.example', 'brave', s, 'name check passed (test)');
  RAISE NOTICE 'case|a Brave website a call-list company has: merged, the call-list company survives|%|%',
    r.outcome = 'merged' AND r.company_id = b AND surviving_company(a) = b, to_jsonb(r);
  RAISE NOTICE 'case|the public-list record now belongs to the survivor, with one found check by Brave|%|%',
    (SELECT surviving_company(company_id) FROM company_sources WHERE source = 'npri' AND source_record_id = 'zz-m-1') = b
      AND (SELECT count(*) FROM website_checks WHERE company_id = b AND outcome = 'found' AND how = 'brave'
                                                AND domain = 'zz-b.example') = 1, '';
  RAISE NOTICE 'case|Daniel''s verdict on the merged company shows on the survivor (current_verdicts)|%|%',
    EXISTS (SELECT 1 FROM current_verdicts WHERE company_id = b AND profile = 'sample' AND decided_how = 'human'
                                           AND verdict = 'formulator'), '';
  RAISE NOTICE 'case|the survivor''s own stage row carries on (done)|%|%',
    (SELECT state FROM stage_status WHERE search_id = s AND company_id = b) = 'done', '';
  SELECT * INTO r FROM set_company_website(n, 'zz-o.example', 'brave', s, 'name check passed (test)');
  RAISE NOTICE 'case|a Brave website a company not on the call list has: still a hand check (0003)|%|%',
    r.outcome = 'set_aside' AND r.reason LIKE '%check by hand' AND surviving_company(n) = n
      AND EXISTS (SELECT 1 FROM website_checks WHERE company_id = n AND outcome = 'needs_review'), to_jsonb(r);
  SELECT * INTO r FROM set_company_website(x, 'zz-b.example', 'brave', s, 'name check passed (test)');
  RAISE NOTICE 'case|two different websites are never merged|%|%',
    r.outcome = 'set_aside' AND surviving_company(x) = x AND r.reason LIKE '%different websites%', to_jsonb(r);

  -- Earlier hand checks for the recheck: C (owner on the call list), E (owner not), G (to be back-dated).
  d2 := (SELECT surviving_company(company_id) FROM company_sources WHERE source = 'call_list' AND source_record_id = 'zz test d2 paint');
  INSERT INTO website_checks (company_id, search_id, outcome, how, domain, note) VALUES
    (c, s, 'needs_review', 'brave', 'zz-d.example', 'website already belongs to company ' || d || ': check by hand'),
    (e, s, 'needs_review', 'brave', 'zz-o.example', 'website already belongs to company ' || o || ': check by hand'),
    (g, s, 'needs_review', 'brave', 'zz-d2.example', 'zz-old-check');
END
\$m\$;
RESET ROLE;
UPDATE website_checks SET checked_at = now() - interval '100 days' WHERE note = 'zz-old-check';
SET LOCAL ROLE leadgen_app;
DO \$r\$
DECLARE
  s bigint := (SELECT search_id FROM searches WHERE request = '{\"zz\": \"0008\"}');
  c bigint := (SELECT surviving_company(company_id) FROM company_sources WHERE source = 'npri' AND source_record_id = 'zz-m-4');
  d bigint := (SELECT company_id FROM company_sources WHERE source = 'call_list' AND source_record_id = 'zz test d paint');
  e bigint := (SELECT company_id FROM company_sources WHERE source = 'npri' AND source_record_id = 'zz-m-5');
  g bigint := (SELECT company_id FROM company_sources WHERE source = 'npri' AND source_record_id = 'zz-m-6');
  spend_before bigint := (SELECT count(*) FROM spend);
  got jsonb := '[]';
  r record;
BEGIN
  FOR r IN SELECT * FROM recheck_website_reviews(s) LOOP
    got := got || jsonb_build_array(jsonb_build_object('company', r.company_id, 'survivor', r.survivor, 'outcome', r.outcome));
  END LOOP;
  RAISE NOTICE 'case|recheck: a recent hand check whose website a call-list company has is merged into it|%|%',
    surviving_company(c) = d AND got @> jsonb_build_array(jsonb_build_object('company', c, 'survivor', d, 'outcome', 'merged'))
      AND EXISTS (SELECT 1 FROM website_checks WHERE company_id = d AND outcome = 'found' AND note LIKE 'from the Brave check of %'),
    got;
  RAISE NOTICE 'case|recheck: one whose owner isn''t on the call list is left as it is|%|%',
    surviving_company(e) = e AND NOT got @> jsonb_build_array(jsonb_build_object('company', e)), got;
  RAISE NOTICE 'case|recheck: one older than 90 days is left as it is|%|%',
    surviving_company(g) = g AND NOT got @> jsonb_build_array(jsonb_build_object('company', g)), got;
  RAISE NOTICE 'case|recheck: no spend row (no Brave query)|%|%', (SELECT count(*) FROM spend) = spend_before, '';
  RAISE NOTICE 'case|recheck: exactly one company tried|%|%', jsonb_array_length(got) = 1, got;
END
\$r\$;
DO \$v\$
DECLARE
  s bigint := (SELECT search_id FROM searches WHERE request = '{\"zz\": \"0008\"}');
  q text := \$zzq\$${save_query}\$zzq\$;
  p bigint; k bigint; rr bigint;
  id_of text := 'SELECT surviving_company(company_id) FROM company_sources WHERE source = \$1 AND source_record_id = \$2';
  r record;
BEGIN
  PERFORM * FROM save_source_records(s, \$rows\$[
    $(npri zz-m-7 'Zz Test P Paint' 'M5V 2A7' 2024), $(cl 'zz test k paint' 'Zz Test K Paint' zz-k.example),
    $(npri zz-m-8 'Zz Test R Paint' 'M5V 2A8' 2024)
  ]\$rows\$::jsonb);
  EXECUTE id_of INTO p USING 'npri', 'zz-m-7';  EXECUTE id_of INTO k USING 'call_list', 'zz test k paint';
  EXECUTE id_of INTO rr USING 'npri', 'zz-m-8';
  EXECUTE q INTO r USING jsonb_build_object('outcome', 'found', 'company_id', p, 'domain', 'zz-k.example',
                                            'search_id', s, 'note', 'name check passed (test)');
  RAISE NOTICE 'case|the finder''s Save result: a merge sets nothing aside, and both rows carry on as the survivor|%|%',
    r.outcome = 'merged' AND r.aside_reason IS NULL AND r.set_aside = 0
      AND (SELECT state FROM stage_status WHERE search_id = s AND company_id = p) = 'done'
      AND (SELECT state FROM stage_status WHERE search_id = s AND company_id = k) = 'done' AND surviving_company(p) = k,
    to_jsonb(r);
  EXECUTE q INTO r USING jsonb_build_object('outcome', 'found', 'company_id', rr, 'domain', 'zz-o.example',
                                            'search_id', s, 'note', 'name check passed (test)');
  RAISE NOTICE 'case|the finder''s Save result: a hand check still sets that company aside, and only it|%|%',
    r.aside_reason LIKE '%check by hand' AND r.set_aside = 1
      AND (SELECT state FROM stage_status WHERE search_id = s AND company_id = rr) = 'set_aside',
    to_jsonb(r);
END
\$v\$;
ROLLBACK;"

out8="$(printf '%s\n' "$sql8" | docker compose exec -T postgres \
          psql -X -q -t -A -v ON_ERROR_STOP=1 -v VERBOSITY=terse -U postgres -d leadgen 2>&1)"; code=$?
if [ "$code" -ne 0 ]; then
  fail "the 0008 cases ran" "$(printf '%s\n' "$out8" | grep -m1 -E 'ERROR|FATAL' || printf '%s\n' "$out8" | head -n 3)"
fi
echo "Brave websites of call-list companies (0008):"
while IFS='|' read -r _ label ok detail; do
  if [ "$ok" = t ] || [ "$ok" = true ]; then pass "$label"; else fail "$label" "got: $detail"; fi
done < <(printf '%s\n' "$out8" | grep -E '^NOTICE: +case\|')

# 0009: Daniel's hand merges. Made-up rows saved as the data login; the merges run as postgres, the only
# login allowed to run them. Inside BEGIN ... ROLLBACK.
sql9="BEGIN;
SET LOCAL ROLE leadgen_app;
DO \$h\$
DECLARE s bigint;
BEGIN
  INSERT INTO searches (request, profile, country, centre, radius_km, segments, spend_cap_usd,
                        max_contacts_per_company, dry_run, status, is_test)
  VALUES ('{\"zz\": \"0009\"}', 'sample', 'CA', 'Toronto, ON', 100, ARRAY['coatings'], 1, 5, true, 'running', true)
  RETURNING search_id INTO s;
  PERFORM * FROM save_source_records(s, \$rows\$[
    $(npri zz-h-1 'Zz Test H Paint Ltd' 'M5V 3A1' 2024), $(cl 'zz test h paint' 'Zz Test H Paint' zz-h.example)
  ]\$rows\$::jsonb);
  PERFORM * FROM set_company_website(
    (SELECT surviving_company(company_id) FROM company_sources WHERE source = 'npri' AND source_record_id = 'zz-h-1'),
    'zz-h.ca.example', 'source', s, 'its source gave it');
END
\$h\$;
DO \$d\$
BEGIN
  PERFORM * FROM hand_merge_company(1, 2, 'zz test');
  RAISE NOTICE 'case|the data login can''t run a hand merge|false|it ran';
EXCEPTION WHEN insufficient_privilege THEN
  RAISE NOTICE 'case|the data login can''t run a hand merge|true|';
END
\$d\$;
RESET ROLE;
DO \$m\$
DECLARE
  ca bigint := (SELECT surviving_company(company_id) FROM company_sources WHERE source = 'npri' AND source_record_id = 'zz-h-1');
  cl bigint := (SELECT surviving_company(company_id) FROM company_sources WHERE source = 'call_list' AND source_record_id = 'zz test h paint');
  r record;
BEGIN
  RAISE NOTICE 'case|set up: two companies, each with its own website|%|%',
    ca <> cl AND (SELECT domain FROM companies WHERE company_id = ca) = 'zz-h.ca.example'
      AND (SELECT domain FROM companies WHERE company_id = cl) = 'zz-h.example', jsonb_build_array(ca, cl);
  BEGIN
    PERFORM * FROM hand_merge_company(cl, ca, '  ');
    RAISE NOTICE 'case|a hand merge with no reason is refused|false|it ran';
  EXCEPTION WHEN check_violation THEN
    RAISE NOTICE 'case|a hand merge with no reason is refused|true|';
  END;
  BEGIN
    PERFORM * FROM hand_merge_company(cl, -1, 'zz test');
    RAISE NOTICE 'case|a hand merge with an unknown company is refused|false|it ran';
  EXCEPTION WHEN foreign_key_violation THEN
    RAISE NOTICE 'case|a hand merge with an unknown company is refused|true|';
  END;
  SELECT * INTO r FROM hand_merge_company(cl, ca, 'zz test: one company on two websites');
  RAISE NOTICE 'case|two websites merge by hand, into the company Daniel names|%|%',
    r.outcome = 'merged' AND r.company_id = ca AND surviving_company(cl) = ca, to_jsonb(r);
  RAISE NOTICE 'case|the duplicate keeps its website, and a lookup by it follows to the survivor|%|%',
    (SELECT surviving_company(company_id) FROM companies WHERE domain = 'zz-h.example') = ca, '';
  RAISE NOTICE 'case|the call-list record now belongs to the survivor|%|%',
    (SELECT surviving_company(company_id) FROM company_sources
      WHERE source = 'call_list' AND source_record_id = 'zz test h paint') = ca, '';
  SELECT * INTO r FROM hand_merge_company(cl, ca, 'zz test again');
  RAISE NOTICE 'case|the same hand merge again changes nothing|%|%', r.outcome = 'unchanged', to_jsonb(r);
END
\$m\$;
ROLLBACK;"

out9="$(printf '%s\n' "$sql9" | docker compose exec -T postgres \
          psql -X -q -t -A -v ON_ERROR_STOP=1 -v VERBOSITY=terse -U postgres -d leadgen 2>&1)"; code=$?
if [ "$code" -ne 0 ]; then
  fail "the 0009 cases ran" "$(printf '%s\n' "$out9" | grep -m1 -E 'ERROR|FATAL' || printf '%s\n' "$out9" | head -n 3)"
fi
echo "Hand merges (0009):"
while IFS='|' read -r _ label ok detail; do
  if [ "$ok" = t ] || [ "$ok" = true ]; then pass "$label"; else fail "$label" "got: $detail"; fi
done < <(printf '%s\n' "$out9" | grep -E '^NOTICE: +case\|')


left="$(docker compose exec -T postgres psql -X -q -t -A -U postgres -d leadgen \
          -c "SELECT count(*) FROM companies WHERE name LIKE 'Zz Test %'" 2>&1)"
if [ "$left" = 0 ]; then pass "nothing was kept (rolled back)"; else fail "nothing was kept (rolled back)" "$left made-up companies left"; fi

[ "$passed" -gt 0 ] || fail "the cases ran" "no case reported back"
echo "Discover database cases: $passed passed, $failed failed."
[ "$failed" -eq 0 ]
