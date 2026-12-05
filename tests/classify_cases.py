#!/usr/bin/env python3
"""The classify stage, offline (MVP session 1): no Gemini call, no spend.

  1. Prompt pin: prompts/classify-v1.txt is Phase 0's prompt v1, byte for byte
     (its sha256), the old copy is gone, and both Phase 0's harness and n8n read
     the one file.
  2. The bad-AI-reply failure test (P16), part 1: every bad reply saved in
     tests/units/check_reply.json goes through the whole classify sub-workflow
     (the unit route, saved reply only: no hold, no call) and comes back as a
     bad AI reply with its reason, never a verdict; no spend row and no
     classifications row appear. A good reply comes back as a verdict.
  3. Part 2: the classify workflow's own save query, as the data login, inside
     BEGIN ... ROLLBACK (nothing kept), on a made-up company and test search made
     in the same transaction: each bad reply from part 1 writes no
     classifications row and sets the company aside as "bad AI reply: ..."; a
     refused hold sets it aside as "not classified: ..."; a good reply (the
     control, so the test can see a write) saves one verdict, its segment as a
     slug. A refused call's hold (a bad key) is settled at its full hold.
  3b. A refused call (HTTP 400): Call failed passes it on so its hold is
     settled, then Reply to check stops the run (the two Code nodes run in Node).
  4. Guards: the unit route takes classify with a saved reply only, no
     company_id and one item a request; the pipeline never sends a saved reply;
     the re-score route refuses to run without ?run=real and writes nothing.

Usage:  python3 tests/classify_cases.py        Exit 0 = every case passed.
Standard library only. Needs the stack.
"""

import hashlib
import json
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from leadgen_test_lib import ROOT, TIMEOUT_S, Results, one  # noqa: E402

UNIT_ROUTE = "http://localhost:5690/webhook/lead-gen-test-unit"
RESCORE_ROUTE = "http://localhost:5690/webhook/lead-gen-rescore"
PROMPT = ROOT / "prompts" / "classify-v1.txt"
PROMPT_SHA256 = "527cd3a07299242e713f953e611640d5d6a7683f2547dfc82522fff565983149"  # Phase 0's v1 (19 Oct 2026)
r = Results("Classify cases")


def post(url, body):
    req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), method="POST",
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_S * 2) as resp:
            status, raw = resp.status, resp.read().decode("utf-8")
    except urllib.error.HTTPError as err:
        status, raw = err.code, err.read().decode("utf-8")
    try:
        return status, json.loads(raw)
    except ValueError:
        return status, raw


def counts():
    return one("SELECT (SELECT count(*) FROM spend) || '/' || (SELECT count(*) FROM classifications)"
               " || '/' || (SELECT count(*) FROM searches)")


# ---- 1. Prompt pin ----
print("Prompt pin:")
r.check("prompts/classify-v1.txt is Phase 0's prompt v1 (sha256)",
        PROMPT.exists() and hashlib.sha256(PROMPT.read_bytes()).hexdigest() == PROMPT_SHA256,
        hashlib.sha256(PROMPT.read_bytes()).hexdigest() if PROMPT.exists() else "missing")
r.check("the old copy in scripts/phase0/prompts/ is gone (one prompt file)",
        not (ROOT / "scripts" / "phase0" / "prompts" / "classify-v1.txt").exists())
r.check("Phase 0's harness reads prompts/ (scripts/phase0/gemini.py)",
        'PROMPTS = ROOT / "prompts"' in (ROOT / "scripts" / "phase0" / "gemini.py").read_text(encoding="utf-8"))
stack = (ROOT / "compose" / "stack.yml").read_text(encoding="utf-8")
classify_wf = json.loads((ROOT / "workflows" / "classify.json").read_text(encoding="utf-8"))
reads = [n["parameters"].get("fileSelector") for n in classify_wf["nodes"] if n["name"] == "Read prompt"]
r.check("n8n reads the same file (read-only mount, file access allowed, the classify workflow's path)",
        "- ./prompts:/data/prompts:ro" in stack and "/data/prompts" in stack.split("N8N_RESTRICT_FILE_ACCESS_TO:")[1].split("\n")[0]
        and reads == ["/data/prompts/classify-v1.txt"], f"Read prompt: {reads}")
