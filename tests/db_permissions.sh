#!/usr/bin/env bash
# Database permission and rule tests (Gate S step 5; first run in step 7).
#
# Runs against the local leadgen database, mostly as the data login, leadgen_app.
# Every case runs inside BEGIN ... ROLLBACK, so it leaves no rows behind, even
# if a case unexpectedly succeeds. Made-up data only: .example domains and
# 555-01xx phone numbers. Spend limits are read from the settings table, never
# hard-coded. Ends with the second-run check: migrate.sh applies nothing, and
# the schema, settings, centres and the migrations record are identical before
# and after.
#
# Trimmed 14 Oct 2026 (build level Standard) to the cases that protect money,
# data and compliance; permission edge cases were dropped (STATUS.md decisions).
# Local stack only: never run it against a live database.
#
# Usage: tests/db_permissions.sh    Exit 0 = every case behaved as expected.

set -u

repo_root="$(cd "$(dirname "$0")/.." && pwd)"
cd "$repo_root" || exit 1

if ! docker compose ps --status running --services 2>/dev/null | grep -qx postgres; then
  echo "db_permissions: the postgres container isn't running (docker compose up -d)"
  exit 1
fi

scratch="$(mktemp -d "${TMPDIR:-/tmp}/leadgen-db-permissions.XXXXXX")" || exit 1
trap 'rm -rf "$scratch"' EXIT

passed=0
failed=0

# psql inside the container, over its own socket: no password needed or passed.
# run_sql <login> <database>   SQL on stdin; prints results and errors.
run_sql () {
  docker compose exec -T postgres \
    psql -X -q -t -A -v ON_ERROR_STOP=1 -v VERBOSITY=verbose -U "$1" -d "$2" 2>&1
}

first_error () {
  printf '%s\n' "$1" | grep -m1 -E 'ERROR|FATAL|error' || printf '%s\n' "$1" | head -n 3
}
pass () { printf 'pass  %s\n' "$1"; passed=$((passed + 1)); }
fail () { printf 'FAIL  %s\n      %s\n' "$1" "$2"; failed=$((failed + 1)); }

# run_case <label> <expect> <login> <database> <sql>
#   expect "ok": the SQL must run without error (its ASSERTs included).
#   otherwise:   the SQL must fail, with an error matching that pattern (grep -E).
# The SQL always runs inside BEGIN ... ROLLBACK.
run_case () {
  local label="$1" expect="$2" out code
  out="$(printf 'BEGIN;\n%s\nROLLBACK;\n' "$5" | run_sql "$3" "$4")"; code=$?
  if [ "$expect" = ok ]; then
    if [ "$code" -eq 0 ]; then pass "$label"; else fail "$label" "$(first_error "$out")"; fi
  elif [ "$code" -ne 0 ] && printf '%s' "$out" | grep -qE -- "$expect"; then
    pass "$label"
  elif [ "$code" -eq 0 ]; then
    fail "$label" "expected an error matching '$expect', but it ran"
  else
    fail "$label" "expected an error matching '$expect', got: $(first_error "$out")"
  fi
}

# Case helpers, SQL on stdin:
#   ok   <label> [login] [database]
#   err  <label> <pattern> [login] [database]
#   okf / errf: the same, with the fixture below run first in the same transaction.
ok   () { local sql; IFS= read -r -d '' sql; run_case "$1" ok "${2:-leadgen_app}" "${3:-leadgen}" "$sql"; }
err  () { local sql; IFS= read -r -d '' sql; run_case "$1" "$2" "${3:-leadgen_app}" "${4:-leadgen}" "$sql"; }
okf  () { local sql; IFS= read -r -d '' sql; run_case "$1" ok leadgen_app leadgen "$fixture$sql"; }
errf () { local sql; IFS= read -r -d '' sql; run_case "$1" "$2" leadgen_app leadgen "$fixture$sql"; }

# expect_no_connect <label> <login> <database>
expect_no_connect () {
  local out code
  out="$(printf 'SELECT 1;\n' | run_sql "$2" "$3")"; code=$?
  if [ "$code" -ne 0 ] && printf '%s' "$out" | grep -q 'permission denied for database'; then
    pass "$1"
  else
    fail "$1" "expected 'permission denied for database', got exit $code: $(first_error "$out")"
  fi
}

# Fixture: a running search, a company and a contact, added as the data login in
# the case's own transaction (so rolled back with it). Their ids are kept in
# transaction settings: current_setting('test.search_id') and so on.
IFS= read -r -d '' fixture <<'SQL'
DO $fixture$
DECLARE s bigint; c bigint; k bigint;
BEGIN
  INSERT INTO searches (request, profile, country, centre, radius_km, segments, spend_cap_usd,
                        max_contacts_per_company, dry_run, status)
  VALUES ('{"profile": "sample"}', 'sample', 'CA', 'Toronto, ON', 100, ARRAY['inks'],
          (SELECT max_spend_per_search_usd FROM settings), 5, false, 'running')
  RETURNING search_id INTO s;
  INSERT INTO companies (name, domain, country)
  VALUES ('Fixture Coatings Ltd', 'fixture-coatings.example', 'CA')
  RETURNING company_id INTO c;
  INSERT INTO contacts (company_id, full_name, source)
  VALUES (c, 'Pat Fixture', 'test')
  RETURNING contact_id INTO k;
  PERFORM set_config('test.search_id', s::text, true),
          set_config('test.company_id', c::text, true),
          set_config('test.contact_id', k::text, true);
END
$fixture$;
SQL

# Prices for the made-up services the spend cases use (0002). Prices are
# read-only to the data login, so they're added as postgres in the case's own
# transaction (rolled back with it); then the case runs as the data login.
IFS= read -r -d '' price_fixture <<'SQL'
INSERT INTO prices (service, unit, usd_per_unit, free_units_per_month, valid_from, valid_to, source, checked_on) VALUES
  ('test',      'requests', 0.01,  NULL, '2000-01-01', NULL,         'made-up test price', '2026-10-20'),
  ('test-free', 'credits',  0.025, 50,   '2000-01-01', NULL,         'made-up test price with a monthly free allowance', '2026-10-20'),
  ('test-old',  'requests', 0.01,  NULL, '2000-01-01', '2000-12-31', 'made-up test price that has ended', '2026-10-20');
SET LOCAL ROLE leadgen_app;
SQL
okp  () { local sql; IFS= read -r -d '' sql; run_case "$1" ok postgres leadgen "$price_fixture$fixture$sql"; }
errp () { local sql; IFS= read -r -d '' sql; run_case "$1" "$2" postgres leadgen "$price_fixture$fixture$sql"; }

tables="settings centres schema_migrations searches companies company_sources classifications
        contacts lookups_cache spend spend_actual stage_status do_not_contact error_log
        prices website_checks human_verdicts"


echo "Logins and lockdown:"

ok "neither login is a superuser or can make roles or databases" postgres <<'SQL'
DO $t$ BEGIN
  ASSERT (SELECT count(*) FROM pg_roles WHERE rolname IN ('leadgen_app', 'n8n')) = 2,
    'leadgen_app or n8n is missing';
  ASSERT NOT EXISTS (SELECT 1 FROM pg_roles
                      WHERE rolname IN ('leadgen_app', 'n8n')
                        AND (rolsuper OR rolcreaterole OR rolcreatedb OR rolreplication OR rolbypassrls)),
    'a login has more powers than it should';
END $t$;
SQL
expect_no_connect "the data login can't reach the n8n database" leadgen_app n8n
expect_no_connect "n8n's login (which can delete) can't reach the leadgen database" n8n leadgen
err "the data login can't create a table" '42501: permission denied for schema public' <<'SQL'
CREATE TABLE zz_test (id int);
SQL


echo "Reads:"

ok "reads settings: one row, CA and ON, limits in order" <<'SQL'
DO $t$ BEGIN
  ASSERT (SELECT count(*) FROM settings) = 1, 'settings should have exactly one row';
  ASSERT (SELECT allowed_countries = ARRAY['CA'] AND allowed_provinces = ARRAY['ON'] FROM settings),
    'allowed countries or provinces aren''t CA and ON';
  ASSERT (SELECT dry_run_cap_usd >= 0 AND dry_run_cap_usd <= max_spend_per_search_usd FROM settings),
    'spend limits are out of order';
END $t$;
SQL
ok "reads centres: the six, in contract order" <<'SQL'
DO $t$ BEGIN
  ASSERT (SELECT string_agg(name, '; ' ORDER BY list_order) FROM centres)
       = 'Toronto, ON; Mississauga, ON; Hamilton, ON; Kitchener, ON; London, ON; Ottawa, ON',
    'centres differ from the contract list';
  ASSERT NOT EXISTS (SELECT 1 FROM centres WHERE latitude IS NULL OR location_source IS NULL),
    'a centre has no map point or no source for it';
END $t$;
SQL


echo "No deletes, no schema changes:"

for t in $tables; do
  run_case "$t: delete refused"   "42501: permission denied for table $t" leadgen_app leadgen "DELETE FROM $t;"
  run_case "$t: truncate refused" "42501: permission denied for table $t" leadgen_app leadgen "TRUNCATE $t;"
