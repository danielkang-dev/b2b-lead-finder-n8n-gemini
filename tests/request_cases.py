#!/usr/bin/env python3
"""Runs the saved request cases against the test workflow (Gate S step 9).

Usage:  python3 tests/request_cases.py        Exit 0 = every case behaved as expected.

For each case in tests/requests/input_check_cases.json:
  * spend limits written as {"from_setting": ..., "plus": ...} are filled in
    from the settings table at run time, never hard-coded;
  * the reply must match: HTTP 200 for a good case, 422 for a bad one; ok and
    status; the effective spend cap; for a bad case, exactly the listed fields,
    each with a message containing the listed text;
  * the reply's search_id must have one run-log row with the same status and
    the request stored exactly as sent (or as the case's stored_request says,
    for a request that can't be stored as sent);
  * every case is a test run (open item 21, 20 Oct 2026): the reply says
    test_run, the row is marked is_test, its counts are empty, and no stage
    wrote anything for it (no spend, source, website check or verdict row).
    The test workflow runs in test mode unless the address asks for a real run.
  * a case's front_end options (company_limit, Phase 2 step 7) go in the
    address, beside the request; never run=real.
Across all cases: one new run-log row per case, and no new error_log row
(a bad request is not a system failure, review M9).

Also checks n8n reads the mounted profiles: it sees the same profile files as
profiles/, and can't write to that folder.

Leaves one run-log row per case in leadgen (the data login can't delete).
"""

import json
import subprocess
import sys
from decimal import Decimal

from leadgen_test_lib import ROOT, Results, one, send, sql

CASES = ROOT / "tests" / "requests" / "input_check_cases.json"


def fill(value, settings):
    """Replaces every {"from_setting": k, "plus": p} with the setting's value + p."""
    if isinstance(value, dict):
        if "from_setting" in value:
            total = settings[value["from_setting"]] + Decimal(str(value["plus"]))
            return int(total) if total == total.to_integral_value() else float(total)
        return {k: fill(v, settings) for k, v in value.items()}
    if isinstance(value, list):
        return [fill(v, settings) for v in value]
    return value


def check_case(results, case, settings):
    name = case["name"]
    request = fill(case["request"], settings)
    expect = fill(case["expect"], settings)
    status, reply = send(request, case.get("front_end"))
    if not isinstance(reply, dict):
        results.check(name, False, f"HTTP {status}, reply isn't JSON: {str(reply)[:200]}")
        return

    problems = []
    want_http = 200 if expect["ok"] else 422
    if status != want_http:
        problems.append(f"HTTP {status}, expected {want_http}")
    for key in ("ok", "status"):
        if reply.get(key) != expect[key]:
            problems.append(f"{key} {reply.get(key)!r}, expected {expect[key]!r}")
    if reply.get("test_run") is not True:
        problems.append(f"test_run {reply.get('test_run')!r}, expected True")
    if "effective_spend_cap_usd" in expect:
        got = reply.get("effective_spend_cap_usd")
        if got is None or Decimal(str(got)) != Decimal(str(expect["effective_spend_cap_usd"])):
            problems.append(f"effective_spend_cap_usd {got!r}, expected {expect['effective_spend_cap_usd']!r}")
    if not expect["ok"]:
        errors = reply.get("errors") or []
        got_fields = sorted(str(e.get("field")) for e in errors)
        want_fields = sorted(str(e["field"]) for e in expect["errors"])
        if got_fields != want_fields:
            problems.append(f"error fields {got_fields}, expected {want_fields}")
        for want in expect["errors"]:
            if not any(e.get("field") == want["field"] and want["message_contains"] in (e.get("message") or "")
                       for e in errors):
                problems.append(f"no {want['field']!r} error containing {want['message_contains']!r}")

    search_id = reply.get("search_id")
    if not isinstance(search_id, int):
        problems.append(f"no search_id in the reply: {reply}")
    else:
        sid = search_id
        rows = sql(f"SELECT status, request::text, is_test, counts::text,"
                   f" (SELECT count(*) FROM spend WHERE search_id = {sid})"
                   f" + (SELECT count(*) FROM company_sources WHERE first_search_id = {sid})"
                   f" + (SELECT count(*) FROM website_checks WHERE search_id = {sid})"
                   f" + (SELECT count(*) FROM classifications WHERE search_id = {sid})"
                   f" FROM searches WHERE search_id = {sid}")
        if len(rows) != 1:
            problems.append(f"search {search_id}: {len(rows)} run-log rows, expected 1")
        else:
            row_status, stored, is_test, counts, stage_rows = rows[0]
            if row_status != expect["status"]:
                problems.append(f"run-log status {row_status!r}, expected {expect['status']!r}")
            want_stored = fill(expect["stored_request"], settings) if "stored_request" in expect else request
            if json.loads(stored) != want_stored:
                problems.append("run-log request differs from what was sent")
            if is_test != "t":
                problems.append("the run-log row isn't marked as a test run")
            if counts != "{}" or stage_rows != "0":
                problems.append(f"a stage ran: counts {counts}, {stage_rows} stage row(s)")

    results.check(name, not problems, "; ".join(problems))


def check_profiles_mount(results):
    local = sorted(p.name for p in (ROOT / "profiles").glob("*.json"))
    seen = subprocess.run(
        ["docker", "compose", "exec", "-T", "n8n", "sh", "-c", "cd /data/profiles && ls -1 *.json"],
        cwd=ROOT, capture_output=True, text=True, timeout=30)
    in_n8n = sorted(seen.stdout.split())
    results.check("n8n sees the same profile files as profiles/", seen.returncode == 0 and in_n8n == local,
                  f"n8n sees {in_n8n}, profiles/ has {local}")
    write = subprocess.run(
        ["docker", "compose", "exec", "-T", "n8n", "sh", "-c", "touch /data/profiles/.write-test"],
        cwd=ROOT, capture_output=True, text=True, timeout=30)
    results.check("n8n can't write to the profiles folder (read-only mount)", write.returncode != 0,
                  "a file could be written to /data/profiles")


def main():
    results = Results("Request cases")
    raw = dict(sql("SELECT 'max_spend_per_search_usd', max_spend_per_search_usd::text FROM settings "
                   "UNION ALL SELECT 'dry_run_cap_usd', dry_run_cap_usd::text FROM settings"))
    settings = {k: Decimal(v) for k, v in raw.items()}
    errors_before = int(one("SELECT count(*) FROM error_log"))
    searches_before = int(one("SELECT count(*) FROM searches"))

    print("Profiles mount:")
    check_profiles_mount(results)

    cases = json.loads(CASES.read_text(encoding="utf-8"))["cases"]
    print(f"Request cases (limits from settings: max {settings['max_spend_per_search_usd']}, "
          f"dry run {settings['dry_run_cap_usd']}):")
    for case in cases:
        check_case(results, case, settings)

    print("Across all cases:")
    added = int(one("SELECT count(*) FROM searches")) - searches_before
    results.check(f"one run-log row per case ({len(cases)})", added == len(cases), f"{added} rows added")
    new_errors = int(one("SELECT count(*) FROM error_log")) - errors_before
    results.check("no error_log row (bad requests aren't system failures)", new_errors == 0,
                  f"{new_errors} error_log row(s) added")
    return results.finish()


if __name__ == "__main__":
    sys.exit(main())
