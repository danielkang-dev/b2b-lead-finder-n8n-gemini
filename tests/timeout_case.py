#!/usr/bin/env python3
"""The time limit (open item 9, MVP session 4 step 3; Daniel, 13 and 14 Nov 2026): what a run that hits its limit
ends as, tested rather than read from n8n's code.

Usage:  python3 tests/timeout_case.py        Exit 0 = a run that hits its time limit ends failed, and says so.

Every workflow that starts the main pipeline carries a 45-minute limit (tests/export_check.py). That is too long
to test, so two small test-only workflows stand in, set up the same way with a 3-second limit: LgTimeoutProbe01
(a localhost webhook with the limit, like the test workflow) calls LgTimeoutProbe02 (no limit of its own, like the
main pipeline), which writes a test run-log row (is_test, status running, its execution id) and then waits 20 s.
Nothing outside is called and nothing is spent.

Two cases: the wait is a Wait node, or it's inside a Code node (the request says wait_in: code), the way the page
reader's "Read each site" waits on its requests (code review, 16 Nov 2026).

What n8n 2.44.4 does, found by this test on 14 and 16 Nov 2026: only the starting workflow's limit is enforced (a
sub-workflow's own limit didn't stop it; it was cancelled with its caller). At the limit n8n cancels the starting
run and answers the caller itself, so the reply isn't the contract's failed reply. Expected, in both cases:
  * a reply soon after the limit, well before the 20 s wait ends: HTTP 500, n8n's own body, whose message says
    the execution timed out;
  * the run's row ends 'failed' with that message, never 'completed', never left 'running' (the error workflow
    finds it by its execution id, as for any failure);
  * an error_log row for that run, linked to its row.
And in the Code node case (16 Nov 2026): the sub-workflow's step that was running when the limit hit runs on to
its own end (20 s), then the sub-workflow stops 'canceled'; no later step runs ("Mark probe completed" never
does). So a long step can outlive the limit, but nothing after it is saved or paid for.
Prints the reply, how long it took, and the row's final status, whatever happens.
"""

import json
import subprocess
import sys
import time
import urllib.error
import urllib.request

from leadgen_test_lib import ROOT, Results, one, sql

PROBE = "http://localhost:5690/webhook/lead-gen-timeout-probe"
LIMIT_S, WAIT_IN_RUN_S = 3, 20
REPLY_BY_S = 15      # well before the run's 20 s wait would end
SETTLE_S = 45        # time for the error workflow to write its rows
CHILD_END_S = 40     # time for the sub-workflow's running step to reach its own end


def post(body):
    req = urllib.request.Request(PROBE, data=json.dumps(body).encode("utf-8"), method="POST",
                                 headers={"Content-Type": "application/json"})
    start = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            status, raw = resp.status, resp.read().decode("utf-8")
    except urllib.error.HTTPError as err:
        status, raw = err.code, err.read().decode("utf-8")
    except (urllib.error.URLError, TimeoutError) as err:
        status, raw = None, f"no reply: {err}"
    took = time.monotonic() - start
    try:
        return status, json.loads(raw), took
    except ValueError:
        return status, raw, took


def n8n_run(execution_id):
    """n8n's own record of one execution, read-only: (status, seconds it ran, the steps that ran), or None."""
    if not str(execution_id).isdigit():
        return None
    out = subprocess.run(
        ["docker", "compose", "exec", "-T", "postgres", "psql", "-X", "-q", "-t", "-A", "-F", "\t", "-v",
         "ON_ERROR_STOP=1", "-U", "postgres", "-d", "n8n", "-c",
         "SELECT e.status, coalesce(round(extract(epoch FROM e.\"stoppedAt\" - e.\"startedAt\"), 1)::text, ''), d.data "
         f"FROM execution_entity e JOIN execution_data d ON d.\"executionId\" = e.id WHERE e.id = {int(execution_id)}"],
        cwd=ROOT, capture_output=True, text=True, timeout=30, check=True)
    line = out.stdout.strip()
    if not line:
        return None
    status, seconds, data = line.split("\t", 2)
    flat = json.loads(data)  # n8n keeps run data "flatted": values point to others by their index
    result = flat[int(flat[0]["resultData"])]
    steps = list(flat[int(result["runData"])].keys())
    return status, float(seconds) if seconds else None, steps