done
run_case "companies: drop table refused" "42501: must be owner of table companies" leadgen_app leadgen "DROP TABLE companies;"


echo "Read-only and add-only tables:"

run_case "settings: add refused"            "42501: permission denied for table settings" leadgen_app leadgen \
  "INSERT INTO settings (max_spend_per_search_usd, dry_run_cap_usd, allowed_countries, allowed_provinces) VALUES (1, 1, ARRAY['CA'], ARRAY['ON']);"
run_case "settings: change refused"         "42501: permission denied for table settings" leadgen_app leadgen \
  "UPDATE settings SET max_spend_per_search_usd = max_spend_per_search_usd;"
run_case "centres: change refused"          "42501: permission denied for table centres" leadgen_app leadgen \
  "UPDATE centres SET city = city;"
run_case "prices: add refused"              "42501: permission denied for table prices" leadgen_app leadgen \
  "INSERT INTO prices (service, unit, usd_per_unit, valid_from, source, checked_on) VALUES ('brave', 'queries', 0, '2026-01-01', 'cheaper', '2026-10-20');"
run_case "prices: change refused"           "42501: permission denied for table prices" leadgen_app leadgen \
  "UPDATE prices SET usd_per_unit = 0;"
for pair in spend:hold_basis spend_actual:cost_basis do_not_contact:reason website_checks:note human_verdicts:note; do
  t="${pair%%:*}"; c="${pair#*:}"
  run_case "$t: change refused (add-only)" "42501: permission denied for table $t" leadgen_app leadgen \
    "UPDATE $t SET $c = $c;"
done


echo "Ids and keys:"

errf "SET company_id = DEFAULT refused" '42501: permission denied for table companies' <<'SQL'
UPDATE companies SET company_id = DEFAULT WHERE company_id = current_setting('test.company_id')::bigint;
SQL
errf "SET contact_id = DEFAULT refused" '42501: permission denied for table contacts' <<'SQL'
UPDATE contacts SET contact_id = DEFAULT WHERE contact_id = current_setting('test.contact_id')::bigint;
SQL
err "choosing an id with OVERRIDING SYSTEM VALUE refused" '42501: permission denied for table companies' <<'SQL'
INSERT INTO companies (company_id, name) OVERRIDING SYSTEM VALUE VALUES (999999999, 'Chosen Id Ltd');
SQL
errf "a contact can't move to another company" '42501: permission denied for table contacts' <<'SQL'
UPDATE contacts SET company_id = company_id WHERE contact_id = current_setting('test.contact_id')::bigint;
SQL
errf "a search's spend cap can't be changed after it's added" '42501: permission denied for table searches' <<'SQL'
UPDATE searches SET spend_cap_usd = spend_cap_usd + 100 WHERE search_id = current_setting('test.search_id')::bigint;
SQL
errf "a search's test marker can't be changed after it's added" '42501: permission denied for table searches' <<'SQL'
UPDATE searches SET is_test = true WHERE search_id = current_setting('test.search_id')::bigint;
SQL
ok "a search is not a test unless marked when it's added" <<'SQL'
DO $t$
DECLARE a bigint; b bigint;
BEGIN
  INSERT INTO searches (request, status, errors, finished_at)
  VALUES ('{}', 'rejected', '[{"field": "x"}]', now()) RETURNING search_id INTO a;
  INSERT INTO searches (request, status, errors, finished_at, is_test)
  VALUES ('{}', 'rejected', '[{"field": "x"}]', now(), true) RETURNING search_id INTO b;
  ASSERT (SELECT NOT is_test FROM searches WHERE search_id = a), 'an unmarked search counts as a test';
  ASSERT (SELECT is_test FROM searches WHERE search_id = b), 'the test marker wasn''t kept';
END $t$;
SQL
ok "every id column is GENERATED ALWAYS" postgres <<'SQL'
DO $t$ BEGIN
  ASSERT (SELECT count(*) FROM information_schema.columns
           WHERE table_schema = 'public' AND is_identity = 'YES' AND identity_generation = 'ALWAYS'
             AND (table_name::text, column_name::text) IN (
               ('searches', 'search_id'), ('companies', 'company_id'),
               ('company_sources', 'company_source_id'), ('classifications', 'classification_id'),
               ('contacts', 'contact_id'), ('lookups_cache', 'lookup_id'), ('spend', 'spend_id'),
               ('do_not_contact', 'dnc_id'), ('error_log', 'error_id'))) = 9,
    'an id column isn''t GENERATED ALWAYS';
  ASSERT NOT EXISTS (SELECT 1 FROM information_schema.columns
                      WHERE table_schema = 'public' AND is_identity = 'YES'
                        AND identity_generation <> 'ALWAYS'),
    'an identity column is BY DEFAULT';
END $t$;
SQL


echo "Allowed changes:"

ok "company: add, upsert by domain (same id), update a detail" <<'SQL'
DO $t$
DECLARE a bigint; b bigint;
BEGIN
  INSERT INTO companies (name, domain, country)
  VALUES ('Upsert Coatings Ltd', 'upsert-coatings.example', 'CA') RETURNING company_id INTO a;
  INSERT INTO companies (name, domain, country)
  VALUES ('Upsert Coatings Limited', 'upsert-coatings.example', 'CA')
  ON CONFLICT (domain) DO UPDATE SET name = EXCLUDED.name, last_seen_at = now()
  RETURNING company_id INTO b;
  ASSERT a = b, 'the upsert changed the company id';
  UPDATE companies SET employees = 40 WHERE company_id = a;
  ASSERT (SELECT name = 'Upsert Coatings Limited' AND employees = 40 FROM companies WHERE company_id = a),
    'the upsert or the update didn''t change the details';
END $t$;
SQL
ok "company: a missing domain can be filled in" <<'SQL'
DO $t$
DECLARE a bigint;
BEGIN
  INSERT INTO companies (name, country) VALUES ('No Website Yet Ltd', 'CA') RETURNING company_id INTO a;
  UPDATE companies SET domain = 'found-later.example' WHERE company_id = a;
  ASSERT (SELECT domain = 'found-later.example' FROM companies WHERE company_id = a),
    'the domain wasn''t filled in';
END $t$;
SQL
errf "company: a set domain can't be changed" '23514: companies.domain is already set' <<'SQL'
UPDATE companies SET domain = 'other-domain.example' WHERE company_id = current_setting('test.company_id')::bigint;
SQL
ok "search: a rejected request is logged with its raw body and blank checked fields" <<'SQL'
DO $t$
DECLARE s bigint;
BEGIN
  INSERT INTO searches (request, status, errors, finished_at)
  VALUES ('[1, 2, 3]', 'rejected', '[{"field": null, "message": "The request must be a JSON object."}]', now())
  RETURNING search_id INTO s;
  ASSERT (SELECT profile IS NULL AND dry_run IS NULL AND jsonb_typeof(request) = 'array'
            FROM searches WHERE search_id = s),
    'the rejected row isn''t as sent';
END $t$;
SQL
okf "search: running can become completed" <<'SQL'
UPDATE searches SET status = 'completed', finished_at = now()
 WHERE search_id = current_setting('test.search_id')::bigint;
SQL
errf "search: completed can't go back to running" "23514: Search [0-9]+ can't go from completed to running" <<'SQL'
UPDATE searches SET status = 'completed', finished_at = now()
 WHERE search_id = current_setting('test.search_id')::bigint;
UPDATE searches SET status = 'running' WHERE search_id = current_setting('test.search_id')::bigint;
SQL
errf "search: the dry-run flag can't be changed" '42501: permission denied for table searches' <<'SQL'
UPDATE searches SET dry_run = true WHERE search_id = current_setting('test.search_id')::bigint;
SQL
okf "classification: an upsert keeps one row per company, profile and model" <<'SQL'
DO $t$
DECLARE c bigint := current_setting('test.company_id')::bigint; a bigint; b bigint;
BEGIN
  INSERT INTO classifications (company_id, profile, model, verdict, confidence)
  VALUES (c, 'sample', 'test-model-1', 'unclear', 0.4) RETURNING classification_id INTO a;
  INSERT INTO classifications (company_id, profile, model, verdict, segment, confidence, quote, page_url)
  VALUES (c, 'sample', 'test-model-1', 'formulator', 'inks', 0.9, 'We formulate inks.',
          'https://fixture-coatings.example/about')
  ON CONFLICT (company_id, profile, model) DO UPDATE
    SET verdict = EXCLUDED.verdict, segment = EXCLUDED.segment, confidence = EXCLUDED.confidence,
        quote = EXCLUDED.quote, page_url = EXCLUDED.page_url, classified_at = now()
  RETURNING classification_id INTO b;
  ASSERT a = b, 'the upsert made a second classification';
