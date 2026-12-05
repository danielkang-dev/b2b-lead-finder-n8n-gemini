#!/usr/bin/env bash
# Import twice, nothing duplicates (Gate S step 9; review N13).
#
# Imports workflows/ into the local n8n again with scripts/n8n_import.sh, then
# checks: n8n still holds exactly the workflows in workflows/index.txt (no
# copies), all of them are published, and an export of what n8n now holds
# matches workflows/ exactly (so the import neither lost nor changed anything).
# The export goes to a temp folder; workflows/ is never touched. Restarts n8n
# (through the import script).
#
# Usage:  tests/n8n_reimport.sh        Exit 0 = every check passed.

set -u

repo_root="$(cd "$(dirname "$0")/.." && pwd)"
cd "$repo_root" || exit 1

listed () { grep -v -E '^[[:space:]]*(#|$)' workflows/index.txt; }
# Sorted as Postgres sorts the ids below (C collation: byte order).
expected_ids="$(listed | awk '{print $1}' | LC_ALL=C sort | tr '\n' ' ' | sed 's/ $//')"
expected_count="$(listed | wc -l | tr -d ' ')"
expected_files="$(listed | awk '{print $2}')"

passed=0
failed=0
pass () { printf 'pass  %s\n' "$1"; passed=$((passed + 1)); }
fail () { printf 'FAIL  %s\n      %s\n' "$1" "$2"; failed=$((failed + 1)); }

n8n_sql () {
  docker compose exec -T postgres psql -X -q -t -A -U postgres -d n8n -c "$1" 2>&1
}
workflow_ids () { n8n_sql "SELECT string_agg(id, ' ' ORDER BY id COLLATE \"C\") FROM workflow_entity"; }

tmp="$(mktemp -d "${TMPDIR:-/tmp}/leadgen-reimport.XXXXXX")" || exit 1
trap 'rm -rf "$tmp"' EXIT

before="$(workflow_ids)"
if out="$(scripts/n8n_import.sh 2>&1)"; then
  pass "the second import runs"
else
  fail "the second import runs" "$(printf '%s' "$out" | tail -n 4 | tr '\n' ' ')"
fi
after="$(workflow_ids)"

if [ "$before" = "$after" ] && [ "$after" = "$expected_ids" ]; then
  pass "n8n holds the same $expected_count workflows, no copies ($after)"
else
  fail "n8n holds the same $expected_count workflows, no copies" "before: '$before'; after: '$after'; expected: '$expected_ids'"
fi

published="$(n8n_sql "SELECT count(*) FROM workflow_entity WHERE active AND \"activeVersionId\" IS NOT NULL")"
if [ "$published" = "$expected_count" ]; then
  pass "all $expected_count are published after the import"
else
  fail "all $expected_count are published after the import" "$published published"
fi

# The listed workflow files only (workflows/ also holds .gitkeep and index.txt).
if out="$(scripts/n8n_export.sh "$tmp" 2>&1)"; then
  differs=""
  for f in $expected_files; do
    cmp -s "$tmp/$f" "workflows/$f" || differs="$differs $f"
  done
  if [ -z "$differs" ]; then
    pass "an export of what n8n holds matches the $expected_count files in workflows/ exactly"
  else
    fail "an export of what n8n holds matches the $expected_count files in workflows/ exactly" "differs:$differs"
  fi
else
  fail "an export of what n8n holds matches the $expected_count files in workflows/ exactly" "export failed: $(printf '%s' "$out" | tail -n 3 | tr '\n' ' ')"
fi

echo "Import twice: $passed passed, $failed failed."
[ "$failed" -eq 0 ]
