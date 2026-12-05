#!/usr/bin/env python3
"""The MCP tool (MVP session 4 step 4; open items 9 and 17): Claude's way in, tested the way Claude Code talks to it.

Usage:  python3 tests/mcp_cases.py        Exit 0 = every case passed.

Talks MCP (JSON-RPC over HTTP, streamable) to http://127.0.0.1:5690/mcp/leadgen, as an MCP client does:
  1. both tools are listed (start_search, search_status);
  2. start_search on a good request: a test run (test_run true, status completed), its run-log row marked
     is_test, and no spend row for it: v1's MCP tool never runs a real search (Daniel, 13 Nov 2026);
  3. start_search on bad requests from tests/requests/input_check_cases.json: rejected with exactly the errors the
     test workflow gives for the same request (one contract, two ways in);
  4. a request that tries to turn on a real run (test_mode or run inside it) is rejected, and is still a test run;
  5. search_status shows a completed, a rejected and a failed run's final status, the latest 5 newest first, and
     says when a search doesn't exist;
  6. the status query's time-limit note, on made-up rows inside BEGIN ... ROLLBACK (the query read from
     workflows/mcp-status.json, as n8n runs it): a run still 'running' 50 minutes after it started gets the note,
     one 10 minutes in doesn't, a finished one doesn't.
Leaves a few test run-log rows (is_test), like the saved request cases. Nothing outside is called; nothing is spent.
"""

import json
import subprocess
import sys
import time
import urllib.error
import urllib.request

from leadgen_test_lib import ROOT, Results, one, send, sql

MCP = "http://127.0.0.1:5690/mcp/leadgen"
CASES = {c["name"]: c for c in json.loads((ROOT / "tests" / "requests" / "input_check_cases.json")
                                          .read_text(encoding="utf-8"))["cases"]}
GOOD = CASES["good-sample-province-defaults"]["request"]


