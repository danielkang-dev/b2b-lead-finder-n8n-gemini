#!/usr/bin/env bash
# Database tests that have to commit, run in a throwaway database, leadgen_test
# (Gate S step 5; first run in step 7).
#
# Creates leadgen_test (dropping any copy a crashed run left behind), applies the
# migrations to it, runs the cases, and drops it at the end. It never touches
# the leadgen database: every command names leadgen_test, and migrate.sh itself
# refuses any database but leadgen and leadgen_test. Migration cases use temp
# copies of db/migrations; the real folder is never changed.
#
# Cases: a fresh apply and a second run; edited, missing, broken and
# self-committing migration files; a file with function bodies; any database
# but leadgen and leadgen_test refused. (Trimmed 14 Oct 2026: the two-at-once
# tests and the badly-named-file case were dropped; the locking code stays.)
# Added 20 Oct 2026 (open item 18): a file with a psql backslash command, and a
# file numbered below one already applied, are refused. Test files are numbered
# from 9001, above every real migration.
#
# Usage: tests/db_scratch.sh    Exit 0 = every case behaved as expected.

set -u

repo_root="$(cd "$(dirname "$0")/.." && pwd)"
cd "$repo_root" || exit 1

if ! docker compose ps --status running --services 2>/dev/null | grep -qx postgres; then
  echo "db_scratch: the postgres container isn't running (docker compose up -d)"
  exit 1
fi

tmp="$(mktemp -d "${TMPDIR:-/tmp}/leadgen-db-scratch.XXXXXX")" || exit 1

passed=0
failed=0
pass () { printf 'pass  %s\n' "$1"; passed=$((passed + 1)); }
fail () { printf 'FAIL  %s\n      %s\n' "$1" "$2"; failed=$((failed + 1)); }
last_lines () { printf '%s\n' "$1" | tail -n 4 | tr '\n' ' '; }

# psql inside the container, over its own socket. run_sql <login> <database>, SQL on stdin.
run_sql () {
  docker compose exec -T postgres psql -X -q -t -A -v ON_ERROR_STOP=1 -U "$1" -d "$2" 2>&1
}
# scratch_value <login> <sql>: one value from leadgen_test.
scratch_value () { printf '%s\n' "$2" | run_sql "$1" leadgen_test; }

drop_scratch () {
  printf '%s\n' 'DROP DATABASE IF EXISTS leadgen_test WITH (FORCE);' | run_sql postgres postgres >/dev/null
}
cleanup () {
  wait 2>/dev/null
  drop_scratch
  rm -rf "$tmp"
}
trap cleanup EXIT

# An empty leadgen_test, locked down the way db/init locks down leadgen.
new_scratch () {
  local out
  drop_scratch || return 1
  out="$(printf '%s\n' \
    "CREATE DATABASE leadgen_test TEMPLATE template0 ENCODING 'UTF8' LOCALE_PROVIDER builtin BUILTIN_LOCALE 'C.UTF-8';" \
    'REVOKE ALL ON DATABASE leadgen_test FROM PUBLIC;' \
    'GRANT CONNECT ON DATABASE leadgen_test TO leadgen_app;' | run_sql postgres postgres)" \
    || { echo "$out"; return 1; }
  out="$(printf '%s\n' \
    'REVOKE ALL ON SCHEMA public FROM PUBLIC;' \
    'GRANT USAGE ON SCHEMA public TO leadgen_app;' | run_sql postgres leadgen_test)" \
    || { echo "$out"; return 1; }
}

# migrate_scratch <folder> [--check]: migrate.sh against leadgen_test.
migrate_scratch () {
  MIGRATIONS_DIR="$1" LEADGEN_DB=leadgen_test scripts/migrate.sh ${2:+"$2"} 2>&1
}

