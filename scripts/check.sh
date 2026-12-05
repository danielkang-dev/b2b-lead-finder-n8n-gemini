#!/usr/bin/env bash
# One check script for the build (build standards, section 15).
# Run at every checkpoint and gate:  scripts/check.sh
# Runs every check even if an earlier one fails, then prints a summary.
# Exit 0 = all checks passed. A skipped check is not a pass: it exits 1 too.
#
# Checks:
#   1. Secret scan: all git history, plus uncommitted changes to tracked files,
#      staged and unstaged.
#      (New files are scanned by the pre-commit hook when they are committed.
#      The whole folder is not scanned on purpose: it would read .env.)
#   2. Profile shape and rules: scripts/check_profiles.py
#   3. Profile fault tests: tests/profile_faults.sh
#   4. Saved test files sound, slot table matches the rule: tests/check_fixtures.py
#   5. Fixture fault tests: tests/fixture_faults.sh
#   6. Export check (workflow files safe to commit, wired up): tests/export_check.py
#   7. Database logins, permissions, rules and the second migration run:
#      tests/db_permissions.sh (needs the database)
#   8. Migration guards, in a throwaway database:
#      tests/db_scratch.sh (needs the database)
#   9. Import twice, nothing duplicates: tests/n8n_reimport.sh (needs the stack;
#      restarts n8n)
#  10. Saved request cases against the test workflow, and the profiles mount:
#      tests/request_cases.py (needs the stack; leaves one run-log row per case)
#  11. Forced failure from outside the editor: tests/forced_failure.py (needs
#      the stack; leaves two error_log rows)
#  12. No temporary broken profile left in profiles/ (STATUS.md, 12 Oct 2026)
#  13. Phase 0 page picker and fetch helper, offline: tests/phase0_pages.py
#      (a throwaway local server on 127.0.0.1, no internet)
#  14. Phase 0 Gemini harness, offline: tests/phase0_gemini.py (network blocked
#      in the test, no spend, made-up keys only, never the real key file)
#  15. Saved unit cases against the n8n sub-workflows: tests/unit_cases.py
#      (needs the stack; units that make no outside call and spend nothing;
#      database writes only inside BEGIN ... ROLLBACK)
#  16. Source file builder, offline: tests/source_file.py (made-up rows in a
#      temp folder, every web call made to fail)
#  17. The n8n page reader against throwaway local sites: tests/read_site_cases.py
#      (needs the stack; small web servers on 127.0.0.1, no internet; about a
#      minute, for the 2 s between requests)
#  18. The website finder's site tries against throwaway local sites and made-up
#      Brave replies: tests/try_sites_cases.py (needs the stack; no Brave call)
#  19. The read-only query script and its login: tests/db_read_cases.sh (needs
#      the database; every write it tries is refused)
#  20. The classify stage, offline: tests/classify_cases.py (needs the stack;
#      the prompt pin, the bad-AI-reply failure test, the guards; saved replies
#      only, no Gemini call, database writes only inside BEGIN ... ROLLBACK)
#  21. Discovery rules in the database: tests/discover_db_cases.sh (needs the
#      database; made-up rows saved and the pipeline's own "Companies to look up"
#      query and the finder's "Save result" run on them, inside BEGIN ... ROLLBACK;
#      old NPRI-only facilities, call-list records, call-list website merges)
#  22. Call-list source builder, offline: tests/call_list_cases.py (a made-up
#      tracker copy in a temp folder, every web call made to fail; only company
#      columns reach the file, the tracker copy is unchanged)
#  23. Export and agreement check, offline: tests/export_cases.py (made-up rows and
#      the public sample profile; routing, fit score, ranking, do-not-contact
#      re-check, attribution, the Clay rule; the .xlsx written to a temp folder)
#  24. Title groups and the slot rule, offline: tests/title_cases.py (the approved title
#      variants on the sample profile; scripts/slots.py on every tests/slots.json case)
#  25. Do-not-contact by person and contacts on merged companies: tests/contact_db_cases.sh
#      (needs the database; made-up rows inside BEGIN ... ROLLBACK; open item 23, 0010)
#  26. The contact importer: tests/import_cases.py (made-up Clay and Apollo files; the
#      database part needs Postgres, inside BEGIN ... ROLLBACK; the re-run failure test)
#  27. The time limit: tests/timeout_case.py (needs the stack; a test-only probe with a
#      3-second limit ends failed, with its error_log row, waiting in a Wait node and inside a
#      Code node; the Code node's step runs on to its end and nothing after it runs; leaves two
#      test run-log rows; about 30 s; open item 9, code review 16 Nov 2026)
#  28. The MCP tool: tests/mcp_cases.py (needs the stack; talks MCP to the localhost endpoint;
#      test runs only, no spend; the same errors as the test workflow; search_status, and its
#      time-limit note on made-up rows inside BEGIN ... ROLLBACK; leaves a few test run-log rows;
#      open items 9 and 17)
#   Checks 7, 8, 19, 21 and 25 show as SKIP when the database isn't running; 9 to 11, 15,
#   17, 18, 20, 27 and 28 when the database or n8n isn't running; 13, 14, 16, 22 and 23 when the
#   project's Python (.venv, set up per scripts/requirements.txt) isn't there; 26 when either
#   the database or the project's Python isn't there.

set -u

repo_root="$(cd "$(dirname "$0")/.." && pwd)"
cd "$repo_root" || exit 1