final = ROOT / "data" / "phase0" / "gemini" / "runs"
finals = [json.loads(p.read_text(encoding="utf-8")) for p in final.glob("*.json")] if final.exists() else []
finals = [x for x in finals if x.get("mode") == "final"]
if finals:
    r.check("the Phase 0 final run used this prompt (its recorded sha256)",
            all(x.get("prompt_sha256") == PROMPT_SHA256 for x in finals), str([x.get("prompt_sha256") for x in finals]))

# ---- 2. Part 1: bad replies through the whole classify sub-workflow ----
print("Bad AI replies through classify (saved replies, no hold, no call):")
spec = json.loads((ROOT / "tests" / "units" / "check_reply.json").read_text(encoding="utf-8"))
pages = [{"kind": "about" if p["url"].endswith("/about") else "home", **p} for p in spec["base_input"]["pages"]]
bad_cases = [c for c in spec["cases"] if c["expect"].get("failure")]
good_case = next(c for c in spec["cases"] if c["expect"].get("segment") == "not stated")
r.check("the saved replies include bad ones", len(bad_cases) >= 15, f"{len(bad_cases)} bad replies")


def classify(case):
    item = {"search_id": None, "company_name": "Acme Coatings (made up)", "profile": "sample", "pages": pages,
            "save": True, "ref": case["name"],
            "test_reply": {"status": case["input"]["status"], "body": case["input"]["body"]}}
    status, reply = post(UNIT_ROUTE, {"unit": "classify", "items": [item]})
    items = reply.get("items") if isinstance(reply, dict) else None
    return (items[0] if status == 200 and isinstance(items, list) and len(items) == 1 else None), status, reply


before = counts()
bad_results = []
for case in bad_cases:
    out, status, reply = classify(case)
    why = case["expect"]["failure"]
    ok = (out is not None and out.get("outcome") == "bad_ai_reply" and out.get("verdict") is None
          and str(out.get("reason")).startswith(f"bad AI reply: {why}") and out.get("saved") is False
          and out.get("cost_usd") is None)
    r.check(f"bad AI reply, not a verdict: {case['name']}", ok,
            f"HTTP {status}: {str(out if out is not None else reply)[:300]}")
    if out is not None:
        bad_results.append(out)
good, status, reply = classify(good_case)
r.check("a good reply comes back as a verdict, its segment as a slug ('not stated' to not_stated)",
        good is not None and good.get("outcome") == "verdict" and good.get("verdict") == "formulator"
        and good.get("segment") == "not_stated", f"HTTP {status}: {str(good if good is not None else reply)[:300]}")
r.check("no spend row, no classifications row and no search row was added", counts() == before,
        f"spend/classifications/searches {before} before, {counts()} after")

# ---- 3. Part 2: the save query, rolled back ----
print("The save query, as the data login, rolled back:")
save_sql = next(n["parameters"]["query"] for n in classify_wf["nodes"] if n["name"] == "Save result").strip().rstrip(";")
no_hold = {**(good or {}), "outcome": "no_hold", "reason": "not classified: Spend cap reached (made up)",
           "verdict": None, "segment": None, "confidence": None, "quote": None, "page": None}


def literal(obj):
    text = json.dumps({k: v for k, v in obj.items() if k != "saved"})
    if "$j$" in text:
        raise ValueError("a saved reply holds the quoting marker")
    return f"jsonb_set(jsonb_set($j${text}$j$::jsonb, '{{company_id}}', to_jsonb(:cid)), '{{search_id}}', to_jsonb(:sid))"


def state(tag):
    return (f"SELECT 'check|{tag}|' || (SELECT count(*) FROM classifications WHERE company_id = :cid) || '|' ||"
            f" (SELECT state || '|' || coalesce(reason, '') FROM stage_status WHERE search_id = :sid AND company_id = :cid);")