# copy_migrations <name>: a temp copy of db/migrations; prints its path.
copy_migrations () {
  local dir="$tmp/$1"
  mkdir -p "$dir" && cp db/migrations/*.sql "$dir/" && printf '%s' "$dir"
}

# snapshot <file>: leadgen_test's schema and rows that must not change.
snapshot () {
  {
    docker compose exec -T postgres pg_dump -U postgres -d leadgen_test --schema-only 2>&1 \
      | grep -v -E '^\\(un)?restrict '
    printf '%s\n' 'COPY (SELECT * FROM settings) TO STDOUT;' \
                  'COPY (SELECT * FROM centres ORDER BY list_order) TO STDOUT;' \
                  'COPY (SELECT * FROM schema_migrations ORDER BY filename) TO STDOUT;' \
      | run_sql postgres leadgen_test
  } > "$1"
}

# expect_refused <label> <folder> <pattern>: migrate.sh must fail with a message
# matching <pattern> and leave leadgen_test exactly as it was.
expect_refused () {
  local out code
  snapshot "$tmp/before"
  out="$(migrate_scratch "$2")"; code=$?
  snapshot "$tmp/after"
  if [ "$code" -eq 0 ]; then
    fail "$1" "expected migrate.sh to refuse, but it ran: $(last_lines "$out")"
  elif ! printf '%s' "$out" | grep -qE -- "$3"; then
    fail "$1" "expected a message matching '$3', got: $(last_lines "$out")"
  elif ! cmp -s "$tmp/before" "$tmp/after"; then
    fail "$1" "it refused, but the database changed: $(diff "$tmp/before" "$tmp/after" | head -n 4 | tr '\n' ' ')"
  else
    pass "$1"
  fi
}


echo "Fresh database:"

new_scratch || { echo "db_scratch: couldn't create leadgen_test"; exit 1; }
out="$(migrate_scratch db/migrations)"; code=$?
pending="$(ls db/migrations/*.sql | wc -l | tr -d ' ')"
if [ "$code" -eq 0 ] && printf '%s' "$out" | grep -q '^Applied 0001_initial.sql' \
   && [ "$(printf '%s\n' "$out" | grep -c '^Applied ')" = "$pending" ]; then
  pass "all migrations apply to an empty database ($pending)"
else
  fail "all migrations apply to an empty database" "$(last_lines "$out")"
  echo "db_scratch: stopping, nothing else can run without the migrations."
  exit 1
fi
snapshot "$tmp/first-run"
out="$(migrate_scratch db/migrations)"; code=$?
snapshot "$tmp/second-run"
if [ "$code" -eq 0 ] && printf '%s' "$out" | grep -q 'Nothing to apply' \
   && cmp -s "$tmp/first-run" "$tmp/second-run"; then
  pass "a second run applies nothing and changes nothing"
else
  fail "a second run applies nothing and changes nothing" "$(last_lines "$out")"
fi
out="$(migrate_scratch db/migrations --check)"; code=$?
if [ "$code" -eq 0 ]; then
  pass "--check passes when everything is applied"
else
  fail "--check passes when everything is applied" "$(last_lines "$out")"
fi


echo "Migration guards:"

dir="$(copy_migrations edited)"
printf '\n-- an edit after it was applied\n' >> "$dir/0001_initial.sql"
expect_refused "an edited applied file is refused" "$dir" '0001_initial.sql \(edited since it was applied\)'

dir="$tmp/missing"; mkdir -p "$dir"
printf 'CREATE TABLE zz_missing_case (id int);\n' > "$dir/9001_zz_new.sql"
expect_refused "a missing applied file is refused (and nothing else applies)" "$dir" \
  '0001_initial.sql \(applied, now missing from the folder\)'

dir="$(copy_migrations broken)"
printf 'CREATE TABLE zz_broken (id int);\nSELECT 1/0;\n' > "$dir/9001_zz_broken.sql"
expect_refused "a broken new migration stops and leaves nothing behind" "$dir" 'division by zero'

dir="$(copy_migrations commit)"
printf 'CREATE TABLE zz_commit (id int);\nCOMMIT;\n' > "$dir/9001_zz_commit.sql"
expect_refused "a file with its own COMMIT is refused before it runs" "$dir" 'has its own transaction control \(COMMIT'

dir="$(copy_migrations backslash)"
printf 'CREATE TABLE zz_backslash (id int);\n\\connect postgres\nCREATE TABLE zz_elsewhere (id int);\n' \
  > "$dir/9001_zz_backslash.sql"
expect_refused "a file with a psql backslash command is refused before it runs" "$dir" \
  'has psql backslash commands \(\\connect'

out="$(LEADGEN_DB=n8n scripts/migrate.sh --check 2>&1)"; code=$?
if [ "$code" -ne 0 ] && printf '%s' "$out" | grep -q "database 'n8n' refused"; then
  pass "migrate.sh refuses any database but leadgen and leadgen_test"
else
  fail "migrate.sh refuses any database but leadgen and leadgen_test" "$(last_lines "$out")"
fi

dir="$(copy_migrations function)"
cat > "$dir/9001_zz_function.sql" <<'SQL'
-- Function bodies use BEGIN and END for their own blocks; that is not
-- transaction control, and must apply cleanly.
CREATE FUNCTION zz_function_case(p int) RETURNS int
  LANGUAGE plpgsql
AS $$
BEGIN
  IF p > 0 THEN
    RETURN p;
  END IF;
  RETURN 0;
END
$$;

DO $body$
BEGIN
  PERFORM zz_function_case(1);
END
$body$;

CREATE VIEW zz_case_view AS
SELECT CASE WHEN true THEN 1 ELSE 0
END AS x;
SQL
out="$(migrate_scratch "$dir")"; code=$?
recorded="$(scratch_value postgres "SELECT count(*) FROM schema_migrations WHERE filename = '9001_zz_function.sql';")"
if [ "$code" -eq 0 ] && printf '%s' "$out" | grep -q '^Applied 9001_zz_function.sql' && [ "$recorded" = 1 ]; then
  pass "a file with function bodies and CASE ... END applies cleanly"
else
  fail "a file with function bodies and CASE ... END applies cleanly" "$(last_lines "$out")"
fi

# 9001_zz_function.sql is applied now: a new file numbered below it must wait.
printf 'CREATE TABLE zz_late (id int);\n' > "$dir/5000_zz_late.sql"
expect_refused "a new file numbered below an applied one is refused (out of order)" "$dir" \
  '5000_zz_late.sql numbered below 9001_zz_function.sql, which is already applied'

echo "Scratch database tests: $passed passed, $failed failed."
[ "$failed" -eq 0 ]