END $t$;
SQL
errf "classification: a verdict without its quote and page is refused" '23514' <<'SQL'
INSERT INTO classifications (company_id, profile, model, verdict, confidence)
VALUES (current_setting('test.company_id')::bigint, 'sample', 'test-model-1', 'formulator', 0.9);
SQL
okf "company source: an upsert keeps one row per source record" <<'SQL'
DO $t$
DECLARE c bigint := current_setting('test.company_id')::bigint; a bigint; b bigint;
BEGIN
  INSERT INTO company_sources (company_id, source, source_record_id, name_as_found, city, province, country)
  VALUES (c, 'test', 'rec-1', 'FIXTURE COATINGS LTD', 'Toronto', 'ON', 'CA')
  RETURNING company_source_id INTO a;
  INSERT INTO company_sources (company_id, source, source_record_id, name_as_found, city, province, country)
  VALUES (c, 'test', 'rec-1', 'FIXTURE COATINGS LTD', 'Etobicoke', 'ON', 'CA')
  ON CONFLICT (source, source_record_id) DO UPDATE SET city = EXCLUDED.city, last_seen_at = now()
  RETURNING company_source_id INTO b;
  ASSERT a = b, 'the upsert made a second source row';
END $t$;
SQL
ok "cache: the same query in any key order or spacing finds the same row; a refresh overwrites it" <<'SQL'
DO $t$
DECLARE a bigint; b bigint;
BEGIN
  INSERT INTO lookups_cache (provider, query, result, expires_at)
  VALUES ('test', '{"name": "Pat Fixture", "domain": "fixture-coatings.example"}', '{"found": false}',
          now() + interval '30 days')
  RETURNING lookup_id INTO a;
  INSERT INTO lookups_cache (provider, query, result, expires_at)
  VALUES ('test', '{ "domain":"fixture-coatings.example","name":"Pat Fixture" }', '{"found": true}',
          now() + interval '60 days')
  ON CONFLICT (provider, query_hash) DO UPDATE
    SET result = EXCLUDED.result, fetched_at = now(), expires_at = EXCLUDED.expires_at
  RETURNING lookup_id INTO b;
  ASSERT a = b, 'the refresh made a second cache row';
  ASSERT (SELECT result = '{"found": true}' FROM lookups_cache WHERE lookup_id = a),
    'the refresh didn''t overwrite the result';
END $t$;
SQL
err "cache: a row without an expiry is refused" '23502' <<'SQL'
INSERT INTO lookups_cache (provider, query, result) VALUES ('test', '{"q": 1}', '{}');
SQL
ok "cache: an expired row is hidden from lookups_cache_current" postgres <<'SQL'
DO $t$
DECLARE a bigint;
BEGIN
  INSERT INTO lookups_cache (provider, query, result, fetched_at, expires_at)
  VALUES ('test', '{"q": "expired"}', '{}', now() - interval '2 days', now() - interval '1 day')
  RETURNING lookup_id INTO a;
  ASSERT NOT EXISTS (SELECT 1 FROM lookups_cache_current WHERE lookup_id = a), 'an expired row is still visible';
END $t$;
SQL
ok "error log: a row can be added" <<'SQL'
INSERT INTO error_log (workflow_name, node_name, execution_id, message)
VALUES ('test', 'test node', '0', 'made-up failure for the test');
SQL
ok "do-not-contact: one entry of each kind; adding one twice changes nothing" <<'SQL'
DO $t$ BEGIN
  INSERT INTO do_not_contact (email, added_by) VALUES ('optout@dnc-test.example', 'test');
  INSERT INTO do_not_contact (phone, added_by) VALUES ('+14165550101', 'test');
  INSERT INTO do_not_contact (phone, phone_ext, added_by) VALUES ('+14165550102', '12', 'test');
  INSERT INTO do_not_contact (domain, added_by) VALUES ('dnc-test.example', 'test');
  INSERT INTO do_not_contact (person_name, company_name, added_by) VALUES ('Robin Optout', 'DNC Test Ltd', 'test');
  INSERT INTO do_not_contact (email, added_by) VALUES ('optout@dnc-test.example', 'test') ON CONFLICT DO NOTHING;
  ASSERT (SELECT count(*) FROM do_not_contact WHERE added_by = 'test') = 5,
    'adding an entry twice made a second row';
END $t$;
SQL
err "do-not-contact: two keys in one entry are refused" '23514' <<'SQL'
INSERT INTO do_not_contact (email, phone, added_by) VALUES ('two-keys@dnc-test.example', '+14165550103', 'test');
SQL


echo "Formats:"

for bad in 'https://acme.example' 'www.acme.example'; do
  run_case "domain '$bad' refused" '23514' leadgen_app leadgen \
    "INSERT INTO companies (name, domain) VALUES ('Format Test Ltd', '$bad');"
done
run_case "email with capitals refused" '23514' leadgen_app leadgen \
  "INSERT INTO do_not_contact (email, added_by) VALUES ('Pat@format-test.example', 'test');"
run_case "phone '416-555-0100' refused" '23514' leadgen_app leadgen \
  "INSERT INTO do_not_contact (phone, added_by) VALUES ('416-555-0100', 'test');"
run_case "postal code 'M5V3L9' refused" '23514' leadgen_app leadgen \
  "INSERT INTO companies (name, country, postal_code) VALUES ('Format Test Ltd', 'CA', 'M5V3L9');"
ok "standard formats are accepted" <<'SQL'
INSERT INTO companies (name, domain, main_phone, country, province, postal_code)
VALUES ('Format Test Ltd', 'format-test.example', '+14165550105', 'CA', 'ON', 'M5V 3L9');
INSERT INTO do_not_contact (phone, phone_ext, added_by) VALUES ('+14165550106', '204', 'test');
SQL
err "settings: a negative limit is refused" '23514' postgres <<'SQL'
UPDATE settings SET dry_run_cap_usd = -1;
SQL
err "settings: a dry-run cap above the per-search limit is refused" '23514' postgres <<'SQL'
UPDATE settings SET dry_run_cap_usd = max_spend_per_search_usd + 0.01;
SQL


echo "Money:"

ok "no float columns; limits numeric(10,2), costs numeric(12,6), the request's cap as sent" postgres <<'SQL'
DO $t$ BEGIN
  ASSERT NOT EXISTS (SELECT 1 FROM information_schema.columns
                      WHERE table_schema = 'public' AND data_type IN ('real', 'double precision')),
    'a float column exists';
  ASSERT (SELECT count(*) FROM information_schema.columns
           WHERE table_schema = 'public' AND data_type = 'numeric'
             AND numeric_precision = 10 AND numeric_scale = 2
             AND (table_name::text, column_name::text) IN
                 (('settings', 'max_spend_per_search_usd'), ('settings', 'dry_run_cap_usd'))) = 2,
    'a spend limit isn''t numeric(10,2)';
  ASSERT (SELECT count(*) FROM information_schema.columns
           WHERE table_schema = 'public' AND data_type = 'numeric'
             AND numeric_precision = 12 AND numeric_scale = 6
             AND (table_name::text, column_name::text) IN
                 (('spend', 'hold_usd'), ('spend_actual', 'cost_usd'))) = 2,
    'a cost column isn''t numeric(12,6)';
  ASSERT (SELECT data_type = 'numeric' AND numeric_precision IS NULL FROM information_schema.columns
           WHERE table_schema = 'public' AND table_name = 'searches' AND column_name = 'spend_cap_usd'),
    'the request''s cap isn''t stored exactly as sent';
END $t$;
SQL


echo "Contacts (match rule, save_contact):"

okf "added; the same name in other spacing and capitals updates the same contact" <<'SQL'
DO $t$
DECLARE c bigint := current_setting('test.company_id')::bigint; r record; first_id bigint;
BEGIN
  SELECT * INTO r FROM save_contact(c, 'test', p_full_name => 'John Smith', p_title => 'Lab Manager',
                                    p_title_group => 'technical');
  ASSERT r.outcome = 'added', format('expected added, got %s', r.outcome);
  first_id := r.contact_id;
  SELECT * INTO r FROM save_contact(c, 'test', p_full_name => '  JOHN   smith ', p_title => 'Lab Director');
  ASSERT r.outcome = 'updated' AND r.contact_id = first_id,
    format('expected updated %s, got %s %s', first_id, r.outcome, r.contact_id);
  ASSERT (SELECT title FROM contacts WHERE contact_id = first_id) = 'Lab Director', 'the title wasn''t updated';
  ASSERT (SELECT count(*) FROM contacts WHERE company_id = c AND name_key = 'john smith') = 1,
    'a second row was made';
END $t$;
SQL
ok "the database computes the name key" <<'SQL'
DO $t$ BEGIN
  ASSERT normalise_name('  Dr. JOHN  o''Brien-Smith ') = 'dr john o brien smith', 'normalise_name gave something else';
END $t$;
SQL
okf "an email fills in a name-only contact" <<'SQL'
DO $t$
DECLARE c bigint := current_setting('test.company_id')::bigint; k bigint := current_setting('test.contact_id')::bigint; r record;
BEGIN
  SELECT * INTO r FROM save_contact(c, 'test', p_full_name => 'Pat Fixture', p_email => 'pat@fixture-coatings.example',
                                    p_email_status => 'unverified', p_casl_basis => 'published');
  ASSERT r.outcome = 'updated' AND r.contact_id = k, format('expected updated %s, got %s %s', k, r.outcome, r.contact_id);
  ASSERT (SELECT email FROM contacts WHERE contact_id = k) = 'pat@fixture-coatings.example', 'the email wasn''t filled in';
