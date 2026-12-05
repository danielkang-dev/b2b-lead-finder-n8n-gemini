#!/usr/bin/env bash
# Do-not-contact by person, and contacts on merged companies (open item 23, 0010_do_not_contact_person_match.sql,
# MVP session 3 step 3, 11 Nov 2026). Made-up companies (names starting "Zz Test", .example websites) saved the
# way the pipeline saves them; everything runs as the data login inside BEGIN ... ROLLBACK, so no row is left.
#
# Cases:
#   company_name_core(): legal endings dropped (Inc., Ltd, Co., Ltée), never emptied (the first word stays).
#   A person entry blocks the person when its company name matches any name the company is known by, with
#   legal endings ignored ("Acme Coatings Inc." blocks Pat Lee at "Acme Coatings Ltd"); through a name a source
#   found; through the company's website or the contact's email domain; at a company merged into another.
#   The same person name at an unrelated company still saves. A person entry needs a company name or website.
#   The same entry twice changes nothing. Email and phone blocks still work. A contact given a merged company
#   is saved on the survivor, and matches a contact saved on the duplicate before the merge (no copy).
#   The export's own query (scripts/export_xlsx.py) marks a contact blocked by an opt-out added after it was
#   saved (an email entry; a person entry with "Inc." for a company stored as "Ltd"), and leaves the others.
#
# Usage: tests/contact_db_cases.sh    Exit 0 = every case behaved as expected.

set -u

repo_root="$(cd "$(dirname "$0")/.." && pwd)"
cd "$repo_root" || exit 1

if ! docker compose ps --status running --services 2>/dev/null | grep -qx postgres; then
  echo "contact_db_cases: the postgres container isn't running (docker compose up -d)"
  exit 1
fi

passed=0
failed=0
pass () { printf 'pass  %s\n' "$1"; passed=$((passed + 1)); }
fail () { printf 'FAIL  %s\n      %s\n' "$1" "$2"; failed=$((failed + 1)); }

