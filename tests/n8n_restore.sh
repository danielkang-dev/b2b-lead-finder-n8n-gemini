#!/usr/bin/env bash
# Restore test for the newest n8n dump in data/ (Phase 2 step 0, 20 Oct 2026).
#
# n8n's upgrade changes its own database one way, so the rollback is: re-pin
# the old image and restore this dump. This proves the dump restores before
# the upgrade relies on it. It restores into a throwaway database,
# n8n_restore_test, owned by the n8n login, never into n8n. Checks: it restores
# into an empty database; the three fixed-id workflows are there; the saved
# Postgres credential row is there (by name and type; its data isn't read); n8n's
# migration record matches the live database's. Drops the throwaway database
# at the end.
#
# Not in scripts/check.sh: dumps live in data/, which git ignores, so a fresh
# clone has none. Run it after taking a dump that a rollback would need.
#
# Usage:  tests/n8n_restore.sh        Exit 0 = the restore worked.

set -u

repo_root="$(cd "$(dirname "$0")/.." && pwd)"
cd "$repo_root" || exit 1

dump="$(ls -1 data/*-n8n.dump 2>/dev/null | sort | tail -n 1)"
[ -n "$dump" ] || { echo "n8n_restore: no n8n dump in data/ (scripts/db_dump.sh)"; exit 1; }
echo "Dump: $dump"

passed=0
failed=0
pass () { printf 'pass  %s\n' "$1"; passed=$((passed + 1)); }
fail () { printf 'FAIL  %s\n      %s\n' "$1" "$2"; failed=$((failed + 1)); }

run_sql () {  # run_sql <database>, SQL on stdin, as postgres
  docker compose exec -T postgres psql -X -q -t -A -v ON_ERROR_STOP=1 -U postgres -d "$1" 2>&1
}
drop_scratch () {
  printf '%s\n' 'DROP DATABASE IF EXISTS n8n_restore_test WITH (FORCE);' | run_sql postgres >/dev/null
}
trap drop_scratch EXIT

# An empty throwaway database, owned by the n8n login like the real one.
drop_scratch
out="$(printf '%s\n' \
  "CREATE DATABASE n8n_restore_test OWNER n8n TEMPLATE template0 ENCODING 'UTF8' LOCALE_PROVIDER builtin BUILTIN_LOCALE 'C.UTF-8';" \
  'REVOKE ALL ON DATABASE n8n_restore_test FROM PUBLIC;' | run_sql postgres)" \
  || { echo "n8n_restore: couldn't create n8n_restore_test: $out"; exit 1; }

if out="$(docker compose exec -T postgres pg_restore -U postgres -d n8n_restore_test --exit-on-error < "$dump" 2>&1)"; then
  pass "restores into an empty database"
else
  fail "restores into an empty database" "$(printf '%s' "$out" | tail -n 3 | tr '\n' ' ')"
fi

out="$(printf '%s\n' "SELECT string_agg(id, ',' ORDER BY id) FROM workflow_entity
                       WHERE id IN ('LgErrorWorkflow1', 'LgMainPipeline01', 'LgTestWebhook001');" | run_sql n8n_restore_test)"
if [ "$out" = "LgErrorWorkflow1,LgMainPipeline01,LgTestWebhook001" ]; then
  pass "the three fixed-id workflows are there"
else
  fail "the three fixed-id workflows are there" "found: $out"
fi

out="$(printf '%s\n' "SELECT count(*) FROM credentials_entity WHERE name = 'leadgen_app (leadgen)' AND type = 'postgres';" | run_sql n8n_restore_test)"
if [ "$out" = "1" ]; then
  pass "the saved Postgres credential row is there"
else
  fail "the saved Postgres credential row is there" "count: $out"
fi

migrations_sql="SELECT count(*) || ' ' || max(timestamp) FROM migrations;"
live="$(printf '%s\n' "$migrations_sql" | run_sql n8n)"
restored="$(printf '%s\n' "$migrations_sql" | run_sql n8n_restore_test)"
if [ -n "$live" ] && [ "$restored" = "$live" ]; then
  pass "n8n's migration record matches the live database ($restored)"
else
  fail "n8n's migration record matches the live database" "live: '$live'; restored: '$restored'"
fi

echo "n8n restore test: $passed passed, $failed failed."
[ "$failed" -eq 0 ]