END $t$;
SQL
okf "same email, different name: updates the contact and keeps the stored name" <<'SQL'
DO $t$
DECLARE c bigint := current_setting('test.company_id')::bigint; r record; a bigint;
BEGIN
  SELECT contact_id INTO a FROM save_contact(c, 'test', p_full_name => 'Jonathan Lee',
    p_email => 'jlee@fixture-coatings.example', p_email_status => 'verified', p_casl_basis => 'published');
  SELECT * INTO r FROM save_contact(c, 'test', p_full_name => 'Jon Lee',
    p_email => 'jlee@fixture-coatings.example', p_email_status => 'verified');
  ASSERT r.outcome = 'updated' AND r.contact_id = a AND r.reason LIKE '%stored name kept%',
    format('got %s %s %s', r.outcome, r.contact_id, r.reason);
  ASSERT (SELECT full_name FROM contacts WHERE contact_id = a) = 'Jonathan Lee', 'the stored name changed';
END $t$;
SQL
okf "email matches one contact, name another: set aside, nothing written" <<'SQL'
DO $t$
DECLARE c bigint := current_setting('test.company_id')::bigint; r record; before bigint;
BEGIN
  PERFORM save_contact(c, 'test', p_full_name => 'Alex Moss', p_email => 'amoss@fixture-coatings.example',
                       p_email_status => 'unverified', p_casl_basis => 'published');
  PERFORM save_contact(c, 'test', p_full_name => 'Sam Reed');
  SELECT count(*) INTO before FROM contacts WHERE company_id = c;
  SELECT * INTO r FROM save_contact(c, 'test', p_full_name => 'Sam Reed', p_email => 'amoss@fixture-coatings.example',
                                    p_email_status => 'unverified', p_casl_basis => 'published');
  ASSERT r.outcome = 'set_aside' AND r.reason LIKE 'email matches contact %, name matches contact %',
    format('got %s %s', r.outcome, r.reason);
  ASSERT (SELECT count(*) FROM contacts WHERE company_id = c) = before, 'a row was written';
  ASSERT (SELECT email IS NULL FROM contacts WHERE company_id = c AND name_key = 'sam reed'), 'Sam Reed was changed';
END $t$;
SQL
okf "same name, different email: set aside, nothing written" <<'SQL'
DO $t$
DECLARE c bigint := current_setting('test.company_id')::bigint; r record;
BEGIN
  PERFORM save_contact(c, 'test', p_full_name => 'Kim Park', p_email => 'kpark@fixture-coatings.example',
                       p_email_status => 'verified', p_casl_basis => 'published');
  SELECT * INTO r FROM save_contact(c, 'test', p_full_name => 'Kim Park', p_email => 'kim.park@fixture-coatings.example',
                                    p_email_status => 'unverified', p_casl_basis => 'vendor');
  ASSERT r.outcome = 'set_aside' AND r.reason LIKE '%has this name and a different email%',
    format('got %s %s', r.outcome, r.reason);
  ASSERT NOT EXISTS (SELECT 1 FROM contacts WHERE email = 'kim.park@fixture-coatings.example'),
    'the second email was written';
END $t$;
SQL
okf "an email with no status: a new contact saves as 'unverified'" <<'SQL'
DO $t$
DECLARE c bigint := current_setting('test.company_id')::bigint; r record;
BEGIN
  SELECT * INTO r FROM save_contact(c, 'test', p_full_name => 'Nell Status',
                                    p_email => 'nell@fixture-coatings.example', p_casl_basis => 'published');
  ASSERT r.outcome = 'added', format('got %s %s', r.outcome, r.reason);
  ASSERT (SELECT email_status FROM contacts WHERE contact_id = r.contact_id) = 'unverified',
    'the status isn''t unverified';
END $t$;
SQL
okf "an email with no status: filling it on an existing contact saves as 'unverified'" <<'SQL'
DO $t$
DECLARE c bigint := current_setting('test.company_id')::bigint; k bigint := current_setting('test.contact_id')::bigint; r record;
BEGIN
  SELECT * INTO r FROM save_contact(c, 'test', p_full_name => 'Pat Fixture',
                                    p_email => 'pat.f@fixture-coatings.example', p_casl_basis => 'published');
  ASSERT r.outcome = 'updated' AND r.contact_id = k, format('got %s %s %s', r.outcome, r.contact_id, r.reason);
  ASSERT (SELECT email = 'pat.f@fixture-coatings.example' AND email_status = 'unverified'
            FROM contacts WHERE contact_id = k),
    'the email wasn''t filled in as unverified';
END $t$;
SQL
okf "a bad value (missing CASL basis) is set aside, nothing written" <<'SQL'
DO $t$
DECLARE c bigint := current_setting('test.company_id')::bigint; r record; before bigint;
BEGIN
  SELECT count(*) INTO before FROM contacts;
  SELECT * INTO r FROM save_contact(c, 'test', p_full_name => 'No Basis',
                                    p_email => 'nobasis@fixture-coatings.example');
  ASSERT r.outcome = 'set_aside' AND r.reason LIKE 'bad value:%', format('got %s %s', r.outcome, r.reason);
  ASSERT (SELECT count(*) FROM contacts) = before, 'a contact row was written';
END $t$;
SQL
errf "the unique rule stops a duplicate that skips save_contact" '23505' <<'SQL'
INSERT INTO contacts (company_id, full_name, source)
VALUES (current_setting('test.company_id')::bigint, 'PAT  fixture', 'test');
SQL


echo "Companies (save_company):"

ok "the same source record twice gives the same company" <<'SQL'
DO $t$
DECLARE a record; b record;
BEGIN
  SELECT * INTO a FROM save_company('test', 'rec-100', 'NO WEBSITE COATINGS INC',
                                    p_city => 'Hamilton', p_province => 'ON', p_country => 'CA');
  SELECT * INTO b FROM save_company('test', 'rec-100', 'NO WEBSITE COATINGS INC',
                                    p_city => 'Hamilton', p_province => 'ON', p_country => 'CA');
  ASSERT a.outcome = 'added' AND b.outcome = 'updated' AND a.company_id = b.company_id,
    format('got %s %s, then %s %s', a.outcome, a.company_id, b.outcome, b.company_id);
  ASSERT (SELECT count(*) FROM companies WHERE name_key = 'no website coatings inc') = 1,
    'a second company was made';
END $t$;
SQL
ok "a new source record with a known domain joins that company" <<'SQL'
DO $t$
DECLARE a record; b record;
BEGIN
  SELECT * INTO a FROM save_company('test', 'rec-200', 'Known Domain Inks',
                                    p_domain => 'known-domain.example', p_country => 'CA');
  SELECT * INTO b FROM save_company('test-other', 'x-9', 'KNOWN DOMAIN INKS LTD',
                                    p_domain => 'known-domain.example', p_country => 'CA');
  ASSERT b.outcome = 'updated' AND b.company_id = a.company_id, format('got %s %s', b.outcome, b.company_id);
  ASSERT (SELECT count(*) FROM company_sources WHERE company_id = a.company_id) = 2,
    'the second source wasn''t attached';
END $t$;
SQL
ok "merge rule (P12): a record whose company has another company's website is merged into it" <<'SQL'
DO $t$
DECLARE a record; b record; r record; companies_before bigint;
BEGIN
  SELECT * INTO a FROM save_company('test', 'rec-300', 'First Coatings',
                                    p_domain => 'first-coatings.example', p_country => 'CA');
  SELECT * INTO b FROM save_company('test', 'rec-301', 'Second Coatings', p_country => 'CA',
                                    p_employees => 30);
  SELECT count(*) INTO companies_before FROM companies;
  SELECT * INTO r FROM save_company('test', 'rec-301', 'Second Coatings',
                                    p_domain => 'first-coatings.example', p_country => 'CA');
  ASSERT r.outcome = 'updated' AND r.company_id = a.company_id
     AND r.reason = format('company %s merged into company %s: source record test rec-301 has the website first-coatings.example',
                           b.company_id, a.company_id),
    format('got %s %s %s', r.outcome, r.company_id, r.reason);
  ASSERT (SELECT merged_into = a.company_id AND merged_at IS NOT NULL FROM companies WHERE company_id = b.company_id),
    'the duplicate isn''t marked as merged';
  ASSERT (SELECT count(*) FROM companies) = companies_before, 'a company was added or deleted';
  ASSERT (SELECT employees FROM companies WHERE company_id = a.company_id) = 30,
    'the survivor didn''t fill its blank from the duplicate';
  SELECT * INTO r FROM save_company('test', 'rec-301', 'Second Coatings', p_country => 'CA');
  ASSERT r.company_id = a.company_id, format('a later save of the record went to %s, not the survivor', r.company_id);