lines = ["BEGIN;",
         "SELECT company_id AS cid FROM save_company('unit-test', 'classify-failure-test', 'Acme Coatings (made up)',"
         " p_domain => 'acme-coatings.example') \\gset",
         "INSERT INTO searches (request, profile, country, province, segments, spend_cap_usd, max_contacts_per_company,"
         " dry_run, status, is_test) VALUES ('{\"test\": \"classify failure test\"}', 'sample', 'CA', 'ON',"
         " ARRAY['coatings'], 0, 5, true, 'running', true) RETURNING search_id AS sid \\gset",
         "INSERT INTO stage_status (search_id, company_id, stage, state) VALUES (:sid, :cid, 'discover', 'pending');",
         f"PREPARE save_result(jsonb) AS {save_sql};"]
for i, res in enumerate(bad_results):
    lines += [f"EXECUTE save_result({literal(res)});", state(f"bad{i}")]
lines += [f"EXECUTE save_result({literal(no_hold)});", state("no_hold")]
if good:
    lines += [f"EXECUTE save_result({literal(good)});", state("good"),
              "SELECT 'check|segment|' || segment FROM classifications WHERE company_id = :cid;"]
# A refused call (a bad key: HTTP 400) settles its hold before the run stops:
# a real hold on a second test search, then the workflow's own cost query with no
# usage, as Call failed now passes it on (MVP session 1: search 2555 left one open).
hold_sql, record_sql = (next(n["parameters"]["query"] for n in classify_wf["nodes"] if n["name"] == name).strip().rstrip(";")
                        for name in ("Hold for one call", "Record actual cost"))
lines += ["INSERT INTO searches (request, profile, country, province, segments, spend_cap_usd, max_contacts_per_company,"
          " dry_run, status, is_test) VALUES ('{\"test\": \"classify refused call\"}', 'sample', 'CA', 'ON',"
          " ARRAY['coatings'], 0.25, 5, true, 'running', true) RETURNING search_id AS rsid \\gset",
          hold_sql.replace("$1::jsonb", "jsonb_build_object('search_id', :rsid, 'company_id', :cid, 'input_tokens', 1000)")
          + " \\gset",
          record_sql.replace("$1::jsonb", "jsonb_build_object('spend_id', :spend_id, 'usage', null::jsonb,"
                             " 'call', '{\"refused\": \"made up\"}'::jsonb)") + ";",
          "SELECT 'check|refused|' || :'allowed' || '|' || (a.cost_usd = s.hold_usd) || '|' || a.cost_basis || '|' ||"
          " (SELECT open_holds FROM search_spend WHERE search_id = :rsid)"
          " FROM spend s JOIN spend_actual a USING (spend_id) WHERE spend_id = :spend_id;"]
lines.append("ROLLBACK;")
out = subprocess.run(["docker", "compose", "exec", "-T", "postgres", "psql", "-X", "-q", "-t", "-A", "-F", "|",
                      "-v", "ON_ERROR_STOP=1", "-U", "leadgen_app", "-d", "leadgen"],
                     input="\n".join(lines) + "\n", cwd=ROOT, capture_output=True, text=True, timeout=TIMEOUT_S * 2)
got = {}
for line in out.stdout.splitlines():
    if line.startswith("check|"):
        parts = line.split("|", 2)
        got[parts[1]] = parts[2]
r.check("the save script ran (rolled back)", out.returncode == 0, (out.stderr or out.stdout).strip()[:400])
for i, res in enumerate(bad_results):
    r.check(f"saved nothing, set aside: {res.get('ref')}",
            got.get(f"bad{i}") == f"0|set_aside|{res.get('reason')}", f"got {got.get(f'bad{i}')!r}")
r.check("a refused hold saves nothing and sets the company aside, with the reason",
        got.get("no_hold") == f"0|set_aside|{no_hold['reason']}", f"got {got.get('no_hold')!r}")
r.check("the control: a good reply saves one verdict and marks the company done",
        got.get("good") == "1|done|", f"got {got.get('good')!r}")
r.check("its segment is stored as a slug", got.get("segment") == "not_stated", f"got {got.get('segment')!r}")
r.check("a refused call's hold is settled at its full hold, none left open",
        got.get("refused") == "t|true|no usage in the reply: counted at its full hold|0", f"got {got.get('refused')!r}")
r.check("nothing was kept (rolled back)", counts() == before, f"{before} before, {counts()} after")

