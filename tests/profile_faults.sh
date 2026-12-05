#!/usr/bin/env bash
# Fault tests for scripts/check_profiles.py.
#
# Each case copies ONLY the public sample profile into a throwaway temp folder,
# adds one fault, runs the check, and passes when the check fails with the
# expected message. The real profiles are checked once, unchanged, and must pass.
# Nothing in profiles/ is modified. The temp folder is removed on exit.
#
# Usage:  tests/profile_faults.sh        Exit 0 = every case behaved as expected.

set -u

repo_root="$(cd "$(dirname "$0")/.." && pwd)"
checker="$repo_root/scripts/check_profiles.py"
sample="$repo_root/profiles/sample.json"

for tool in python3 jq; do
  command -v "$tool" >/dev/null 2>&1 || { echo "profile_faults: $tool is not installed" >&2; exit 1; }
done

scratch="$(mktemp -d "${TMPDIR:-/tmp}/leadgen-profile-faults.XXXXXX")" || exit 1
trap 'rm -rf "$scratch"' EXIT

passed=0
failed=0

# expect_fail <label> <expected message part> <folder>
expect_fail () {
  local label="$1" expected="$2" dir="$3" out code
  out="$(python3 "$checker" --profiles-dir "$dir" 2>&1)"; code=$?
  if [ "$code" -ne 0 ] && printf '%s' "$out" | grep -qF -- "$expected"; then
    printf 'pass  %-24s caught: %s\n' "$label" "$expected"
    passed=$((passed + 1))
  else
    printf 'FAIL  %-24s expected exit 1 with "%s", got exit %s\n' "$label" "$expected" "$code"
    failed=$((failed + 1))
  fi
}

# Fault in a copy only: sample.json unchanged, plus t.json = sample with one edit.
copy_case () {
  local label="$1" edit="$2" expected="$3" dir="$scratch/$1"
  mkdir -p "$dir"
  cp "$sample" "$dir/sample.json"
  jq ".profile_id = \"t\" | $edit" "$sample" > "$dir/t.json"
  expect_fail "$label" "$expected" "$dir"
}

# Same edit in the sample and the copy, so the shapes match and only the rules can catch it.
both_case () {
  local label="$1" edit="$2" expected="$3" dir="$scratch/$1"
  mkdir -p "$dir"
  jq "$edit" "$sample" > "$dir/sample.json"
  jq ".profile_id = \"t\" | $edit" "$sample" > "$dir/t.json"
  expect_fail "$label" "$expected" "$dir"
}

echo "Real profiles (unchanged):"
if python3 "$checker" >/dev/null 2>&1; then
  echo "pass  real profiles pass the check"
  passed=$((passed + 1))
else
  echo "FAIL  real profiles fail the check (run scripts/check_profiles.py to see why)"
  failed=$((failed + 1))
fi

echo "Shape faults:"
copy_case missing-key      'del(.ranking)'                                           'missing key .ranking'
copy_case extra-spend-key  '.spend_cap_usd = 10'                                     'extra key .spend_cap_usd'
copy_case headcount-number '.contact_groups[2].when_headcount_unknown = 5'            'when_headcount_unknown is number'
copy_case wrong-type       '.contact_groups[0].max = "3"'                            '.contact_groups[0].max is string'
copy_case nested-dry-run   '.contact_groups[0].dry_run = true'                       'extra key .contact_groups[0].dry_run'