sql=$(cat <<'SQL'
BEGIN;
SET LOCAL ROLE leadgen_app;
DO $c$
DECLARE
  r record;
  acme bigint; other bigint; trade bigint; web bigint; old bigint; new bigint; plain bigint;
  kept bigint;
  co text := 'SELECT company_id FROM save_company(''zz-test'', $1, $2, p_domain => $3, p_country => ''CA'')';
BEGIN
  RAISE NOTICE 'case|company_name_core drops legal endings: Inc., Ltd, Co. Ltd, Ltée|%|%',
    company_name_core('Zz Acme Coatings Inc.') = 'zz acme coatings' AND company_name_core('Zz Acme Coatings Ltd') = 'zz acme coatings'
      AND company_name_core('Zz Acme Co. Ltd') = 'zz acme' AND company_name_core('Zz Peinture Ltée') = 'zz peinture',
    jsonb_build_array(company_name_core('Zz Acme Co. Ltd'), company_name_core('Zz Peinture Ltée'));
  RAISE NOTICE 'case|company_name_core never empties a name: the first word always stays|%|%',
    company_name_core('Limited') = 'limited' AND company_name_core('Limited Co') = 'limited',
    jsonb_build_array(company_name_core('Limited'), company_name_core('Limited Co'));

  EXECUTE co INTO acme  USING 'zz-c-1', 'Zz Test Acme Coatings Ltd', 'zz-acme.example';
  EXECUTE co INTO other USING 'zz-c-2', 'Zz Test Other Paint Ltd', 'zz-other.example';
  EXECUTE co INTO trade USING 'zz-c-3', 'Zz Test Stored Name Ltd', 'zz-trade.example';
  PERFORM * FROM save_company('zz-test-2', 'zz-c-3b', 'Zz Test Trading Name', p_domain => 'zz-trade.example',
                              p_country => 'CA');  -- a second source, another name, the same website
  EXECUTE co INTO web   USING 'zz-c-4', 'Zz Test Web Paint', 'zz-web.example';
  EXECUTE co INTO old   USING 'zz-c-5', 'Zz Test Old Name Paint', NULL;
  EXECUTE co INTO new   USING 'zz-c-6', 'Zz Test New Name Paint', 'zz-new.example';
  EXECUTE co INTO plain USING 'zz-c-7', 'Zz Test Plain Paint', 'zz-plain.example';

  INSERT INTO do_not_contact (person_name, company_name, added_by) VALUES
    ('Pat Lee', 'Zz Test Acme Coatings Inc.', 'test'),
    ('Lee Moss', 'Zz Test Trading Name Corp', 'test'),
    ('Mo Merge', 'Zz Test Old Name Paint', 'test');
  INSERT INTO do_not_contact (person_name, company_domain, added_by) VALUES
    ('Dee Web', 'zz-web.example', 'test'),
    ('Ed Mail', 'zz-mail.example', 'test');
  INSERT INTO do_not_contact (email, added_by) VALUES ('optout@zz-plain.example', 'test');
  INSERT INTO do_not_contact (phone, added_by) VALUES ('+14165550177', 'test');

  SELECT * INTO r FROM save_contact(acme, 'test', p_full_name => 'Pat  LEE', p_title => 'Lab Manager');
  RAISE NOTICE 'case|"Acme Coatings Inc." blocks Pat Lee at "Acme Coatings Ltd" (legal endings ignored)|%|%',
    r.outcome = 'blocked' AND r.reason = 'this person is on the do-not-contact list', to_jsonb(r);
  SELECT * INTO r FROM save_contact(other, 'test', p_full_name => 'Pat Lee');
  RAISE NOTICE 'case|the same person name at an unrelated company still saves|%|%', r.outcome = 'added', to_jsonb(r);
  SELECT * INTO r FROM save_contact(trade, 'test', p_full_name => 'Lee Moss');
  RAISE NOTICE 'case|a person entry matches through a name a source found for the company (not its stored name)|%|%',
    r.outcome = 'blocked' AND (SELECT name FROM companies WHERE company_id = trade) = 'Zz Test Stored Name Ltd'
      AND EXISTS (SELECT 1 FROM company_sources WHERE company_id = trade AND name_as_found = 'Zz Test Trading Name'),
    to_jsonb(r);
  SELECT * INTO r FROM save_contact(web, 'test', p_full_name => 'Dee Web');
  RAISE NOTICE 'case|a person entry with only the company''s website blocks at that company|%|%',
    r.outcome = 'blocked', to_jsonb(r);
  SELECT * INTO r FROM save_contact(plain, 'test', p_full_name => 'Ed Mail', p_email => 'ed@zz-mail.example',
                                    p_email_status => 'verified', p_casl_basis => 'vendor');
  RAISE NOTICE 'case|a person entry''s website also matches the contact''s email domain|%|%',
    r.outcome = 'blocked', to_jsonb(r);

  -- A contact saved on the old record before the merge, then the merge.
  SELECT * INTO r FROM save_contact(old, 'test', p_full_name => 'Kim Before', p_title => 'Chemist');
  kept := r.contact_id;
  SELECT * INTO r FROM merge_company(old, new, 'zz test: the same company');
  RAISE NOTICE 'case|set up: the old record merged into the new one|%|%', r.outcome = 'merged' AND r.company_id = new,
    to_jsonb(r);
  SELECT * INTO r FROM save_contact(new, 'test', p_full_name => 'Mo Merge');
  RAISE NOTICE 'case|a person entry naming a company that was merged blocks at the survivor|%|%',
    r.outcome = 'blocked', to_jsonb(r);
  SELECT * INTO r FROM save_contact(old, 'test', p_full_name => 'Jo After');
  RAISE NOTICE 'case|a contact given the merged company''s id is saved on the survivor|%|%',
    r.outcome = 'added' AND (SELECT company_id FROM contacts WHERE contact_id = r.contact_id) = new, to_jsonb(r);
  SELECT * INTO r FROM save_contact(new, 'test', p_full_name => 'kim before', p_title => 'Senior Chemist');
  RAISE NOTICE 'case|a contact saved on the duplicate before the merge is matched, not copied|%|%',
    r.outcome = 'updated' AND r.contact_id = kept
      AND (SELECT count(*) FROM contacts WHERE name_key = 'kim before') = 1, to_jsonb(r);

  SELECT * INTO r FROM save_contact(plain, 'test', p_full_name => 'Opt Out', p_email => 'optout@zz-plain.example',
                                    p_email_status => 'verified', p_casl_basis => 'vendor');
  RAISE NOTICE 'case|a listed email is still blocked|%|%', r.outcome = 'blocked', to_jsonb(r);
  SELECT * INTO r FROM save_contact(plain, 'test', p_full_name => 'Phone Out', p_direct_phone => '+14165550177');
  RAISE NOTICE 'case|a listed phone is still blocked|%|%', r.outcome = 'blocked', to_jsonb(r);
  SELECT * INTO r FROM save_contact(plain, 'test', p_full_name => 'Free Person', p_email => 'free@zz-plain.example',
                                    p_email_status => 'verified', p_casl_basis => 'vendor');
  RAISE NOTICE 'case|a contact who isn''t listed saves|%|%', r.outcome = 'added', to_jsonb(r);

  INSERT INTO do_not_contact (person_name, company_domain, added_by) VALUES ('Dee Web', 'zz-web.example', 'test')
    ON CONFLICT DO NOTHING;
  RAISE NOTICE 'case|the same person entry twice changes nothing|%|%',
    (SELECT count(*) FROM do_not_contact WHERE person_name = 'Dee Web') = 1, '';
  BEGIN
    INSERT INTO do_not_contact (person_name, added_by) VALUES ('No Company', 'test');
    RAISE NOTICE 'case|a person entry with no company name or website is refused|false|it was saved';
  EXCEPTION WHEN check_violation THEN
    RAISE NOTICE 'case|a person entry with no company name or website is refused|true|';
  END;
  BEGIN
    INSERT INTO do_not_contact (company_domain, added_by) VALUES ('zz-alone.example', 'test');
    RAISE NOTICE 'case|a company website on its own is refused as a person entry (use domain)|false|it was saved';
  EXCEPTION WHEN check_violation THEN
    RAISE NOTICE 'case|a company website on its own is refused as a person entry (use domain)|true|';
  END;
END
$c$;
ROLLBACK;
SQL
)