def run_case(r, label, body):
    print(f"{label}:")
    last_search = int(one("SELECT coalesce(max(search_id), 0) FROM searches"))
    last_error = int(one("SELECT coalesce(max(error_id), 0) FROM error_log"))

    status, reply, took = post(body)
    ready_by = time.monotonic() + 30
    while status == 404 and time.monotonic() < ready_by:  # n8n just restarted: its webhooks aren't registered yet
        time.sleep(3)
        status, reply, took = post(body)
    print(f"  Reply after {took:.1f} s: HTTP {status} {reply}")

    row = None
    deadline = time.monotonic() + SETTLE_S
    while time.monotonic() < deadline:
        rows = sql("SELECT search_id, status, coalesce(n8n_execution_id, ''), coalesce(left(failure_summary, 160), '') "
                   f"FROM searches WHERE search_id > {last_search} AND is_test AND request->>'probe' = 'time limit' "
                   "ORDER BY search_id")
        row = rows[-1] if rows else None
        if row and row[1] != "running":
            break
        time.sleep(2)
    print(f"  Run-log row: {row}")
    errors = sql("SELECT error_id, coalesce(workflow_id, ''), coalesce(execution_id, ''), coalesce(search_id::text, ''), "
                 f"left(message, 160) FROM error_log WHERE error_id > {last_error} ORDER BY error_id")
    print(f"  New error_log rows ({len(errors)}):")
    for e in errors:
        print(f"      {e[0]}: workflow {e[1]}, execution {e[2]}, search {e[3] or '-'}: {e[4]}")

    r.check(f"{label}: a reply within {REPLY_BY_S} s (limit {LIMIT_S} s, the run waits {WAIT_IN_RUN_S} s)",
            status is not None and took < REPLY_BY_S, f"{took:.1f} s")
    r.check(f"{label}: the reply is HTTP 500 and says the execution timed out (n8n's own reply)",
            status == 500 and "timed out" in str(reply.get("message") if isinstance(reply, dict) else reply),
            str(reply)[:200])
    r.check(f"{label}: the run wrote its test run-log row", row is not None)
    r.check(f"{label}: the run's row ends 'failed', saying it timed out (not 'completed', not left at 'running')",
            row is not None and row[1] == "failed" and "timed out" in row[3], str(row))
    r.check(f"{label}: an error_log row for that run, linked to its row",
            row is not None and any(e[2] == row[2] and e[3] == row[0] for e in errors),
            f"no error_log row with execution {row[2] if row else '?'} and search {row[0] if row else '?'}")
    return row


def main():
    r = Results("Time limit (a run that hits its limit)")
    run_case(r, "Waiting in a Wait node", {})
    row = run_case(r, "Waiting inside a Code node", {"wait_in": "code"})

    # The sub-workflow's own record: wait until its running step has had time to end, then look.
    child = None
    deadline = time.monotonic() + CHILD_END_S
    while time.monotonic() < deadline:
        child = n8n_run(row[2]) if row else None
        if child and child[0] != "running":
            break
        time.sleep(2)
    print(f"  The sub-workflow in n8n: {child}")
    r.check("Code node: the sub-workflow stops 'canceled', not 'success'", child is not None and child[0] == "canceled",
            str(child))
    r.check(f"Code node: its running step ran on to its own end (about {WAIT_IN_RUN_S} s, past the {LIMIT_S} s limit)",
            child is not None and child[1] is not None and child[1] >= WAIT_IN_RUN_S - 1
            and "Wait in code" in child[2], str(child))
    r.check("Code node: no step after it ran ('Mark probe completed' never did)",
            child is not None and "Mark probe completed" not in child[2], str(child))
    return r.finish()


if __name__ == "__main__":
    sys.exit(main())