echo "Rule faults:"
copy_case unknown-family   '.fit_segments[0].likely_families = ["nope"]'             "unknown product family 'nope'"
copy_case unknown-fitseg   '.request_segments[0].fit_segments += ["nope"]'           "unknown fit segment 'nope'"
copy_case bad-naics        '.request_segments[0].naics = ["3255"]'                   "NAICS code that isn't 6 digits"
copy_case duplicate-id     '.product_families += [.product_families[0]]'             'duplicate id'
copy_case verdict-missing  '.verdict_routing = .verdict_routing[0:3]'                'verdict_routing must list each'
copy_case other-missing    '.verdict_routing |= map(select(.verdict != "other"))'    'verdict_routing must list each'
copy_case segment-missing  '.classifier_segments = .classifier_segments[1:]'         'classifier_segments must list each'
copy_case segment-repeated '.classifier_segments += [.classifier_segments[0]]'       'classifier_segments must list each'
copy_case segment-extra    '.classifier_segments += [{"segment": "nope", "fit_segment": null}]' 'classifier_segments must list each'
copy_case segment-unknown  '.classifier_segments[0].fit_segment = "nope"'            "points at unknown fit segment 'nope'"
both_case spend-in-both    '.spend_cap_usd = 10'                                     'looks like a server setting'
both_case cap-in-groups    '.contact_groups |= map(.cap = 5)'                        'looks like a server setting'
copy_case headcount-value  '.contact_groups[2].when_headcount_unknown = "include"'   'when_headcount_unknown must be null or'
copy_case headcount-nolimit '.contact_groups[0].when_headcount_unknown = "last_pass_unless_known_group"' 'applies only to a group with only_below_employees'
copy_case title-not-even   '.contact_groups[0].title_phrases += ["Lab Boss"]'         'must be in evened-out form'
copy_case title-own-group  '.contact_groups[0].title_phrases = ["chemist"]'           "doesn't match its own group"
copy_case title-excluded   '.title_matching.excluded_phrases += ["manager"]'          "doesn't match its own group"
copy_case whole-orphan     '.title_matching.whole_title_only += ["boss"]'             "isn't any group's title phrase"
copy_case hand-not-even    '.title_matching.hand_sorted[0].title = "Head Of Colour"'  'must be in evened-out form'
copy_case hand-no-group    '.title_matching.hand_sorted[0].group = "nope"'           "isn't a contact group"
copy_case known-www        '.known_groups[0].domains = ["www.bigparent.example"]'     "isn't a plain website"
copy_case known-twice      '.known_groups += [.known_groups[0]]'                      'listed twice'
copy_case fit-points-sum   '.fit_score.segment.points = 49'                          "points must be whole numbers adding up to 100"
copy_case fit-level-missing '.fit_score.segment.by_fit = .fit_score.segment.by_fit[1:]' 'by_fit must score each fit rating'
copy_case fit-score-high   '.fit_score.ownership.independent = 16'                   'fit_score.ownership independent must be a whole number'
copy_case fit-band-gap     '.fit_score.headcount.bands[1].from = 12'                 'headcount.bands must run on from 0'
copy_case fit-km-order     '.fit_score.distance.bands = [{"up_to_km": null, "score": 6}, {"up_to_km": 50, "score": 15}]' 'distance.bands must rise'

echo "File faults:"
dir="$scratch/id-mismatch"; mkdir -p "$dir"; cp "$sample" "$dir/sample.json"; cp "$sample" "$dir/other.json"
expect_fail id-mismatch "profile_id doesn't match the file name" "$dir"

dir="$scratch/sample-real-domain"; mkdir -p "$dir"
jq '.existing_accounts[0].domains = ["realcompany.com"]' "$sample" > "$dir/sample.json"
expect_fail sample-real-domain 'must end in .example' "$dir"

dir="$scratch/sample-real-group"; mkdir -p "$dir"
jq '.known_groups[0].domains = ["realgroup.com"]' "$sample" > "$dir/sample.json"
expect_fail sample-real-group 'sample known_groups domains must end in .example' "$dir"

dir="$scratch/broken-json"; mkdir -p "$dir"; cp "$sample" "$dir/sample.json"
printf '{"profile_id": "broken", oops\n' > "$dir/broken.json"
expect_fail broken-json 'not readable as JSON' "$dir"

dir="$scratch/no-sample"; mkdir -p "$dir"
expect_fail no-sample 'sample.json not found' "$dir"

echo "Profile fault tests: $passed passed, $failed failed."
[ "$failed" -eq 0 ]