results=()
failures=0
skipped=0

run_check () {  # run_check <name> <command...>
  local name="$1"; shift
  echo "=== $name"
  if "$@"; then
    results+=("pass  $name")
  else
    results+=("FAIL  $name")
    failures=$((failures + 1))
  fi
  echo
}

service_running () {  # service_running <service>
  docker compose ps --status running --services 2>/dev/null | grep -qx "$1"
}
db_running () { service_running postgres; }
stack_running () { service_running postgres && service_running n8n; }

skip_check () {  # skip_check <name> <why>
  echo "=== $1"
  echo "skipped: $2"
  echo
  results+=("SKIP  $1 ($2)")
  skipped=$((skipped + 1))
}

run_db_check () {  # run_db_check <name> <command...>: SKIP when the database isn't running
  local name="$1"; shift
  if db_running; then run_check "$name" "$@"; else skip_check "$name" "the database isn't running"; fi
}

run_stack_check () {  # run_stack_check <name> <command...>: SKIP when the database or n8n isn't running
  local name="$1"; shift
  if stack_running; then run_check "$name" "$@"; else skip_check "$name" "the database or n8n isn't running"; fi
}

run_venv_check () {  # run_venv_check <name> <script>: SKIP when .venv isn't set up
  local name="$1"; shift
  if [ -x .venv/bin/python ]; then run_check "$name" .venv/bin/python "$@"; else skip_check "$name" "no .venv: see scripts/requirements.txt"; fi
}

secret_scan () {  # history, then unstaged changes, then staged changes
  command -v gitleaks >/dev/null 2>&1 || { echo "gitleaks is not installed"; return 1; }
  gitleaks git --redact --no-banner --config .gitleaks.toml . || return 1
  gitleaks git --pre-commit --redact --no-banner --config .gitleaks.toml . || return 1
  gitleaks git --pre-commit --staged --redact --no-banner --config .gitleaks.toml . || return 1
}

no_broken_profile_left () {
  if [ -e profiles/zz_forced_failure.json ]; then
    echo "profiles/zz_forced_failure.json is still there: remove it (it breaks every run)"
    return 1
  fi
  echo "no temporary broken profile in profiles/"
}

run_check       "Secret scan (history and uncommitted changes)" secret_scan
run_check       "Profile shape and rules"                       python3 scripts/check_profiles.py
run_check       "Profile fault tests"                           tests/profile_faults.sh
run_check       "Saved test files and slot table"               python3 tests/check_fixtures.py
run_check       "Fixture fault tests"                           tests/fixture_faults.sh
run_check       "Export check"                                  python3 tests/export_check.py
run_db_check    "Database: logins, permissions, rules, second run" tests/db_permissions.sh
run_db_check    "Database: migration guards (scratch database)" tests/db_scratch.sh
run_stack_check "n8n: import twice, nothing duplicates"         tests/n8n_reimport.sh
run_stack_check "n8n: saved request cases and profiles mount"   python3 tests/request_cases.py
run_stack_check "n8n: forced failure logged in error_log"       python3 tests/forced_failure.py
run_check       "No temporary broken profile left"              no_broken_profile_left
run_venv_check  "Phase 0: page picker and fetch helper (offline)" tests/phase0_pages.py
run_venv_check  "Phase 0: Gemini harness (offline, no spend)"   tests/phase0_gemini.py
run_stack_check "n8n: unit cases (sub-workflows, saved inputs)" python3 tests/unit_cases.py
run_venv_check  "Source file builder (offline)"                 tests/source_file.py
run_stack_check "n8n: page reader on local sites (no internet)" python3 tests/read_site_cases.py
run_stack_check "n8n: website finder, try sites (local, no Brave)" python3 tests/try_sites_cases.py
run_db_check    "Database: read-only query script and login"    tests/db_read_cases.sh
run_stack_check "n8n: classify, offline (prompt pin, bad AI replies)" python3 tests/classify_cases.py
run_db_check    "Database: discovery rules (old NPRI, call list, pipeline query)" tests/discover_db_cases.sh
run_venv_check  "Call-list source builder (offline)"            tests/call_list_cases.py
run_venv_check  "Export and agreement check (offline)"          tests/export_cases.py
run_check       "Title groups and the slot rule (offline)"     python3 tests/title_cases.py
run_db_check    "Database: do-not-contact by person, merged companies" tests/contact_db_cases.sh
if db_running; then
  run_venv_check "Contact importer (made-up files; database rolled back)" tests/import_cases.py
else
  skip_check "Contact importer (made-up files; database rolled back)" "the database isn't running"
fi
run_stack_check "n8n: time limit (a run that hits it ends failed)" python3 tests/timeout_case.py
run_stack_check "n8n: MCP tool (test runs only, search_status)" python3 tests/mcp_cases.py

echo "=== Summary"
printf '%s\n' "${results[@]}"
if [ "$failures" -eq 0 ] && [ "$skipped" -eq 0 ]; then
  echo "All checks passed."
fi
if [ "$failures" -gt 0 ]; then
  echo "$failures check(s) failed."
fi
if [ "$skipped" -gt 0 ]; then
  echo "$skipped check(s) skipped: start the stack (docker compose up -d) and run again. A skipped check is not a pass."
fi
[ "$failures" -eq 0 ] && [ "$skipped" -eq 0 ]