class Client:
    """A small MCP client: initialize, then requests with the session id the server gives."""

    def __init__(self):
        self.session, self.next_id = None, 1

    def post(self, body):
        headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
        if self.session:
            headers["mcp-session-id"] = self.session
        req = urllib.request.Request(MCP, data=json.dumps(body).encode("utf-8"), method="POST", headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                status, ctype = resp.status, resp.headers.get("Content-Type", "")
                self.session = resp.headers.get("mcp-session-id") or self.session
                raw = resp.read().decode("utf-8")
        except urllib.error.HTTPError as err:
            return err.code, err.read().decode("utf-8")[:300]
        if "text/event-stream" in ctype:  # one or more 'data:' lines; the reply is the one with our id
            msgs = [json.loads(line[5:]) for line in raw.splitlines() if line.startswith("data:") and line[5:].strip()]
            mine = [m for m in msgs if m.get("id") == body.get("id")]
            return status, (mine or msgs or [None])[-1]
        return status, json.loads(raw) if raw.strip() else None

    def request(self, method, params=None):
        body = {"jsonrpc": "2.0", "id": self.next_id, "method": method, "params": params or {}}
        self.next_id += 1
        return self.post(body)

    def notify(self, method):
        return self.post({"jsonrpc": "2.0", "method": method})

    def call(self, tool, arguments):
        """The tool's reply, read from the text content as JSON; or the raw result when it isn't JSON."""
        status, msg = self.request("tools/call", {"name": tool, "arguments": arguments})
        if not isinstance(msg, dict) or "result" not in msg:
            return {"_no_result": f"HTTP {status} {msg}"}
        texts = [c.get("text", "") for c in msg["result"].get("content", []) if c.get("type") == "text"]
        try:
            reply = json.loads(texts[0]) if texts else msg["result"]
        except ValueError:
            return {"_not_json": texts[0][:300]}
        return reply[0] if isinstance(reply, list) and len(reply) == 1 else reply


def spend_rows(search_id):
    return int(one(f"SELECT count(*) FROM spend WHERE search_id = {int(search_id)}"))


def status_query_cases(r):
    """Section 6: the status query on made-up rows, rolled back."""
    wf = json.loads((ROOT / "workflows" / "mcp-status.json").read_text(encoding="utf-8"))
    query = next(n for n in wf["nodes"] if n["name"] == "Read run log")["parameters"]["query"].rstrip().rstrip(";")
    if "$zzq$" in query:
        r.check("the status query can be read for the database cases", False, "it holds the quote marker")
        return
    cols = ("request, profile, country, centre, radius_km, segments, spend_cap_usd, max_contacts_per_company, "
            "dry_run, status, n8n_execution_id, is_test, started_at")
    vals = "'{\"zz\": \"made up\"}', 'sample', 'CA', 'Toronto, ON', 100, ARRAY['inks'], 0, 1, false"
    script = f"""
BEGIN;
INSERT INTO searches (search_id, {cols}) OVERRIDING SYSTEM VALUE VALUES
  (990000001, {vals}, 'running', 'zz-old', true, now() - interval '50 minutes'),
  (990000002, {vals}, 'running', 'zz-new', true, now() - interval '10 minutes');
INSERT INTO searches (search_id, {cols}, finished_at) OVERRIDING SYSTEM VALUE VALUES
  (990000003, {vals}, 'completed', 'zz-done', true, now() - interval '50 minutes', now() - interval '40 minutes');
PREPARE zz_status(text) AS {query};
EXECUTE zz_status('990000001');
EXECUTE zz_status('990000002');
EXECUTE zz_status('990000003');
ROLLBACK;
"""
    out = subprocess.run(["docker", "compose", "exec", "-T", "postgres", "psql", "-X", "-q", "-t", "-A", "-F", "\t",
                          "-v", "ON_ERROR_STOP=1", "-U", "postgres", "-d", "leadgen", "-f", "-"],
                         cwd=ROOT, input=script, capture_output=True, text=True, timeout=60)
    if out.returncode != 0:
        r.check("the status query runs on made-up rows", False, out.stderr.strip()[:300])
        return
    rows = [json.loads(line.split("\t")[0]) for line in out.stdout.splitlines() if line.startswith("[")]
    notes = [(x[0]["search_id"], x[0].get("time_limit_note")) if x else None for x in rows]
    r.check("status query: 'running' 50 minutes after it started gets the time-limit note naming its execution",
            len(notes) == 3 and notes[0][0] == 990000001 and "treat it as failed" in (notes[0][1] or "")
            and "zz-old" in notes[0][1], str(notes))
    r.check("status query: 'running' 10 minutes in, or finished, gets no note",
            len(notes) == 3 and notes[1] == (990000002, None) and notes[2] == (990000003, None), str(notes))
    left = int(one("SELECT count(*) FROM searches WHERE search_id >= 990000001 AND search_id <= 990000003"))
    r.check("the made-up rows were rolled back", left == 0, f"{left} left")


def main():
    r = Results("MCP tool (test runs only, no spend)")
    c = Client()
    status, init = c.request("initialize", {"protocolVersion": "2025-03-26", "capabilities": {},
                                            "clientInfo": {"name": "lead-gen-tests", "version": "1"}})
    ready_by = time.monotonic() + 30
    while status == 404 and time.monotonic() < ready_by:  # n8n just restarted: the endpoint isn't registered yet
        time.sleep(3)
        c = Client()
        status, init = c.request("initialize", {"protocolVersion": "2025-03-26", "capabilities": {},
                                                "clientInfo": {"name": "lead-gen-tests", "version": "1"}})
    if not r.check("the MCP endpoint answers initialize", status == 200 and isinstance(init, dict) and "result" in init,
                   f"HTTP {status} {str(init)[:300]}"):
        return r.finish()
    c.notify("notifications/initialized")

    print("Tools:")
    _, listed = c.request("tools/list")
    tools = {t["name"]: t for t in (listed or {}).get("result", {}).get("tools", [])}
    r.check("both tools are listed: start_search and search_status", set(tools) == {"start_search", "search_status"},
            str(sorted(tools)))
    r.check("start_search takes request; search_status takes search_id",
            "request" in json.dumps(tools.get("start_search", {}).get("inputSchema"))
            and "search_id" in json.dumps(tools.get("search_status", {}).get("inputSchema")),
            json.dumps({k: v.get("inputSchema") for k, v in tools.items()})[:400])

    print("start_search:")
    good = c.call("start_search", {"request": GOOD})
    print(f"      good request: {json.dumps(good)[:300]}")
    sid = good.get("search_id")
    r.check("a good request: ok, status completed, test_run true, with a search_id",
            good.get("ok") is True and good.get("status") == "completed" and good.get("test_run") is True and sid)
    if sid:
        r.check("its run-log row is a test run, and nothing was spent",
                one(f"SELECT is_test FROM searches WHERE search_id = {int(sid)}") == "t" and spend_rows(sid) == 0)
    for name in ("bad-several-problems-at-once", "bad-unknown-field", "bad-not-an-object"):
        req = CASES[name]["request"]
        via_mcp = c.call("start_search", {"request": req})
        _, via_webhook = send(req)
        r.check(f"{name}: rejected with exactly the test workflow's errors",
                via_mcp.get("status") == "rejected" and via_mcp.get("test_run") is True
                and via_mcp.get("errors") == (via_webhook or {}).get("errors") and via_mcp.get("errors"),
                f"MCP {json.dumps(via_mcp)[:300]} | webhook {json.dumps(via_webhook)[:300]}")
    for extra in ({"test_mode": False}, {"run": "real"}):
        tried = c.call("start_search", {"request": {**GOOD, **extra}})
        field = next(iter(extra))
        r.check(f"'{field}' inside the request can't turn on a real run: rejected as an unknown field, a test run",
                tried.get("status") == "rejected" and tried.get("test_run") is True
                and any(e.get("field") == field for e in tried.get("errors") or []), json.dumps(tried)[:300])
        if tried.get("search_id"):
            r.check(f"  ... and nothing was spent ({field})", spend_rows(tried["search_id"]) == 0)

    print("search_status:")
    if sid:
        st = c.call("search_status", {"search_id": sid})
        row = (st.get("searches") or [{}])[0]
        r.check("the good request's search: completed, a test run, its spend 0",
                st.get("ok") is True and row.get("search_id") == sid and row.get("status") == "completed"
                and row.get("test_run") is True and float(row.get("spend_actual_usd") or 0) == 0, json.dumps(st)[:300])
    rejected = int(one("SELECT max(search_id) FROM searches WHERE status = 'rejected'"))
    st = c.call("search_status", {"search_id": rejected})
    row = (st.get("searches") or [{}])[0]
    r.check("a rejected search: status rejected, with its errors", row.get("status") == "rejected" and row.get("errors"),
            json.dumps(st)[:300])
    failed = one("SELECT max(search_id) FROM searches WHERE status = 'failed'")
    if failed:
        st = c.call("search_status", {"search_id": int(failed)})
        row = (st.get("searches") or [{}])[0]
        r.check("a failed search: status failed, with its failure summary and execution_id",
                row.get("status") == "failed" and row.get("failure_summary") and row.get("execution_id"),
                json.dumps(st)[:300])
    else:
        r.check("a failed search exists to show (check 27 leaves one)", False)
    latest = c.call("search_status", {"search_id": 0})
    ids = [x.get("search_id") for x in latest.get("searches") or []]
    newest = int(one("SELECT max(search_id) FROM searches"))
    r.check("search_id 0: the latest 5, newest first", len(ids) == 5 and ids == sorted(ids, reverse=True)
            and ids[0] == newest, f"{ids}, newest {newest}")
    missing = c.call("search_status", {"search_id": 999999999})
    r.check("a search that doesn't exist says so", missing.get("ok") is False
            and "no search 999999999" in str(missing.get("message")), json.dumps(missing)[:200])
    for odd in (3098.5, -1):
        got = c.call("search_status", {"search_id": odd})
        r.check(f"search_id {odd}: a clear 'whole number' answer, not an n8n error (code review, 16 Nov 2026)",
                got.get("ok") is False and "must be a whole number" in str(got.get("message")),
                json.dumps(got)[:200])

    print("The status query's time-limit note (made-up rows, rolled back):")
    status_query_cases(r)
    return r.finish()


if __name__ == "__main__":
    sys.exit(main())