END $t$;
SQL
ok "merge rule: two different websites are never merged (set aside, nothing written)" <<'SQL'
DO $t$
DECLARE a record; b record; r record;
BEGIN
  SELECT * INTO a FROM save_company('test', 'rec-310', 'Third Coatings',
                                    p_domain => 'third-coatings.example', p_country => 'CA');
  SELECT * INTO b FROM save_company('test', 'rec-311', 'Fourth Coatings',
                                    p_domain => 'fourth-coatings.example', p_country => 'CA');
  SELECT * INTO r FROM save_company('test', 'rec-311', 'Fourth Coatings',
                                    p_domain => 'third-coatings.example', p_country => 'CA');
  ASSERT r.outcome = 'set_aside' AND r.reason LIKE '%have different websites%', format('got %s %s', r.outcome, r.reason);
  ASSERT NOT EXISTS (SELECT 1 FROM companies WHERE company_id IN (a.company_id, b.company_id) AND merged_into IS NOT NULL),
    'one was merged';
END $t$;
SQL
ok "merge rule: with no website, the same name at the same postal code is the same company" <<'SQL'
DO $t$
DECLARE a record; b record; c record;
BEGIN
  SELECT * INTO a FROM save_company('test', 'rec-320', 'Maple Inks Ltd', p_city => 'Vaughan', p_province => 'ON',
                                    p_postal_code => 'L4K 1A1', p_country => 'CA');
  SELECT * INTO b FROM save_company('test-other', 'x-320', 'MAPLE INKS LTD.', p_city => 'Vaughan', p_province => 'ON',
                                    p_postal_code => 'L4K 1A1', p_country => 'CA');
  ASSERT b.outcome = 'updated' AND b.company_id = a.company_id, format('got %s %s', b.outcome, b.company_id);
  SELECT * INTO c FROM save_company('test-other', 'x-321', 'Maple Inks Ltd', p_city => 'Vaughan', p_province => 'ON',
                                    p_postal_code => 'L4K 2B2', p_country => 'CA');
  ASSERT c.outcome = 'added' AND c.company_id <> a.company_id,
    format('another postal code joined the company: %s %s', c.outcome, c.company_id);
END $t$;
SQL
err "merge rule: a merge is final (merged_into can't be cleared)" "merged_into is already set" <<'SQL'
DO $t$
DECLARE a record; b record; r record;
BEGIN
  SELECT * INTO a FROM save_company('test', 'rec-330', 'Keep Coatings', p_domain => 'keep-coatings.example');
  SELECT * INTO b FROM save_company('test', 'rec-331', 'Keep Coatings Duplicate');
  SELECT * INTO r FROM merge_company(b.company_id, a.company_id, 'test merge');
  ASSERT r.outcome = 'merged', format('got %s %s', r.outcome, r.reason);
  UPDATE companies SET merged_into = NULL, merge_reason = NULL WHERE company_id = b.company_id;
END $t$;
SQL
err "merge rule: nothing is merged into a company that is itself merged" "is itself merged" <<'SQL'
DO $t$
DECLARE a record; b record; c record;
BEGIN
  SELECT * INTO a FROM save_company('test', 'rec-340', 'Root Coatings', p_domain => 'root-coatings.example');
  SELECT * INTO b FROM save_company('test', 'rec-341', 'Merged Coatings');
  SELECT * INTO c FROM save_company('test', 'rec-342', 'Third Name Coatings');
  PERFORM merge_company(b.company_id, a.company_id, 'test merge');
  UPDATE companies SET merged_into = b.company_id, merge_reason = 'into a duplicate' WHERE company_id = c.company_id;
END $t$;
SQL
ok "a website found later fills in once, with a website_checks row" <<'SQL'
DO $t$
DECLARE a record; r record;
BEGIN
  SELECT * INTO a FROM save_company('test', 'rec-350', 'Found Later Coatings', p_country => 'CA');
  SELECT * INTO r FROM set_company_website(a.company_id, 'found-later.example', 'brave');
  ASSERT r.outcome = 'updated' AND r.company_id = a.company_id, format('got %s %s', r.outcome, r.reason);
  ASSERT (SELECT domain FROM companies WHERE company_id = a.company_id) = 'found-later.example', 'the website wasn''t set';
  ASSERT (SELECT count(*) FROM website_checks
           WHERE company_id = a.company_id AND outcome = 'found' AND how = 'brave' AND domain = 'found-later.example') = 1,
    'no website_checks row';
  SELECT * INTO r FROM set_company_website(a.company_id, 'another-site.example', 'brave');
  ASSERT r.outcome = 'set_aside', format('a second website replaced the first: %s', r.outcome);
END $t$;
SQL
ok "a website entered by hand that another company already has merges the two" <<'SQL'
DO $t$
DECLARE a record; b record; r record;
BEGIN
  SELECT * INTO a FROM save_company('test', 'rec-360', 'Owner Coatings', p_domain => 'owner-coatings.example');
  SELECT * INTO b FROM save_company('test', 'rec-361', 'Owner Coatings Plant 2');
  SELECT * INTO r FROM set_company_website(b.company_id, 'owner-coatings.example', 'hand');
  ASSERT r.outcome = 'merged' AND r.company_id = a.company_id, format('got %s %s %s', r.outcome, r.company_id, r.reason);
  ASSERT (SELECT merged_into FROM companies WHERE company_id = b.company_id) = a.company_id, 'not marked as merged';
END $t$;
SQL
ok "a website from Brave that another company already has isn't merged: set aside for a hand check, check recorded" <<'SQL'
DO $t$
DECLARE a record; b record; r record;
BEGIN
  SELECT * INTO a FROM save_company('test', 'rec-365', 'Group Coatings', p_domain => 'group-coatings.example');
  SELECT * INTO b FROM save_company('test', 'rec-366', 'Group Coatings Local Plant');
  SELECT * INTO r FROM set_company_website(b.company_id, 'group-coatings.example', 'brave');
  ASSERT r.outcome = 'set_aside' AND r.company_id = b.company_id
     AND r.reason = format('website already belongs to company %s: check by hand', a.company_id),
    format('got %s %s %s', r.outcome, r.company_id, r.reason);
  ASSERT (SELECT merged_into IS NULL AND domain IS NULL FROM companies WHERE company_id = b.company_id),
    'the company was merged or got the website';
  ASSERT (SELECT count(*) FROM website_checks
           WHERE company_id = b.company_id AND outcome = 'needs_review' AND how = 'brave'
             AND domain = 'group-coatings.example' AND note = r.reason) = 1,
    'the check wasn''t recorded as needs_review';
END $t$;
SQL
ok "a listed website is blocked: nothing written" <<'SQL'
DO $t$
DECLARE a record; r record;
BEGIN
  SELECT * INTO a FROM save_company('test', 'rec-370', 'Unlisted Yet Coatings');
  INSERT INTO do_not_contact (domain, added_by) VALUES ('opted-out-site.example', 'test');
  SELECT * INTO r FROM set_company_website(a.company_id, 'opted-out-site.example', 'brave');
  ASSERT r.outcome = 'blocked', format('got %s', r.outcome);
  ASSERT (SELECT domain IS NULL FROM companies WHERE company_id = a.company_id), 'the website was set';
  ASSERT NOT EXISTS (SELECT 1 FROM website_checks WHERE company_id = a.company_id), 'a check row was written';
END $t$;
SQL
ok "a source record keeps its map point and how exact it is; half a point is a bad value" <<'SQL'
DO $t$
DECLARE a record; r record;
BEGIN
  SELECT * INTO a FROM save_company('test', 'rec-380', 'Mapped Coatings', p_country => 'CA',
                                    p_latitude => 43.7, p_longitude => -79.4, p_location_quality => 'exact');
  ASSERT (SELECT latitude = 43.7 AND longitude = -79.4 AND location_quality = 'exact'
            FROM company_sources WHERE source = 'test' AND source_record_id = 'rec-380'),
    'the map point wasn''t saved';
  SELECT * INTO r FROM save_company('test', 'rec-381', 'Half Mapped Coatings', p_country => 'CA', p_latitude => 43.7);
  ASSERT r.outcome = 'set_aside' AND r.reason LIKE 'bad value:%', format('got %s %s', r.outcome, r.reason);
END $t$;
SQL
ok "a bad value (postal code without its space) is set aside, nothing written" <<'SQL'
DO $t$
DECLARE r record; companies_before bigint; sources_before bigint;
BEGIN
  SELECT count(*) INTO companies_before FROM companies;
  SELECT count(*) INTO sources_before FROM company_sources;
  SELECT * INTO r FROM save_company('test', 'rec-600', 'Bad Postal Ltd',
                                    p_city => 'Toronto', p_province => 'ON', p_postal_code => 'M5V3L9',
                                    p_country => 'CA');
  ASSERT r.outcome = 'set_aside' AND r.reason LIKE 'bad value:%', format('got %s %s', r.outcome, r.reason);
  ASSERT (SELECT count(*) FROM companies) = companies_before, 'a company row was written';
  ASSERT (SELECT count(*) FROM company_sources) = sources_before, 'a source row was written';
END $t$;
SQL


echo "Verdicts:"

okf "'other' is a verdict, and needs its quote and page like the rest" <<'SQL'
INSERT INTO classifications (company_id, profile, model, verdict, confidence, quote, page_url)
VALUES (current_setting('test.company_id')::bigint, 'sample', 'test-model', 'other', 0.95,
        'We make adhesives for flexible packaging', 'https://fixture-coatings.example/');
