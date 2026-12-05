#!/usr/bin/env bash
# Fault tests for tests/check_fixtures.py (Gate S step 9).
#
# Each case copies the saved test files (and the sample profile, for the group
# maximums) into a throwaway temp folder, adds one fault, runs the check on the
# copies, and passes when the check fails with the expected message. The real
# files are checked once, unchanged, and must pass. Nothing in tests/ or
# profiles/ is modified. The temp folder is removed on exit.
#
# Usage:  tests/fixture_faults.sh        Exit 0 = every case behaved as expected.

set -u

repo_root="$(cd "$(dirname "$0")/.." && pwd)"
checker="$repo_root/tests/check_fixtures.py"
slots="$repo_root/tests/slots.json"
cases="$repo_root/tests/requests/input_check_cases.json"
sample="$repo_root/profiles/sample.json"

for tool in python3 jq; do
  command -v "$tool" >/dev/null 2>&1 || { echo "fixture_faults: $tool is not installed" >&2; exit 1; }
done

scratch="$(mktemp -d "${TMPDIR:-/tmp}/leadgen-fixture-faults.XXXXXX")" || exit 1
trap 'rm -rf "$scratch"' EXIT

passed=0
failed=0

# fault <label> <file: slots|cases|sample> <jq edit> <expected message part>
fault () {
  local label="$1" which="$2" edit="$3" expected="$4" dir="$scratch/$1" source out code
  case "$which" in
    slots)  source="$slots" ;;
    cases)  source="$cases" ;;
    sample) source="$sample" ;;
    *)      echo "fixture_faults: unknown file '$which'" >&2; exit 1 ;;
  esac
  mkdir -p "$dir"
  cp "$slots" "$dir/slots.json"
  cp "$cases" "$dir/cases.json"
  cp "$sample" "$dir/sample.json"
  jq "$edit" "$source" > "$dir/$which.json"
  out="$(python3 "$checker" --slots "$dir/slots.json" --cases "$dir/cases.json" --sample "$dir/sample.json" 2>&1)"; code=$?
  if [ "$code" -ne 0 ] && printf '%s' "$out" | grep -qF -- "$expected"; then
    printf 'pass  %-26s caught: %s\n' "$label" "$expected"
    passed=$((passed + 1))
  else
    printf 'FAIL  %-26s expected exit 1 with "%s", got exit %s\n' "$label" "$expected" "$code"
    failed=$((failed + 1))
  fi
}

echo "Real files (unchanged):"
if python3 "$checker" >/dev/null 2>&1; then
  echo "pass  the real saved test files pass the check"
  passed=$((passed + 1))
else
  echo "FAIL  the real saved test files fail the check (run tests/check_fixtures.py to see why)"
  failed=$((failed + 1))
fi

echo "Slot table faults:"
fault slot-cell-wrong     slots  '.cases[0].expected["5"].technical = 2'            "n = 5: technical saved 2 vs rule 3"
fault slot-row-missing    slots  'del(.cases[1].expected["3"])'                     "has no row for n = 3"
fault slot-owner-unknown  slots  '.cases[4].expected["1"].owner_size_unknown = false' "owner_size_unknown saved False vs rule True"
fault slot-known-group   slots  '.cases[5].known_group = false'                  "n = 1: owner saved 0 vs rule 1"
fault sample-max-changed  sample '(.contact_groups[] | select(.id == "technical") | .max) = 4' "group 'technical' max no longer matches"
fault sample-owner-limit  sample '(.contact_groups[] | select(.id == "owner") | .only_below_employees) = 100' "owner size limit no longer matches"

echo "Request case faults:"
fault duplicate-name      cases  '.cases[1].name = .cases[0].name'                   "duplicate case name"
fault limit-hard-coded    cases  '(.cases[] | select(.name == "bad-spend-cap-negative") | .expect.errors[0].message_contains) = "spend_cap_usd must be a number from 0 to 10."' "hard-codes the spend limit"
fault unknown-setting     cases  '(.cases[] | select(.name == "edge-spend-cap-exactly-the-limit") | .request.spend_cap_usd.from_setting) = "max_spend"' "names an unknown setting"
fault plus-not-a-number   cases  '(.cases[] | select(.name == "edge-spend-cap-exactly-the-limit") | .request.spend_cap_usd.plus) = "0"' "needs a number in plus"
fault bad-without-errors  cases  '(.cases[] | select(.name == "bad-radius-zero") | .expect.errors) = []' "is a bad case without status rejected and errors"
fault good-not-completed  cases  '(.cases[] | select(.name == "good-sample-toronto") | .expect.status) = "rejected"' "is a good case without status completed"
fault ok-missing          cases  'del(.cases[0].expect.ok)'                          "expect.ok must be true or false"

echo "Fixture fault tests: $passed passed, $failed failed."
[ "$failed" -eq 0 ]
