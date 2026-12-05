#!/usr/bin/env bash
# The read-only query script and its login (MVP session 1, 9 Nov 2026):
# scripts/db_read.sh and leadgen_read (0005_read_only_login.sql).
#
# Checks that a plain query works, and that each of the three locks holds on its
# own: the script refuses a second statement, a backslash or an empty query
# before psql runs; the read-only transaction refuses a write; and the login
# itself has SELECT only, starts read-only, and can't log in from outside the
# container or reach the n8n database. Writes nothing: every write it tries is refused, and the
# row count it checks is the same before and after.
#
# Usage: tests/db_read_cases.sh    Exit 0 = every case behaved as expected.

set -u

repo_root="$(cd "$(dirname "$0")/.." && pwd)"
cd "$repo_root" || exit 1

if ! docker compose ps --status running --services 2>/dev/null | grep -qx postgres; then
  echo "db_read_cases: the postgres container isn't running (docker compose up -d)"
  exit 1
fi

passed=0
failed=0
pass () { printf 'pass  %s\n' "$1"; passed=$((passed + 1)); }
fail () { printf 'FAIL  %s\n      %s\n' "$1" "$2"; failed=$((failed + 1)); }

# As postgres, over the socket: one value.
as_postgres () {
  docker compose exec -T postgres psql -X -q -t -A -v ON_ERROR_STOP=1 -U postgres -d leadgen -c "$1" 2>&1
}

# expect_read <label> <query> <pattern>: runs, exit 0, output matches.
expect_read () {
  local out code
  out="$(scripts/db_read.sh "$2" 2>&1)"; code=$?
  if [ "$code" -eq 0 ] && printf '%s' "$out" | grep -qE -- "$3"; then pass "$1"
  else fail "$1" "exit $code: $(printf '%s' "$out" | head -n 3)"; fi
}

# expect_refused <label> <query> <exit code> <pattern>
expect_refused () {
  local out code
  out="$(scripts/db_read.sh "$2" 2>&1)"; code=$?
  if [ "$code" -eq "$3" ] && printf '%s' "$out" | grep -qE -- "$4"; then pass "$1"
  else fail "$1" "expected exit $3 and '$4', got exit $code: $(printf '%s' "$out" | head -n 3)"; fi
}

rows_before="$(as_postgres 'SELECT count(*) FROM do_not_contact')"

echo "The script:"
expect_read    "a plain SELECT runs and prints its rows" \
               "SELECT 'db-read-ok' AS marker" 'db-read-ok'
expect_read    "one ';' at the end is fine" \
               "SELECT 'db-read-ok' AS marker ;  " 'db-read-ok'
expect_read    "it runs as leadgen_read, inside a read-only transaction" \
               "SELECT current_user || ' ' || current_setting('transaction_read_only') AS who" 'leadgen_read on'
expect_refused "a second statement is refused before psql runs" \
               "SELECT 1; SELECT 2" 2 'one statement a call'
expect_refused "COMMIT then a write is refused before psql runs" \
               "SELECT 1; COMMIT; DELETE FROM do_not_contact" 2 'one statement a call'
expect_refused "a backslash (psql's \\! shell command) is refused" \
               '\! echo hello' 2 'no backslashes'
expect_refused "an empty query is refused" \
               '  ;  ' 2 'the query is empty'

echo "The read-only transaction:"
expect_refused "an INSERT is refused" \
               "INSERT INTO do_not_contact (domain, reason, added_by) VALUES ('db-read-test.example', 'test', 'test')" \
               1 'read-only transaction'
expect_refused "an UPDATE is refused" \
               "UPDATE searches SET status = status WHERE false" 1 'read-only transaction'
expect_refused "a write inside a function call is refused" \
               "SELECT * FROM reserve_spend(1, 'brave', 'find_website', '{\"queries\": 1}'::jsonb)" \
               1 'read-only transaction|permission denied'

echo "The login itself:"
attrs="$(as_postgres "SELECT a.rolcanlogin, a.rolsuper, a.rolcreatedb, a.rolcreaterole, a.rolreplication, a.rolbypassrls,
                             a.rolpassword IS NULL, 'default_transaction_read_only=on' = ANY (r.rolconfig)
                        FROM pg_authid a JOIN pg_roles r ON r.oid = a.oid WHERE a.rolname = 'leadgen_read'")"
if [ "$attrs" = 't|f|f|f|f|f|t|t' ]; then pass "leadgen_read: can log in, no special rights, no password, starts read-only"
else fail "leadgen_read: can log in, no special rights, no password, starts read-only" "got: $attrs"; fi

writable="$(as_postgres "SELECT string_agg(c.relname || ':' || p.priv, ', ')
                           FROM pg_class c
                           JOIN pg_namespace n ON n.oid = c.relnamespace AND n.nspname = 'public'
                           CROSS JOIN unnest(ARRAY['INSERT','UPDATE','DELETE','TRUNCATE']) AS p(priv)
                          WHERE c.relkind IN ('r', 'v', 'p')
                            AND has_table_privilege('leadgen_read', c.oid, p.priv)")"
if [ -z "$writable" ]; then pass "leadgen_read can't insert, update, delete or truncate any table"
else fail "leadgen_read can't insert, update, delete or truncate any table" "it can: $writable"; fi

unreadable="$(as_postgres "SELECT string_agg(c.relname, ', ')
                             FROM pg_class c
                             JOIN pg_namespace n ON n.oid = c.relnamespace AND n.nspname = 'public'
                            WHERE c.relkind IN ('r', 'v', 'p')
                              AND NOT has_table_privilege('leadgen_read', c.oid, 'SELECT')")"
if [ -z "$unreadable" ]; then pass "leadgen_read can read every table and view"
else fail "leadgen_read can read every table and view" "it can't read: $unreadable"; fi

# Postgres trusts the socket and the container's own loopback (127.0.0.1, ::1);
# every other address, including the Mac's port, needs a password, which
# leadgen_read doesn't have. The container's own network address stands in for
# a connection from outside it.
out="$(docker compose exec -T -e PGPASSWORD= postgres sh -c \
  'psql -X -w -h "$(hostname -i | cut -d" " -f1)" -U leadgen_read -d leadgen -c "SELECT 1"' 2>&1)"; code=$?
if [ "$code" -ne 0 ] && printf '%s' "$out" | grep -q 'no password supplied'; then
  pass "leadgen_read can't log in from outside the container (no password)"
else fail "leadgen_read can't log in from outside the container (no password)" "exit $code: $(printf '%s' "$out" | head -n 2)"; fi

out="$(docker compose exec -T postgres psql -X -U leadgen_read -d n8n -c 'SELECT 1' 2>&1)"; code=$?
if [ "$code" -ne 0 ] && printf '%s' "$out" | grep -q 'permission denied'; then pass "leadgen_read can't connect to the n8n database"
else fail "leadgen_read can't connect to the n8n database" "exit $code: $(printf '%s' "$out" | head -n 2)"; fi

rows_after="$(as_postgres 'SELECT count(*) FROM do_not_contact')"
if [ "$rows_before" = "$rows_after" ]; then pass "nothing was written (do_not_contact rows unchanged)"
else fail "nothing was written (do_not_contact rows unchanged)" "$rows_before before, $rows_after after"; fi

echo "Read-only query script: $passed passed, $failed failed."
[ "$failed" -eq 0 ]