SQL
errf "'other' without a quote is refused" 'classifications_verdict_has_evidence' <<'SQL'
INSERT INTO classifications (company_id, profile, model, verdict, confidence)
VALUES (current_setting('test.company_id')::bigint, 'sample', 'test-model', 'other', 0.95);
SQL
okf "Daniel's verdict ranks above the model's; the model's quote stays as evidence (P14)" <<'SQL'
DO $t$
DECLARE c bigint := current_setting('test.company_id')::bigint; v record;
BEGIN
  INSERT INTO classifications (company_id, profile, model, verdict, segment, confidence, quote, page_url)
  VALUES (c, 'sample', 'test-model', 'formulator', 'printing_inks', 0.97,
          'We manufacture water-based flexo inks', 'https://fixture-coatings.example/');
  SELECT * INTO v FROM current_verdicts WHERE company_id = c AND profile = 'sample';
  ASSERT v.decided_how = 'model' AND v.verdict = 'formulator', format('before: got %s %s', v.decided_how, v.verdict);
  INSERT INTO human_verdicts (company_id, profile, verdict, note, decided_by)
  VALUES (c, 'sample', 'distributor', 'They resell the inks; checked by phone', 'daniel');
  SELECT * INTO v FROM current_verdicts WHERE company_id = c AND profile = 'sample';
  ASSERT v.decided_how = 'human' AND v.verdict = 'distributor' AND v.model_verdict = 'formulator'
     AND v.quote = 'We manufacture water-based flexo inks',
    format('after: got %s %s %s %s', v.decided_how, v.verdict, v.model_verdict, v.quote);
END $t$;
SQL
ok "a merged company drops out of current_verdicts (its survivor speaks for it)" <<'SQL'
DO $t$
DECLARE a record; b record;
BEGIN
  SELECT * INTO a FROM save_company('test', 'rec-390', 'Survivor Inks', p_domain => 'survivor-inks.example');
  SELECT * INTO b FROM save_company('test', 'rec-391', 'Survivor Inks Plant');
  INSERT INTO classifications (company_id, profile, model, verdict, confidence)
  VALUES (b.company_id, 'sample', 'test-model', 'unclear', 0.4);
  ASSERT EXISTS (SELECT 1 FROM current_verdicts WHERE company_id = b.company_id), 'the verdict isn''t listed';
  PERFORM merge_company(b.company_id, a.company_id, 'test merge');
  ASSERT NOT EXISTS (SELECT 1 FROM current_verdicts WHERE company_id = b.company_id), 'a merged company is still listed';
END $t$;
SQL
ok "Daniel's verdict on a merged company counts for its survivor, above the survivor's model verdict" <<'SQL'
DO $t$
DECLARE a record; b record; v record;
BEGIN
  SELECT * INTO a FROM save_company('test', 'rec-395', 'Kept Inks', p_domain => 'kept-inks.example');
  SELECT * INTO b FROM save_company('test', 'rec-396', 'Kept Inks Old Name');
  INSERT INTO classifications (company_id, profile, model, verdict, segment, confidence, quote, page_url)
  VALUES (a.company_id, 'sample', 'test-model', 'formulator', 'printing_inks', 0.96,
          'We manufacture offset and flexo inks', 'https://kept-inks.example/');
  INSERT INTO human_verdicts (company_id, profile, verdict, note, decided_by)
  VALUES (b.company_id, 'sample', 'distributor', 'Called: they only resell inks', 'daniel');
  PERFORM merge_company(b.company_id, a.company_id, 'test merge');
  SELECT * INTO v FROM current_verdicts WHERE company_id = a.company_id AND profile = 'sample';
  ASSERT v.decided_how = 'human' AND v.verdict = 'distributor' AND v.model_verdict = 'formulator'
     AND v.quote = 'We manufacture offset and flexo inks',
    format('got %s %s %s %s', v.decided_how, v.verdict, v.model_verdict, v.quote);
  ASSERT (SELECT count(*) FROM current_verdicts WHERE company_id IN (a.company_id, b.company_id)) = 1,
    'the survivor isn''t listed exactly once';
END $t$;
SQL


echo "Do-not-contact at save (one entry of each key type):"

okf "a listed email is blocked and not saved" <<'SQL'
DO $t$
DECLARE c bigint := current_setting('test.company_id')::bigint; r record;
BEGIN
  INSERT INTO do_not_contact (email, added_by) VALUES ('optout@fixture-coatings.example', 'test');
  SELECT * INTO r FROM save_contact(c, 'test', p_full_name => 'Opt Out', p_email => 'optout@fixture-coatings.example',
                                    p_email_status => 'unverified', p_casl_basis => 'published');
  ASSERT r.outcome = 'blocked', format('got %s', r.outcome);
  ASSERT NOT EXISTS (SELECT 1 FROM contacts WHERE email = 'optout@fixture-coatings.example'), 'the contact was saved';
END $t$;
SQL
okf "a listed phone with no extension blocks every extension on it" <<'SQL'
DO $t$
DECLARE c bigint := current_setting('test.company_id')::bigint; r record;
BEGIN
  INSERT INTO do_not_contact (phone, added_by) VALUES ('+14165550110', 'test');
  SELECT * INTO r FROM save_contact(c, 'test', p_full_name => 'Dale Line',
                                    p_direct_phone => '+14165550110', p_direct_phone_ext => '45');
  ASSERT r.outcome = 'blocked', format('got %s', r.outcome);
  ASSERT NOT EXISTS (SELECT 1 FROM contacts WHERE name_key = 'dale line'), 'the contact was saved';
END $t$;
SQL
okf "a listed extension blocks only that extension" <<'SQL'
DO $t$
DECLARE c bigint := current_setting('test.company_id')::bigint; r record;
BEGIN
  INSERT INTO do_not_contact (phone, phone_ext, added_by) VALUES ('+14165550111', '12', 'test');
  SELECT * INTO r FROM save_contact(c, 'test', p_full_name => 'Ext Twelve',
                                    p_direct_phone => '+14165550111', p_direct_phone_ext => '12');
  ASSERT r.outcome = 'blocked', format('extension 12: got %s', r.outcome);
  SELECT * INTO r FROM save_contact(c, 'test', p_full_name => 'Ext Thirteen',
                                    p_direct_phone => '+14165550111', p_direct_phone_ext => '13');
  ASSERT r.outcome = 'added', format('extension 13: got %s', r.outcome);
END $t$;
SQL
okf "a listed person is blocked at their company" <<'SQL'
DO $t$
DECLARE c bigint := current_setting('test.company_id')::bigint; r record;
BEGIN
  INSERT INTO do_not_contact (person_name, company_name, added_by)
  VALUES ('Robin Optout', 'FIXTURE COATINGS LTD.', 'test');
  SELECT * INTO r FROM save_contact(c, 'test', p_full_name => 'robin  optout');
  ASSERT r.outcome = 'blocked', format('got %s', r.outcome);
  ASSERT NOT EXISTS (SELECT 1 FROM contacts WHERE name_key = 'robin optout'), 'the contact was saved';
END $t$;
SQL
ok "a listed domain blocks the company and its contacts" <<'SQL'
DO $t$
DECLARE a record; r record;
BEGIN
  SELECT * INTO a FROM save_company('test', 'rec-400', 'Listed Domain Ltd',
                                    p_domain => 'listed-domain.example', p_country => 'CA');
  INSERT INTO do_not_contact (domain, added_by) VALUES ('listed-domain.example', 'test');
  SELECT * INTO r FROM save_company('test', 'rec-400', 'Listed Domain Ltd',
                                    p_domain => 'listed-domain.example', p_country => 'CA');
  ASSERT r.outcome = 'blocked', format('company: got %s', r.outcome);
  SELECT * INTO r FROM save_contact(a.company_id, 'test', p_full_name => 'Casey Listed');
  ASSERT r.outcome = 'blocked', format('contact: got %s', r.outcome);
  INSERT INTO do_not_contact (domain, added_by) VALUES ('never-seen.example', 'test');
  SELECT * INTO r FROM save_company('test', 'rec-401', 'Never Seen Ltd',
                                    p_domain => 'never-seen.example', p_country => 'CA');
  ASSERT r.outcome = 'blocked' AND NOT EXISTS (SELECT 1 FROM companies WHERE domain = 'never-seen.example'),
    format('a listed company was saved: %s', r.outcome);
END $t$;
SQL
ok "a listed main phone blocks the company" <<'SQL'
DO $t$
DECLARE r record;
BEGIN
  INSERT INTO do_not_contact (phone, added_by) VALUES ('+14165550120', 'test');
  SELECT * INTO r FROM save_company('test', 'rec-500', 'Listed Phone Ltd',
                                    p_main_phone => '+14165550120', p_country => 'CA');
  ASSERT r.outcome = 'blocked' AND NOT EXISTS (SELECT 1 FROM companies WHERE main_phone = '+14165550120'),
    format('a listed company was saved: %s', r.outcome);
END $t$;
SQL


echo "Spend cap:"