out="$(printf '%s\n' "$sql" | docker compose exec -T postgres \
         psql -X -q -t -A -v ON_ERROR_STOP=1 -v VERBOSITY=terse -U postgres -d leadgen 2>&1)"; code=$?
if [ "$code" -ne 0 ]; then
  fail "the cases ran" "$(printf '%s\n' "$out" | grep -m1 -E 'ERROR|FATAL' || printf '%s\n' "$out" | head -n 3)"
fi
echo "Do-not-contact by person, contacts on merged companies (0010):"
while IFS='|' read -r _ label ok detail; do
  if [ "$ok" = t ] || [ "$ok" = true ]; then pass "$label"; else fail "$label" "got: $detail"; fi
done < <(printf '%s\n' "$out" | grep -E '^NOTICE: +case\|')

# The export's own query (scripts/export_xlsx.py, QUERY) re-checks each contact against do-not-contact entries
# added after the contact was saved (open item 17, session 3 step 7). Data login, inside BEGIN ... ROLLBACK.
query="$(python3 -c '
import sys
sys.path.insert(0, "scripts")
import export_xlsx as ex
print(ex.QUERY.format(sid="(SELECT search_id FROM searches WHERE request = '"'"'{\"zz\": \"export\"}'"'"')"))
')" || { echo "contact_db_cases: couldn't read the export's query"; exit 1; }
src='{"source": "npri", "source_record_id": "zz-x-1", "name": "Zz Test Export Paint Ltd", "street": "1 Test St",
      "city": "Toronto", "province": "ON", "postal_code": "M5V 4A1", "country": "CA", "latitude": "43.700000",
      "longitude": "-79.400000", "location_quality": "exact", "industry_code": "325510", "employees_low": "",
      "employees_high": "", "source_detail": "NPRI facility Test plant, last report 2024; Open Government Licence - Canada"}'
sqlx="BEGIN;
SET LOCAL ROLE leadgen_app;
DO \$x\$
DECLARE s bigint; c bigint;
BEGIN
  INSERT INTO searches (request, profile, country, centre, radius_km, segments, spend_cap_usd,
                        max_contacts_per_company, dry_run, status, is_test)
  VALUES ('{\"zz\": \"export\"}', 'sample', 'CA', 'Toronto, ON', 100, ARRAY['coatings'], 1, 5, true, 'running', true)
  RETURNING search_id INTO s;
  PERFORM * FROM save_source_records(s, '[$src]'::jsonb);
  c := (SELECT surviving_company(company_id) FROM company_sources WHERE source = 'npri' AND source_record_id = 'zz-x-1');
  PERFORM * FROM set_company_website(c, 'zz-export.example', 'source', s, 'zz test');
  PERFORM * FROM save_contact(c, 'clay', p_full_name => 'Pat Later', p_title => 'Lab Manager', p_title_group => 'technical');
  PERFORM * FROM save_contact(c, 'clay', p_full_name => 'Mo Mail', p_email => 'mo@zz-export.example',
                              p_email_status => 'verified', p_casl_basis => 'vendor', p_title_group => 'technical');
  PERFORM * FROM save_contact(c, 'clay', p_full_name => 'Free Stays', p_title_group => 'purchasing');
  -- opt-outs that arrive after the import
  INSERT INTO do_not_contact (person_name, company_name, added_by) VALUES ('Pat Later', 'Zz Test Export Paint Inc.', 'test');
  INSERT INTO do_not_contact (email, added_by) VALUES ('mo@zz-export.example', 'test');
END
\$x\$;
$query;
ROLLBACK;"
outx="$(printf '%s\n' "$sqlx" | docker compose exec -T postgres \
          psql -X -q -t -A -v ON_ERROR_STOP=1 -v VERBOSITY=terse -U postgres -d leadgen 2>&1)"; code=$?
got="$(printf '%s\n' "$outx" | grep '^{' | jq -c '[.companies[] | select(.name == "Zz Test Export Paint Ltd")
        | .contacts[] | {(.full_name): .blocked}] | add' 2>&1)"
want='{"Mo Mail":"email on the do-not-contact list","Pat Later":"person on the do-not-contact list","Free Stays":null}'
if [ "$code" -eq 0 ] && [ "$(printf '%s' "$got" | jq -S -c .)" = "$(printf '%s' "$want" | jq -S -c .)" ]; then
  pass "the export's query re-checks each contact against opt-outs added after the import (email; person, legal endings ignored)"
else
  fail "the export's query re-checks each contact against opt-outs added after the import (email; person, legal endings ignored)" \
       "got: $(printf '%s' "${got:-$outx}" | head -c 300)"
fi

left="$(docker compose exec -T postgres psql -X -q -t -A -U postgres -d leadgen \
          -c "SELECT (SELECT count(*) FROM companies WHERE name LIKE 'Zz Test %') + (SELECT count(*) FROM do_not_contact WHERE added_by = 'test')" 2>&1)"
if [ "$left" = 0 ]; then pass "nothing was kept (rolled back)"; else fail "nothing was kept (rolled back)" "$left made-up rows left"; fi

[ "$passed" -gt 2 ] || fail "the cases ran" "no case reported back"
echo "Contact database cases: $passed passed, $failed failed."
[ "$failed" -eq 0 ]
