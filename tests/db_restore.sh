#!/usr/bin/env bash
# Restore test for the newest leadgen dump in data/ (Gate S step 10).
#
# Restores it twice into a throwaway database, leadgen_restore_test, never into
# leadgen: first into an empty database, then again over the top with
# --clean --if-exists --single-transaction, the way RUNBOOK.md restores leadgen.
# Checks: the first restore holds the migration record and the seeded centres;
# the second restore leaves the same row counts as the first; the data login
# can read the run log (rights came back with the dump). Drops the throwaway
# database at the end.
#
# Not in scripts/check.sh: dumps live in data/, which git ignores, so a fresh
# clone has none. Run it after taking a dump that matters.
#
# Usage:  tests/db_restore.sh        Exit 0 = both restores worked.

set -u

repo_root="$(cd "$(dirname "$0")/.." && pwd)"
cd "$repo_root" || exit 1

dump="$(ls -1 data/*-leadgen.dump 2>/dev/null | sort | tail -n 1)"
[ -n "$dump" ] || { echo "db_restore: no leadgen dump in data/ (scripts/db_dump.sh)"; exit 1; }
echo "Dump: $dump"

passed=0
failed=0
pass () { printf 'pass  %s\n' "$1"; passed=$((passed + 1)); }
fail () { printf 'FAIL  %s\n      %s\n' "$1" "$2"; failed=$((failed + 1)); }

run_sql () {  # run_sql <login> <database>, SQL on stdin
  docker compose exec -T postgres psql -X -q -t -A -v ON_ERROR_STOP=1 -U "$1" -d "$2" 2>&1
}
drop_scratch () {
  printf '%s\n' 'DROP DATABASE IF EXISTS leadgen_restore_test WITH (FORCE);' | run_sql postgres postgres >/dev/null
}
trap drop_scratch EXIT

counts () {  # the rows that must survive a restore, as one line
  printf '%s\n' "SELECT (SELECT string_agg(filename, ',') FROM schema_migrations) || ' searches=' ||
                        (SELECT count(*) FROM searches) || ' error_log=' || (SELECT count(*) FROM error_log) ||
                        ' centres=' || (SELECT count(*) FROM centres);" | run_sql postgres "$1"
}

# An empty throwaway database, locked down the way db/init locks down leadgen.
drop_scratch
out="$(printf '%s\n' \
  "CREATE DATABASE leadgen_restore_test TEMPLATE template0 ENCODING 'UTF8' LOCALE_PROVIDER builtin BUILTIN_LOCALE 'C.UTF-8';" \
  'REVOKE ALL ON DATABASE leadgen_restore_test FROM PUBLIC;' \
  'GRANT CONNECT ON DATABASE leadgen_restore_test TO leadgen_app;' | run_sql postgres postgres)" \
  || { echo "db_restore: couldn't create leadgen_restore_test: $out"; exit 1; }

if out="$(docker compose exec -T postgres pg_restore -U postgres -d leadgen_restore_test --exit-on-error < "$dump" 2>&1)"; then
  first="$(counts leadgen_restore_test)"
  case "$first" in
    0001_initial.sql*) pass "restores into an empty database ($first)" ;;
    *) fail "restores into an empty database" "unexpected contents: $first" ;;
  esac
else
  fail "restores into an empty database" "$(printf '%s' "$out" | tail -n 3 | tr '\n' ' ')"
  first=""
fi

if out="$(docker compose exec -T postgres pg_restore -U postgres -d leadgen_restore_test \
            --clean --if-exists --single-transaction --exit-on-error < "$dump" 2>&1)"; then
  second="$(counts leadgen_restore_test)"
  if [ -n "$first" ] && [ "$second" = "$first" ]; then
    pass "restores again over the top (--clean, one transaction), same contents"
  else
    fail "restores again over the top (--clean, one transaction), same contents" "first: '$first'; second: '$second'"
  fi
else
  fail "restores again over the top (--clean, one transaction), same contents" "$(printf '%s' "$out" | tail -n 3 | tr '\n' ' ')"
fi

out="$(printf '%s\n' 'SELECT count(*) FROM searches;' | run_sql leadgen_app leadgen_restore_test)"
if printf '%s' "$out" | grep -qE '^[0-9]+$'; then
  pass "the data login can read the restored run log (rights restored)"
else
  fail "the data login can read the restored run log (rights restored)" "$out"
fi

echo "Restore test: $passed passed, $failed failed."
[ "$failed" -eq 0 ]