okf "the limit: request cap, server limit and dry-run cap, read from settings" <<'SQL'
DO $t$
DECLARE cfg settings%ROWTYPE; s bigint;
BEGIN
  SELECT * INTO cfg FROM settings;
  ASSERT spend_limit_usd(current_setting('test.search_id')::bigint) = cfg.max_spend_per_search_usd,
    'a search asking for the server limit didn''t get it';
  INSERT INTO searches (request, profile, country, province, segments, spend_cap_usd,
                        max_contacts_per_company, dry_run, status)
  VALUES ('{}', 'sample', 'CA', 'ON', ARRAY['inks'], cfg.max_spend_per_search_usd + 100, 5, false, 'running')
  RETURNING search_id INTO s;
  ASSERT spend_limit_usd(s) = cfg.max_spend_per_search_usd, 'a request above the server limit wasn''t held to it';
  INSERT INTO searches (request, profile, country, province, segments, spend_cap_usd,
                        max_contacts_per_company, dry_run, status)
  VALUES ('{}', 'sample', 'CA', 'ON', ARRAY['inks'], cfg.max_spend_per_search_usd, 5, true, 'running')
  RETURNING search_id INTO s;
  ASSERT spend_limit_usd(s) = cfg.dry_run_cap_usd, 'a dry run wasn''t held to the dry-run cap';
  INSERT INTO searches (request, profile, country, province, segments, spend_cap_usd,
                        max_contacts_per_company, dry_run, status)
  VALUES ('{}', 'sample', 'CA', 'ON', ARRAY['inks'], 0.5, 5, false, 'running')
  RETURNING search_id INTO s;
  ASSERT spend_limit_usd(s) = least(0.5, cfg.max_spend_per_search_usd), 'a lower request cap wasn''t used';
END $t$;
SQL
okp "exactly the limit passes; one cent over is refused and writes nothing" <<'SQL'
DO $t$
DECLARE s bigint := current_setting('test.search_id')::bigint; lim numeric; r record;
BEGIN
  lim := spend_limit_usd(s);
  ASSERT lim > 0.01, 'this test needs a spend limit above US$0.01';
  SELECT * INTO r FROM reserve_spend(s, 'test', 'test', jsonb_build_object('requests', lim / 0.01));
  ASSERT r.allowed AND r.hold_usd = lim, format('a hold of exactly the limit was refused: %s %s', r.hold_usd, r.reason);
  SELECT * INTO r FROM reserve_spend(s, 'test', 'test', '{"requests": 1}');
  ASSERT NOT r.allowed AND r.reason LIKE 'Spend cap reached%', format('one cent over was allowed: %s', r.reason);
  ASSERT (SELECT count(*) FROM spend WHERE search_id = s) = 1, 'the refused hold wrote a row';
END $t$;
SQL
errp "a direct insert over the cap is refused too" 'LG001: Spend cap reached' <<'SQL'
INSERT INTO spend (search_id, service, operation, units)
VALUES (current_setting('test.search_id')::bigint, 'test', 'test',
        jsonb_build_object('requests', spend_limit_usd(current_setting('test.search_id')::bigint) / 0.01 + 1));
SQL
errf "n8n can't write its own hold (the database works it out)" '42501: permission denied for table spend' <<'SQL'
INSERT INTO spend (search_id, service, operation, units, hold_usd, hold_basis, free_tier)
VALUES (current_setting('test.search_id')::bigint, 'brave', 'test', '{"queries": 1}', 0, 'my own hold', true);
SQL
okp "the hold is units x price x tries, rounded up to a millionth of a dollar" <<'SQL'
DO $t$
DECLARE s bigint := current_setting('test.search_id')::bigint; r record;
BEGIN
  SELECT * INTO r FROM reserve_spend(s, 'test', 'test', '{"requests": 3}', p_tries => 2);
  ASSERT r.allowed AND r.hold_usd = 0.06 AND NOT r.free_tier, format('got %s %s', r.hold_usd, r.reason);
  ASSERT (SELECT hold_basis LIKE '%2 tries%' FROM spend WHERE spend_id = r.spend_id), 'the basis doesn''t say how';
  SELECT * INTO r FROM reserve_spend(s, 'test', 'test', '{"requests": 0.00001}');
  ASSERT r.hold_usd = 0.000001, format('a tiny hold wasn''t rounded up: %s', r.hold_usd);
END $t$;
SQL
okp "open holds count; a lower actual frees the difference; a higher actual counts in full" <<'SQL'
DO $t$
DECLARE s bigint := current_setting('test.search_id')::bigint; lim numeric; a record; b record; r record;
BEGIN
  lim := spend_limit_usd(s);
  SELECT * INTO a FROM reserve_spend(s, 'test', 'test', jsonb_build_object('requests', lim / 2 / 0.01));
  SELECT * INTO b FROM reserve_spend(s, 'test', 'test', jsonb_build_object('requests', lim / 2 / 0.01));
  ASSERT a.allowed AND b.allowed, 'two half-limit holds should fit';
  SELECT * INTO r FROM reserve_spend(s, 'test', 'test', '{"requests": 1}');
  ASSERT NOT r.allowed, 'open holds weren''t counted';
  INSERT INTO spend_actual (spend_id, cost_usd, units, unit, cost_basis)
  VALUES (a.spend_id, lim / 4, 1, 'requests', 'cost less than its hold');
  SELECT * INTO r FROM reserve_spend(s, 'test', 'test', jsonb_build_object('requests', lim / 4 / 0.01));
  ASSERT r.allowed, format('a lower actual didn''t free the difference: %s', r.reason);
  INSERT INTO spend_actual (spend_id, cost_usd, units, unit, cost_basis)
  VALUES (b.spend_id, lim, 1, 'requests', 'cost more than its hold');
  ASSERT (SELECT committed_usd FROM search_spend WHERE search_id = s) = lim / 4 + lim + lim / 4,
    'an actual above its hold wasn''t counted in full';
END $t$;
SQL
okp "within the monthly free allowance: free, allowed at the limit, still gets a row; past it: paid" <<'SQL'
DO $t$
DECLARE s bigint := current_setting('test.search_id')::bigint; r record;
BEGIN
  PERFORM reserve_spend(s, 'test', 'test', jsonb_build_object('requests', spend_limit_usd(s) / 0.01));
  SELECT * INTO r FROM reserve_spend(s, 'test-free', 'test', '{"credits": 1}');
  ASSERT r.allowed AND r.free_tier AND r.hold_usd = 0 AND r.spend_id IS NOT NULL,
    format('a free-tier call was refused: %s %s', r.free_tier, r.reason);
  INSERT INTO spend_actual (spend_id, cost_usd, units, unit, cost_basis)
  VALUES (r.spend_id, 0, 1, 'credits', 'free tier');
  SELECT * INTO r FROM reserve_spend(s, 'test-free', 'test', '{"credits": 50}');
  ASSERT NOT r.allowed AND r.reason LIKE 'Spend cap reached%',
    format('a call past the allowance counted as free: %s', r.reason);
END $t$;
SQL
errp "a paid call with no hold is refused" '23514' <<'SQL'
SELECT * FROM reserve_spend(current_setting('test.search_id')::bigint, 'test', 'test', '{"requests": 0}');
SQL
errp "a unit with no price for today stops loudly" 'LG003: No single price for test-old requests' <<'SQL'
SELECT * FROM reserve_spend(current_setting('test.search_id')::bigint, 'test-old', 'test', '{"requests": 1}');
SQL
errp "a unit with no price at all stops loudly" 'LG003: No single price for test pages' <<'SQL'
SELECT * FROM reserve_spend(current_setting('test.search_id')::bigint, 'test', 'test', '{"pages": 1}');
SQL
ok "Gemini's price doubles on 1 Jan 2027; Brave's is US$0.005 a query" <<'SQL'
DO $t$ BEGIN
  ASSERT price_usd('gemini-3-8-flash', '{"input_tokens": 1000000, "output_tokens": 1000000}', '2026-12-31') = 4.50,
    '2026 price is wrong';
  ASSERT price_usd('gemini-3-8-flash', '{"input_tokens": 1000000, "output_tokens": 1000000}', '2027-01-01') = 9.00,
    '2027 price is wrong';
  ASSERT price_usd('brave', '{"queries": 1000}') = 5, 'Brave''s price is wrong';
END $t$;
SQL
okp "a search that isn't running can't spend" <<'SQL'
DO $t$
DECLARE s bigint := current_setting('test.search_id')::bigint; r record;
BEGIN
  UPDATE searches SET status = 'completed', finished_at = now() WHERE search_id = s;
  SELECT * INTO r FROM reserve_spend(s, 'test', 'test', '{"requests": 1}');
  ASSERT NOT r.allowed AND r.reason LIKE '%can''t spend%', format('a completed search could spend: %s', r.reason);
END $t$;
SQL
errp "an actual cost can't be written twice" '23505' <<'SQL'
DO $t$
DECLARE r record;
BEGIN
  SELECT * INTO r FROM reserve_spend(current_setting('test.search_id')::bigint, 'test', 'test', '{"requests": 1}');
  INSERT INTO spend_actual (spend_id, cost_usd, units, unit, cost_basis) VALUES (r.spend_id, 0.01, 1, 'requests', 'test');
  INSERT INTO spend_actual (spend_id, cost_usd, units, unit, cost_basis) VALUES (r.spend_id, 0.01, 1, 'requests', 'again');
