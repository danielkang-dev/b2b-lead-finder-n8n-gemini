#!/usr/bin/env python3
"""Forced failure from outside the editor (Gate S step 9; decisions M7, 12 Oct 2026).

Usage:  python3 tests/forced_failure.py        Exit 0 = the failure was handled as expected.

Puts a temporary broken profile, profiles/zz_forced_failure.json, in the
read-only profiles mount, sends one good request to the test workflow, and
removes the file straight after (also on a crash; scripts/check.sh fails if it
is still there). The main pipeline fails at "Parse profiles", before the input
check. Expected:
  * the reply: HTTP 500, ok false, status failed, with the execution_id of the
    test workflow's run;
  * an error_log row for that execution_id (the reply points to it);
  * an error_log row from the main pipeline itself (LgMainPipeline01). Without
    it, a failure after the pipeline's run-log row exists would leave that row
    stuck at running (Daniel, 14 Oct 2026);
  * no new run-log row: a failure before the input check shows in error_log and
    the failed reply only (Daniel, 14 Oct 2026).
Prints every new error_log row's workflow, node and execution id.
"""

import sys
import time

from leadgen_test_lib import ROOT, Results, one, send, sql

BROKEN = ROOT / "profiles" / "zz_forced_failure.json"
PIPELINE, TEST_WORKFLOW = "LgMainPipeline01", "LgTestWebhook001"
WAIT_S = 30


def main():
    results = Results("Forced failure")
    if BROKEN.exists():
        results.check("no leftover broken profile before the test", False,
                      f"{BROKEN.relative_to(ROOT)} is already there; remove it first")
        return results.finish()

    last_error = int(one("SELECT coalesce(max(error_id), 0) FROM error_log"))
    searches_before = int(one("SELECT count(*) FROM searches"))

    try:
        BROKEN.write_text('{"profile_id": "zz_forced_failure", this is not JSON\n', encoding="utf-8")
        status, reply = send({"profile": "sample", "centre": "Toronto, ON", "radius_km": 100,
                              "segments": ["inks"], "spend_cap_usd": 5})
    finally:
        BROKEN.unlink(missing_ok=True)
    results.check("the temporary broken profile is removed straight after", not BROKEN.exists(),
                  f"{BROKEN.relative_to(ROOT)} is still there: remove it now")

    print(f"Reply: HTTP {status} {reply}")
    ok_reply = (status == 500 and isinstance(reply, dict) and reply.get("ok") is False
                and reply.get("status") == "failed" and reply.get("execution_id"))
    results.check("the reply is HTTP 500, status failed, with an execution_id", bool(ok_reply))
    execution_id = str(reply.get("execution_id")) if isinstance(reply, dict) else None

    # The error workflow runs after the failed execution ends, so give it time.
    rows = []
    deadline = time.monotonic() + WAIT_S
    while time.monotonic() < deadline:
        rows = sql("SELECT error_id, coalesce(workflow_id, ''), coalesce(node_name, ''), "
                   "coalesce(execution_id, ''), coalesce(search_id::text, ''), left(message, 120) "
                   f"FROM error_log WHERE error_id > {last_error} ORDER BY error_id")
        workflows = {r[1] for r in rows}
        if {PIPELINE, TEST_WORKFLOW} <= workflows:
            break
        time.sleep(2)

    print(f"New error_log rows ({len(rows)}):")
    for error_id, workflow_id, node, exec_id, search_id, message in rows:
        print(f"      {error_id}: workflow {workflow_id}, node {node!r}, execution {exec_id}, "
              f"search {search_id or '-'}: {message}")

    results.check("an error_log row for the reply's execution_id",
                  any(r[3] == execution_id for r in rows),
                  f"no row with execution_id {execution_id}")
    results.check("an error_log row from the main pipeline itself (at 'Parse profiles')",
                  any(r[1] == PIPELINE and r[2] == "Parse profiles" for r in rows),
                  "the main pipeline's own failure wasn't logged: a failure after its run-log row "
                  "exists would leave that row at running")
    added = int(one("SELECT count(*) FROM searches")) - searches_before
    results.check("no run-log row (the failure came before the input check)", added == 0,
                  f"{added} run-log row(s) added")
    return results.finish()


if __name__ == "__main__":
    sys.exit(main())