# ---- 3b. A refused call: the two Code nodes, run in Node with n8n's $input and $ stood in ----
print("A refused call goes on to settle its hold, then stops the run:")
RUN_NODE = """
const [code, input] = [process.argv[1], JSON.parse(process.argv[2])];
const $input = { first: () => ({ json: input }), all: () => [{ json: input }] };
const $ = () => ({ first: () => ({ json: { pages_sent: [], model: 'm', segments: [] } }) });
try { console.log(JSON.stringify({ ok: true, out: new Function('$input', '$', code)($input, $) })); }
catch (e) { console.log(JSON.stringify({ ok: false, error: e.message })); }
"""
code_of = {n["name"]: n["parameters"]["jsCode"] for n in classify_wf["nodes"] if n["name"] in ("Call failed", "Reply to check")}


def run_node(name, item):
    try:
        out = subprocess.run(["node", "-e", RUN_NODE, code_of[name], json.dumps(item)],
                             capture_output=True, text=True, timeout=TIMEOUT_S)
        return json.loads(out.stdout)
    except (OSError, ValueError, subprocess.SubprocessError) as err:
        return {"ok": False, "error": f"couldn't run node: {err}"}


bad_key = {"error": {"message": '400 - {"error":{"code":400,"message":"API key not valid. Please pass a valid API key."}}',
                     "httpCode": "400"}}
res = run_node("Call failed", bad_key)
item = (res.get("out") or [{}])[0].get("json", {}) if res.get("ok") else {}
r.check("Call failed passes a bad key (HTTP 400) on, marked refused, with no usage (so its hold is settled)",
        str(item.get("refused", "")).startswith("Gemini refused the request (HTTP 400)") and item.get("usage") is None,
        str(res)[:300])
res = run_node("Call failed", {"error": {"message": "429 - busy", "httpCode": "429"}})
item = (res.get("out") or [{}])[0].get("json", {}) if res.get("ok") else {}
r.check("a busy service (HTTP 429) is still a bad AI reply, not refused",
        res.get("ok") and "refused" not in item and item.get("call_note") == "HTTP 429 after 3 tries", str(res)[:300])
res = run_node("Reply to check", {"spend_id": 1, "cost_usd": "0.05", "call": {"refused": "Gemini refused the request (HTTP 400): x"}})
r.check("Reply to check stops the run on a refused call, after the hold is settled",
        res.get("ok") is False and "refused the request (HTTP 400)" in res.get("error", "")
        and "its hold is settled" in res.get("error", ""), str(res)[:300])
res = run_node("Reply to check", {"spend_id": 1, "cost_usd": "0.01", "call": {"status": 200, "body": {}, "call_note": ""}})
r.check("and lets an answered call through", res.get("ok") is True, str(res)[:300])

# ---- 4. Guards ----
print("Guards:")
item = {"search_id": None, "company_name": "Acme Coatings (made up)", "profile": "sample", "pages": pages}
for label, items in (("without a saved reply", [item]),
                     ("with a company_id", [{**item, "company_id": 1, "test_reply": good_case["input"]}]),
                     ("with two items", [{**item, "test_reply": good_case["input"]}] * 2)):
    status, reply = post(UNIT_ROUTE, {"unit": "classify", "items": items})
    r.check(f"the unit route refuses classify {label}", status == 422, f"HTTP {status}: {str(reply)[:200]}")
pipeline = (ROOT / "workflows" / "main-pipeline.json").read_text(encoding="utf-8")
r.check("the pipeline never sends a saved reply (no test_reply anywhere in it)", "test_reply" not in pipeline)
before = counts()
body = {"profile": "sample", "companies": [{"ref": "T00", "name": "Acme Coatings (made up)", "pages": pages}]}
status, reply = post(RESCORE_ROUTE, body)
r.check("the re-score route refuses to run without ?run=real",
        status == 422 and isinstance(reply, dict) and any("run=real" in p for p in reply.get("problems", [])),
        f"HTTP {status}: {str(reply)[:200]}")
r.check("and writes nothing (no search row, no spend)", counts() == before, f"{before} before, {counts()} after")

sys.exit(r.finish())