END $t$;
SQL
ok "the limit follows settings at the time of the call (settings changed as postgres)" postgres <<'SQL'
DO $t$
DECLARE s bigint;
BEGIN
  INSERT INTO searches (request, profile, country, province, segments, spend_cap_usd,
                        max_contacts_per_company, dry_run, status)
  VALUES ('{}', 'sample', 'CA', 'ON', ARRAY['inks'], 5, 5, false, 'running')
  RETURNING search_id INTO s;
  UPDATE settings SET dry_run_cap_usd = 0, max_spend_per_search_usd = 0.25;
  ASSERT spend_limit_usd(s) = 0.25, 'the limit didn''t follow the settings change';
END $t$;
SQL
echo "Source records in a batch (0004, Phase 2 step 6):"

# Two made-up rows the way n8n sends them (normalised): one with an exact
# headcount, one with a band and blank text fields.
IFS= read -r -d '' source_rows <<'SQL'
SELECT set_config('test.rows', $rows$[
  {"source": "test", "source_record_id": "batch-1", "name": "Batch Coatings Inc (made up)",
   "street": "1 Made Up Street", "city": "Toronto", "province": "ON", "postal_code": "M4H 1G7",
   "country": "CA", "latitude": "43.713100", "longitude": "-79.348300", "location_quality": "exact",
   "industry_code": "325510", "employees_low": "62", "employees_high": "62",
   "source_detail": "made-up test record"},
  {"source": "test", "source_record_id": "batch-2", "name": "Batch Inks Ltd (made up)",
   "street": "", "city": "Hamilton", "province": "ON", "postal_code": null,
   "country": "CA", "latitude": "43.250000", "longitude": "-79.870000", "location_quality": "city_centre",
   "industry_code": "325910", "employees_low": "20", "employees_high": "49",
   "source_detail": "made-up test record"}
]$rows$, true);
SQL

okf "source records: a batch saves each row, lists each company for the search, keeps its details" <<SQL
$source_rows
DO \$t\$
DECLARE s bigint := current_setting('test.search_id')::bigint; n integer;
BEGIN
  ASSERT (SELECT array_agg(outcome ORDER BY source_record_id)
            FROM save_source_records(s, current_setting('test.rows')::jsonb)) = ARRAY['added', 'added'],
    'both rows should be added';
  ASSERT (SELECT count(*) FROM stage_status st JOIN company_sources cs ON cs.company_id = st.company_id
           WHERE st.search_id = s AND st.stage = 'discover' AND st.state = 'done'
             AND cs.source_record_id IN ('batch-1', 'batch-2')) = 2, 'each company listed once for the search';
  ASSERT (SELECT row(industry_code, employees_low, employees_high, source_detail)::text
            FROM company_sources WHERE source = 'test' AND source_record_id = 'batch-2')
         = '(325910,20,49,"made-up test record")', 'details not kept';
  ASSERT (SELECT c.employees FROM companies c JOIN company_sources cs USING (company_id)
           WHERE cs.source_record_id = 'batch-1') = 62, 'an exact headcount fills the company''s';
  ASSERT (SELECT c.employees FROM companies c JOIN company_sources cs USING (company_id)
           WHERE cs.source_record_id = 'batch-2') IS NULL, 'a band must never fill the company''s headcount';
  ASSERT (SELECT street IS NULL FROM company_sources WHERE source_record_id = 'batch-2'),
    'blank text should be stored as missing';
END \$t\$;
SQL

okf "source records: the same batch again updates the same companies and lists each once" <<SQL
$source_rows
DO \$t\$
DECLARE s bigint := current_setting('test.search_id')::bigint;
BEGIN
  PERFORM * FROM save_source_records(s, current_setting('test.rows')::jsonb);
  ASSERT (SELECT array_agg(outcome ORDER BY source_record_id)
            FROM save_source_records(s, current_setting('test.rows')::jsonb)) = ARRAY['updated', 'updated'],
    'the second run should update';
  ASSERT (SELECT count(*) FROM companies WHERE name LIKE 'Batch % (made up)') = 2, 'a company was added twice';
  ASSERT (SELECT count(*) FROM stage_status WHERE search_id = s) = 2, 'a company was listed twice';
END \$t\$;
SQL

okf "source records: a row with a bad value is set aside and writes nothing; the others are saved" <<'SQL'
DO $t$
DECLARE s bigint := current_setting('test.search_id')::bigint; r record;
BEGIN
  FOR r IN SELECT * FROM save_source_records(s, '[
      {"source": "test", "source_record_id": "bad-1", "name": "Bad Point Paint (made up)", "country": "CA",
       "latitude": "north", "longitude": "-79.3", "location_quality": "exact"},
      {"source": "test", "source_record_id": "bad-2", "name": "Upside Down Band (made up)", "country": "CA",
       "employees_low": "50", "employees_high": "10"},
      {"source": "test", "source_record_id": "bad-3", "name": "Short Code (made up)", "country": "CA",
       "industry_code": "3255"},
      {"source": "test", "source_record_id": "good-1", "name": "Good Row Coatings (made up)", "country": "CA"}
    ]'::jsonb) LOOP
    IF r.source_record_id = 'good-1' THEN
      ASSERT r.outcome = 'added', format('the good row: %s %s', r.outcome, r.reason);
    ELSE
      ASSERT r.outcome = 'set_aside' AND r.reason LIKE 'bad value:%' AND r.company_id IS NULL,
        format('%s should be set aside as a bad value: %s %s', r.source_record_id, r.outcome, r.reason);
    END IF;
  END LOOP;
  ASSERT NOT EXISTS (SELECT 1 FROM company_sources WHERE source_record_id LIKE 'bad-%'), 'a bad row left a source record';
  ASSERT NOT EXISTS (SELECT 1 FROM companies WHERE name IN ('Bad Point Paint (made up)', 'Upside Down Band (made up)',
                                                         'Short Code (made up)')), 'a bad row left a company';
  ASSERT (SELECT count(*) FROM stage_status WHERE search_id = s) = 1, 'only the good row''s company is listed';
END $t$;
SQL

errf "source records: rows that aren't a list are refused" '23514: The rows must be a JSON list' <<'SQL'
SELECT * FROM save_source_records(current_setting('test.search_id')::bigint, '{"source": "test"}');
SQL

ok "distance: Toronto to Mississauga's centre is about 28.7 km (haversine)" <<'SQL'
DO $t$ BEGIN
  ASSERT round(distance_km(43.7417, -79.3733, 43.58566, -79.65711), 1) BETWEEN 28.5 AND 29.0,
    format('got %s km', distance_km(43.7417, -79.3733, 43.58566, -79.65711));
  ASSERT distance_km(43.7417, -79.3733, 43.7417, -79.3733) = 0, 'a point is 0 km from itself';
END $t$;
SQL

ok "functions run with the caller's rights, and only the data login can run them" postgres <<'SQL'
DO $t$ BEGIN
  ASSERT NOT EXISTS (SELECT 1 FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
                      WHERE n.nspname = 'public' AND p.prosecdef),
    'a function runs with elevated rights';
  ASSERT NOT EXISTS (SELECT 1 FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
                      WHERE n.nspname = 'public' AND has_function_privilege('public', p.oid, 'EXECUTE')),
    'PUBLIC can run a function';
END $t$;
SQL


echo "Second migration run:"

# snapshot <file>: the schema (minus the random \restrict lines newer pg_dump
# adds), the settings and centres rows, and the migrations record.
snapshot () {
  {
    docker compose exec -T postgres pg_dump -U postgres -d leadgen --schema-only 2>&1 \
      | grep -v -E '^\\(un)?restrict '
    printf '%s\n' 'COPY (SELECT * FROM settings) TO STDOUT;' \
                  'COPY (SELECT * FROM centres ORDER BY list_order) TO STDOUT;' \
                  'COPY (SELECT * FROM schema_migrations ORDER BY filename) TO STDOUT;' \
      | run_sql postgres leadgen
  } > "$1"
}

out="$(scripts/migrate.sh --check 2>&1)"; code=$?
if [ "$code" -ne 0 ]; then
  fail "migrate.sh --check: nothing pending, nothing edited" "$(printf '%s\n' "$out" | tail -n 3)"
  echo "      (second run skipped: apply the migrations first, so this test never applies one itself)"
else
  pass "migrate.sh --check: nothing pending, nothing edited"
  snapshot "$scratch/before"
  out="$(scripts/migrate.sh 2>&1)"; code=$?
  if [ "$code" -eq 0 ] && printf '%s' "$out" | grep -q 'Nothing to apply'; then
    pass "a second run applies nothing"
  else
    fail "a second run applies nothing" "$(printf '%s\n' "$out" | tail -n 3)"
  fi
  snapshot "$scratch/after"
  if cmp -s "$scratch/before" "$scratch/after"; then
    pass "schema, settings, centres and migrations record identical after the second run"
  else
    fail "schema, settings, centres and migrations record identical after the second run" \
         "$(diff "$scratch/before" "$scratch/after" | head -n 6)"
  fi
fi

echo "Database permission tests: $passed passed, $failed failed."
[ "$failed" -eq 0 ]
