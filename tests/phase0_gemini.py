"""Offline tests for the Phase 0 Gemini harness (no network, no spend, never the real key file).

Covers: the key reader (made-up keys in temp files only), the key's place in a request (header only),
the reply check (P16: a malformed or empty reply is a failure, never a verdict), the evened-out quote
check (P14), the spend ledger and its US$1.80 stop, the held-back guard, the prompt files (no
held-back company named), and the scoring maths.
Run with the project venv:  .venv/bin/python tests/phase0_gemini.py
"""

import json
import shutil
import socket
import sys
import tempfile
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts" / "phase0"))
sys.path.insert(0, str(ROOT / "tests"))


def _no_network(*_args, **_kwargs):
    raise RuntimeError("a test tried to use the network")


socket.socket.connect = _no_network
socket.create_connection = _no_network

from leadgen_test_lib import Results  # noqa: E402
import gemini as g  # noqa: E402
import gemini_key  # noqa: E402
import gemini_score  # noqa: E402

r = Results("Phase 0 Gemini harness")
tmp = Path(tempfile.mkdtemp(prefix="phase0-gemini-test-"))
FAKE_KEY = "AIzaFAKE-made-up-test-key-0123456789ab"
g.MIN_GAP_S = 0
gemini_key.read_key.__defaults__ = (tmp / "no-such.env",)   # nothing here can fall back to the real file
g._session.post = g._session.get = _no_network

HOME = "https://acme-coatings.example/"
ABOUT = "https://acme-coatings.example/about"
PAGES = [("home", HOME, "Welcome to Acme. We formulate and manufacture\nindustrial COATINGS for machinery makers. "
                        "Call us today."),
         ("about", ABOUT, "Founded in 1980, Acme grew from one plant to three. We also distribute "
                          "resins made by other companies.")]
GOOD = {"verdict": "formulator", "segment": "industrial_oem", "confidence": 0.92,
        "quote": "We formulate and manufacture industrial coatings for machinery makers.", "page": HOME}
USAGE = {"promptTokenCount": 4000, "candidatesTokenCount": 100, "thoughtsTokenCount": 300, "totalTokenCount": 4400}


def body_with(obj=None, *, text=None, finish="STOP", thought=None, usage=USAGE, model=g.MODEL):
    parts = ([{"text": thought, "thought": True}] if thought else []) + \
            [{"text": json.dumps(obj) if text is None else text}]
    return {"candidates": [{"content": {"role": "model", "parts": parts}, "finishReason": finish}],
            "usageMetadata": usage, "modelVersion": model}


def check(obj, **kw):
    return g.check_reply(200, body_with(obj, **kw), PAGES)


def env_file(text):
    path = tmp / f"env-{abs(hash(text))}"
    path.write_text(text, encoding="utf-8")
    return path


print("Key reader (made-up keys in temp files only):")
r.check("the default file is ~/.config/lead-gen/.env",
        gemini_key.ENV_FILE == Path.home() / ".config" / "lead-gen" / ".env", str(gemini_key.ENV_FILE))
got = gemini_key.read_key(env_file(f"# comment\nLEADGEN_APP_DB_PASSWORD=other-secret-value\n"
                                   f"GEMINI_API_KEY={FAKE_KEY}\nN8N_ENCRYPTION_KEY=x\n"))
r.check("reads only the GEMINI_API_KEY line, among other lines", got == FAKE_KEY, "wrong value")
r.check("double and single quotes are taken off",
        gemini_key.read_key(env_file(f'GEMINI_API_KEY="{FAKE_KEY}"\n')) == FAKE_KEY
        and gemini_key.read_key(env_file(f"GEMINI_API_KEY='{FAKE_KEY}'\n")) == FAKE_KEY)
for label, text in (("a missing file", None), ("no GEMINI_API_KEY line", "OTHER=1\n"),
                    ("a commented-out line only", f"# GEMINI_API_KEY={FAKE_KEY}\n"),
                    ("an empty value", "GEMINI_API_KEY=\n"),
                    ("two GEMINI_API_KEY lines", f"GEMINI_API_KEY={FAKE_KEY}\nGEMINI_API_KEY={FAKE_KEY}x\n"),
                    ("a value with a space (inline comment)", f"GEMINI_API_KEY={FAKE_KEY} # mine\n"),
                    ("a value too short", "GEMINI_API_KEY=abc\n")):
    path = tmp / "missing.env" if text is None else env_file(text)
    try:
        gemini_key.read_key(path)
        r.check(f"refused: {label}", False, "no KeyProblem")
    except gemini_key.KeyProblem as err:
        r.check(f"refused: {label}, and the message holds no value", FAKE_KEY not in str(err)
                and "other-secret" not in str(err) and str(path) in str(err), str(err))

print("The key's place in a request (header only):")
seen = {}


class _Resp:
    def __init__(self, status, payload):
        self.status_code, self._payload, self.text, self.headers = status, payload, json.dumps(payload), {}

    def json(self):
        return self._payload


def capture_post(url, json=None, timeout=None, headers=None):
    seen.update(url=url, body=json, timeout=timeout, headers=headers)
    return _Resp(200, body_with(GOOD))


g._session.post = capture_post
status, text, _ = g._post(g.generate_url(), FAKE_KEY, {"contents": []})
g._session.post = _no_network
r.check("the key is sent in the x-goog-api-key header", seen["headers"].get("x-goog-api-key") == FAKE_KEY)
r.check("the key is not in the web address or the body",
        FAKE_KEY not in seen["url"] and FAKE_KEY not in json.dumps(seen["body"]), seen["url"])
r.check("the call has a 30-second limit for the reply", seen["timeout"] == (10, 30), str(seen["timeout"]))
r.check("the address names the pinned model, and the pinned model is no 'latest' alias",
        seen["url"] == f"{g.API}/models/{g.MODEL}:generateContent" and "latest" not in g.MODEL, seen["url"])
try:
    g.generate_url("gemini-flash-latest")
    r.check("a model other than the pinned one is refused", False)
except g.PermanentError:
    r.check("a model other than the pinned one is refused", True)
pages_seen = []


def fake_get(url):
    pages_seen.append(url)
    if "pageToken" not in url:
        return _Resp(200, {"models": [{"name": f"models/{g.MODEL}", "version": "001",
                                       "supportedGenerationMethods": ["generateContent"]}], "nextPageToken": "p2"})
    return _Resp(200, {"models": [{"name": "models/other", "supportedGenerationMethods": []}]})


listed = g.list_models(FAKE_KEY, get=fake_get)
r.check("listing models reads every page, with no key in any address",
        [m[0] for m in listed] == [f"models/{g.MODEL}", "models/other"] and all(FAKE_KEY not in u for u in pages_seen),
        str(pages_seen))

print("Request shape:")
row = {"id": "X1", "company": "Acme Coatings Ltd (note of ours)", "website": HOME, "split": "tune"}
req = g.build_request(row, "tune", PAGES, "SYSTEM TEXT")
user = req["contents"][0]["parts"][0]["text"]
cfg = req["generationConfig"]
r.check("the prompt file is the system instruction", req["systemInstruction"]["parts"][0]["text"] == "SYSTEM TEXT")
r.check("the business name has our bracketed note dropped", "Acme Coatings Ltd\n" in user + "\n"
        and "note of ours" not in user, user[:80])
r.check("each page is sent with its kind and address", f"=== PAGE 1 (home): {HOME}" in user
        and f"=== PAGE 2 (about): {ABOUT}" in user)
r.check("fixed reply shape: JSON, the schema, output cap, thinking level",
        cfg["responseMimeType"] == "application/json" and cfg["responseJsonSchema"] == g.REPLY_SCHEMA
        and cfg["maxOutputTokens"] == g.MAX_OUTPUT_TOKENS and cfg["thinkingConfig"]["thinkingLevel"] == g.THINKING_LEVEL)
r.check("no tools: Grounding with Google Search stays off", "tools" not in req and "google" not in json.dumps(cfg).lower())
site = tmp / "pages" / "acme-coatings.example"
site.mkdir(parents=True)
(site / "0-home.txt").write_text(" ".join(f"w{i}" for i in range(g.PAGE_WORDS_MAX + 50)), encoding="utf-8")
(site / "1-about.txt").write_text("About us.", encoding="utf-8")
(site / "meta.json").write_text(json.dumps({"readable": True, "pages": [
    {"kind": "home", "url": HOME, "final_url": HOME + "en/", "text_file": "0-home.txt"},
    {"kind": "about", "url": ABOUT, "final_url": HOME + "en/", "text_file": "1-about.txt"},
    {"kind": "product", "url": ABOUT + "x", "final_url": ABOUT + "x", "error": "HTTP 404"}]}), encoding="utf-8")
loaded = g.load_pages(row, tmp / "pages")
r.check("pages: only those with saved text, at their final address, capped at the word limit, "
        "and a page that redirected to an address already sent isn't sent twice",
        len(loaded) == 1 and loaded[0][1] == HOME + "en/" and len(loaded[0][2].split()) == g.PAGE_WORDS_MAX,
        str([(k, a, len(t.split())) for k, a, t in loaded]))

print("Reply check (P16): a malformed or empty reply is a failure, never a verdict:")
good = check(GOOD)
r.check("a good reply passes with its verdict, segment and confidence",
        not good["failure"] and good["verdict"] == "formulator" and good["segment"] == "industrial_oem"
        and good["confidence"] == 0.92 and good["quote_found"], str(good))
r.check("the model's thought parts are not read as the reply",
        not check(GOOD, thought='{"verdict": "other"}')["failure"])
bad_cases = [
    ("HTTP 500", g.check_reply(500, {"error": {}}, PAGES)),
    ("no reply body", g.check_reply(200, None, PAGES)),
    ("no candidates", g.check_reply(200, {"candidates": []}, PAGES)),
    ("prompt blocked", g.check_reply(200, {"promptFeedback": {"blockReason": "SAFETY"}}, PAGES)),
    ("cut off at the output limit (MAX_TOKENS)", check(GOOD, finish="MAX_TOKENS")),
    ("empty text", check(None, text="  ")),
    ("text that isn't JSON", check(None, text="formulator, I think")),
    ("a JSON list", check(None, text="[1, 2]")),
    ("a field missing", check({k: v for k, v in GOOD.items() if k != "page"})),
    ("an extra field", check({**GOOD, "reason": "x"})),
    ("a verdict not on the list", check({**GOOD, "verdict": "manufacturer"})),
    ("a formulator with no segment", check({**GOOD, "segment": "none"})),
    ("a segment not on the list", check({**GOOD, "segment": "aerospace"})),
    ("a segment given for an applicator", check({**GOOD, "verdict": "applicator"})),
    ("confidence above 1", check({**GOOD, "confidence": 1.5})),
    ("confidence below 0", check({**GOOD, "confidence": -0.1})),
    ("confidence as text", check({**GOOD, "confidence": "0.9"})),
    ("confidence as true", check({**GOOD, "confidence": True})),
    ("a formulator with an empty quote", check({**GOOD, "quote": " "})),
    ("a distributor with no page", check({**GOOD, "verdict": "distributor", "segment": "none", "page": ""})),
    ("a reply from another model", check(GOOD, model="gemini-3.6-flash")),
]
for label, got in bad_cases:
    r.check(f"failure: {label}", bool(got["failure"]) and got["verdict"] is None, str(got))

print("Quote check (P14), compared after evening out spaces, line breaks and capitals:")
got = check({**GOOD, "quote": "we formulate and   manufacture industrial coatings for MACHINERY makers"})
r.check("found despite different spaces, line breaks and capitals", got["quote_found"] and got["verdict"] == "formulator")
got = check({**GOOD, "verdict": "distributor", "segment": "none",
             "quote": "We also distribute resins made by other companies’", "page": ABOUT})
r.check("found despite a curly quote mark", got["quote_found"] and got["verdict"] == "distributor", str(got))
for label, change, note in (
        ("a quote on another page than the one cited", {"page": ABOUT}, "another page"),
        ("a quote on no page sent", {"quote": "We are the leading maker of marine coatings worldwide."}, "not found"),
        ("a cited page that wasn't sent", {"page": "https://elsewhere.example/"}, "isn't one of the pages"),
        ("a quote under 5 words", {"quote": "industrial COATINGS for machinery"}, "under 5 words")):
    got = check({**GOOD, **change})
    r.check(f"verdict becomes unclear: {label}, the model's verdict kept",
            not got["failure"] and got["verdict"] == "unclear" and got["model_verdict"] == "formulator"
            and note in got["quote_note"], str(got))
got = check({"verdict": "unclear", "segment": "none", "confidence": 0.3, "quote": "", "page": ""})
r.check("the model's own unclear with no quote is a result, not a failure",
        not got["failure"] and got["verdict"] == "unclear", str(got))
same_address = [("home", HOME, "Welcome to Acme."), ("about", HOME, PAGES[0][2])]
got = g.check_reply(200, body_with(GOOD), same_address)
r.check("found on the second of two pages sent under the same address (code review, 19 Oct 2026)",
        got["quote_found"] and got["verdict"] == "formulator", str(got))

print("Spend ledger and the US$1.80 stop:")
ledger = tmp / "ledger.jsonl"
TAG = {"run": "t", "company": "X1", "prompt_version": "v0"}
r.check("an empty ledger has spent nothing", g.spent_usd(g.ledger_entries(ledger)) == 0)
entries = [{"kind": "hold", "call_id": "a", "hold_usd": 0.02}, {"kind": "actual", "call_id": "a", "cost_usd": 0.005},
           {"kind": "hold", "call_id": "b", "hold_usd": 0.02}, {"kind": "actual", "call_id": "b", "cost_usd": 0.03},
           {"kind": "hold", "call_id": "c", "hold_usd": 0.02}]
r.check("a lower actual frees its hold, a higher one counts in full, a crashed try counts at its hold",
        abs(g.spent_usd(entries) - 0.055) < 1e-9, str(g.spent_usd(entries)))
r.check("cost from usage: prompt at the input price, output and thoughts at the output price",
        abs(g.cost_usd(USAGE) - (4000 * g.PRICE_IN_PER_M + 400 * g.PRICE_OUT_PER_M) / 1e6) < 1e-12)
r.check("no usage, or usage without counts, gives no cost (the hold counts instead)",
        g.cost_usd(None) is None and g.cost_usd({"totalTokenCount": 5}) is None)
calls = []


def fake_post(replies):
    def post(url, key, body):
        calls.append(url)
        item = replies.pop(0)
        if isinstance(item, Exception):
            raise item
        return item
    return post


req_body = {"contents": [{"parts": [{"text": "x" * 3000}]}]}
hold = g.hold_usd(req_body)


def seed(path, spent):
    path.write_text(json.dumps({"kind": "hold", "call_id": "seed", "hold_usd": spent}) + "\n"
                    + json.dumps({"kind": "actual", "call_id": "seed", "cost_usd": spent}) + "\n", encoding="utf-8")


ok_reply = (200, json.dumps(body_with(GOOD)), "")
seed(ledger, g.STOP_USD - hold)
calls.clear()
status, reply, tries, error = g.call(req_body, key=FAKE_KEY, ledger=ledger, tag=TAG, post=fake_post([ok_reply]),
                                     sleep=lambda s: None)
r.check("a try that takes the total to exactly US$1.80 is sent", status == 200 and len(calls) == 1)
seed(ledger, g.STOP_USD - hold + 0.01)
calls.clear()
lines_before = ledger.read_text().count("\n")
try:
    g.call(req_body, key=FAKE_KEY, ledger=ledger, tag=TAG, post=fake_post([ok_reply]), sleep=lambda s: None)
    r.check("a try one cent past US$1.80 is refused", False, "not refused")
except g.SpendStop:
    r.check("a try one cent past US$1.80 is refused before anything is sent, ledger unchanged",
            not calls and ledger.read_text().count("\n") == lines_before)
ledger.unlink()
calls.clear()
status, reply, tries, error = g.call(req_body, key=FAKE_KEY, ledger=ledger, tag=TAG,
                                     post=fake_post([(503, '{"error": {"message": "busy"}}', ""), ok_reply]),
                                     sleep=lambda s: None)
e = g.ledger_entries(ledger)
r.check("a 503 is retried: 2 tries, each with a hold before it and an actual after",
        status == 200 and tries == 2 and [x["kind"] for x in e] == ["hold", "actual", "hold", "actual"])
r.check("the 503 try (no usage) counts at its hold; the good one at its usage",
        e[1]["cost_from"] == "hold" and e[1]["cost_usd"] == e[0]["hold_usd"] and e[3]["cost_from"] == "usage")
ledger.unlink()
calls.clear()
status, reply, tries, error = g.call(req_body, key=FAKE_KEY, ledger=ledger, tag=TAG,
                                     post=fake_post([requests.exceptions.Timeout()] * 3), sleep=lambda s: None)
r.check("time-outs: at most 2 retries, then a failure with no verdict, every try at its hold",
        tries == 3 and status == 0 and "timed out" in error and len(calls) == 3
        and abs(g.spent_usd(g.ledger_entries(ledger)) - 3 * hold) < 1e-9, error)
calls.clear()
try:
    g.call(req_body, key=FAKE_KEY, ledger=ledger, tag=TAG,
           post=fake_post([(400, json.dumps({"error": {"message": f"bad key {FAKE_KEY}"}}), "")]), sleep=lambda s: None)
    r.check("a 400 stops the run", False, "no PermanentError")
except g.PermanentError as err:
    r.check("a 400 isn't retried, stops the run, and its message never shows the key",
            len(calls) == 1 and FAKE_KEY not in str(err) and "[key]" in str(err), str(err))
bad_ledger = tmp / "bad-ledger.jsonl"
bad_ledger.write_text("{not json\n", encoding="utf-8")
try:
    g.call(req_body, key=FAKE_KEY, ledger=bad_ledger, tag=TAG, post=fake_post([ok_reply]), sleep=lambda s: None)
    r.check("a broken ledger line stops the run", False)
except g.LedgerProblem:
    r.check("a broken ledger line stops the run before anything is sent (the spend isn't guessed)", True)

print("Held-back guard:")
# The labelled test set names 40 real companies, so the public copy uses 40 made-up rows of the same shape,
# here and in the runner test below (the test set isn't in the copy).
rows = [{"id": f"T{i:02d}", "company": f"Zzqq{i:02d} Widgetworks", "website": f"zzqq{i:02d}.example",
         "group": "formulator", "draft_verdict": "formulator", "draft_segment": "wood", "quote": "", "page": "",
         "sources": "npri", "within_100km": "yes", "split": "tune" if i <= 25 else "held_back",
         "daniel_confirms": "yes", "note": ""} for i in range(1, 41)]
g.read_test_set = lambda *a, **k: (list(rows[0]), rows)
held = [x for x in rows if x["split"] == "held_back"]
tune = [x for x in rows if x["split"] == "tune"]
r.check("the test set has 25 tuning and 15 held-back companies", len(tune) == 25 and len(held) == 15)
try:
    g.rows_for("check", rows, held[0]["id"])
    r.check("the check call refuses a held-back company", False)
except g.HeldBack:
    r.check("the check call refuses a held-back company", True)
r.check("the check call takes one tuning company", [x["id"] for x in g.rows_for("check", rows, tune[0]["id"])]
        == [tune[0]["id"]])
r.check("a tuning round sends the 25 and none held back",
        sorted(x["id"] for x in g.rows_for("tune", rows)) == sorted(x["id"] for x in tune))
r.check("the final run sends exactly the 15 held back",
        sorted(x["id"] for x in g.rows_for("final", rows)) == sorted(x["id"] for x in held))
for mode in ("check", "tune"):
    try:
        g.build_request(held[0], mode, PAGES, "S")
        r.check(f"a request for a held-back company is refused in a {mode} run", False)
    except g.HeldBack:
        r.check(f"a request for a held-back company is refused in a {mode} run", True)
try:
    g.build_request(tune[0], "final", PAGES, "S")
    r.check("the final run refuses a tuning company", False)
except g.HeldBack:
    r.check("the final run refuses a tuning company", True)
work = tmp / "work"


def order(mode, name, version, sha):
    try:
        g.check_run_order(mode, name, version, sha, work)
        return ""
    except g.HeldBack as err:
        return str(err)


r.check("the final run is refused before its prompt is scored on the 25",
        "hasn't been scored" in order("final", "final", "v1", "sha1"))
g.save_run({"run": "tune-1", "mode": "tune", "prompt_version": "v1", "prompt_sha256": "sha1", "results": {}}, work)
r.check("a prompt version changed after use is refused", "changed after" in order("tune", "tune-2", "v1", "sha-other"))
r.check("a tuning round can't switch prompt part-way", "start the next round" in order("tune", "tune-1", "v2", "sha2"))
r.check("the final run is refused when the prompt's tuning round stopped part-way (not finished)",
        "hasn't been scored on all 25" in order("final", "final", "v1", "sha1"))
g.save_run({"run": "tune-1", "mode": "tune", "prompt_version": "v1", "prompt_sha256": "sha1", "results": {},
            "finished": "2026-10-19T00:00:00"}, work)
r.check("the final run is allowed with a prompt scored on all 25 (a finished round)",
        order("final", "final", "v1", "sha1") == "")
g.save_run({"run": "final", "mode": "final", "prompt_version": "v1", "prompt_sha256": "sha1", "results": {}}, work)
r.check("a final run that stopped part-way may finish, with the same prompt", order("final", "final", "v1", "sha1") == "")
g.save_run({"run": "tune-2", "mode": "tune", "prompt_version": "v2", "prompt_sha256": "sha2", "results": {},
            "finished": "2026-10-19T00:00:00"}, work)
r.check("only one final run", "only one final run" in order("final", "final", "v2", "sha2"))
r.check("no check or tuning run once the final run exists",
        "final run exists" in order("tune", "tune-3", "v2", "sha2")
        and "final run exists" in order("check", "check-T02-v2", "v2", "sha2"))

print("Prompt files name no held-back company:")
STOP = {"coatings", "coating", "canada", "company", "limited", "chemical", "chemicals", "corp", "corporation",
        "group", "wood", "control", "corrosion", "paint", "paints", "john", "rust"}
prompts = sorted(g.PROMPTS.glob("classify-*.txt"))
r.check("there is at least one prompt file", bool(prompts))
for p in prompts:
    text = g.even(p.read_text(encoding="utf-8"))
    named = []
    for x in held:
        host = x["website"].split("//")[-1].split("/")[0].removeprefix("www.").split(".")[0]
        tokens = {w for w in g.even(g.business_name(x)).split() if len(w) >= 4 and w not in STOP}
        tokens.add(g.even(host).strip())
        named += [f"{x['id']}:{t}" for t in tokens if f" {t} " in text]
    r.check(f"{p.name}: no held-back company's name or domain", not named, str(named))

print("Scoring:")
srows = [{"id": "F1", "draft_verdict": "formulator", "draft_segment": "wood", "note": gemini_score.HARD_NOTE},
         {"id": "F2", "draft_verdict": "formulator", "draft_segment": "coil", "note": ""},
         {"id": "A1", "draft_verdict": "applicator", "draft_segment": "", "note": ""},
         {"id": "D1", "draft_verdict": "distributor", "draft_segment": "", "note": ""}]
res = {"F1": {"failure": "", "verdict": "formulator", "model_verdict": "formulator", "segment": "wood",
              "confidence": 0.9, "quote_found": True},
       "F2": g.failed("finish reason MAX_TOKENS"),
       "A1": {"failure": "", "verdict": "formulator", "model_verdict": "formulator", "segment": "coil",
              "confidence": 0.6, "quote_found": True},
       "D1": {"failure": "", "verdict": "distributor", "model_verdict": "distributor", "segment": "",
              "confidence": 0.8, "quote_found": True}}
s = gemini_score.scores(srows, res)
r.check("exact verdict: a failed reply counts as wrong (2 of 4)", s["right"] == 2 and s["n"] == 4, str(s))
r.check("formulator both ways: called 2, really 1; real 2, found 1; right on the split 2 of 4",
        (s["called"], s["found"], s["real"], s["sides"]) == (2, 1, 2, 2), str(s))
r.check("confusion table: the failed reply in its own column",
        s["confusion"]["formulator"] == {"formulator": 1, "applicator": 0, "distributor": 0, "other": 0, "unclear": 0,
                                         "failed": 1} and s["confusion"]["applicator"]["formulator"] == 1)
r.check("confidence levels: 0.5 gives 2 of 3, 0.7 gives 2 of 2, 0.9 gives 1 of 1",
        (s["levels"][0.5], s["levels"][0.7], s["levels"][0.9]) == ((2, 3), (2, 2), (1, 1)), str(s["levels"]))
r.check("quotes found 3 of 3; segment agrees 1 of 1", s["quotes"] == (3, 3) and s["segments"] == (1, 1))
s2 = gemini_score.scores([x for x in srows if gemini_score.HARD_NOTE not in x["note"]], res)
r.check("with the hard row set aside: 1 of 3", (s2["right"], s2["n"]) == (1, 3), str(s2))
r.check("a company with no result counts as failed",
        gemini_score.scores(srows, {})["confusion"]["applicator"]["failed"] == 1)
s3 = gemini_score.scores(srows, {"F1": res["F1"], "F2": res["F2"], "A1": g.failed("empty reply"),
                                 "D1": {**res["D1"], "verdict": "unclear", "model_verdict": "unclear"}})
r.check("formulator or not: a failed or unclear reply on a non-formulator isn't counted right (code review)",
        s3["sides"] == 1, str(s3["sides"]))
r.check("formulator or not: no replies at all give 0 right, not the non-formulator count",
        gemini_score.scores(srows, {})["sides"] == 0)

print("Runner: a company with no reply is retried on the next run, not saved as a result:")
import gemini_run  # noqa: E402

real_call, real_read_key, real_work, real_ledger = g.call, gemini_run.read_key, g.WORK, gemini_run.LEDGER
real_load_pages = g.load_pages
g.WORK, gemini_run.LEDGER = tmp / "runner", tmp / "runner" / "ledger.jsonl"
gemini_run.read_key = lambda *a: FAKE_KEY
g.load_pages = lambda row, pages_root=None: PAGES   # made-up pages: no saved page text needed
replies = [(0, None, 3, "timed out after 30 s"), (200, body_with(GOOD), 1, "")]
g.call = lambda body, **kw: replies.pop(0)
try:
    first = gemini_run.run("check", "check-T08-test", "v1", "T08")
    state = g.load_run("check-T08-test")
    r.check("no reply: the run stops, the company isn't in the results, and it's listed as no reply",
            first != 0 and "T08" not in state["results"] and "T08" in state["no_reply"] and "finished" not in state)
    second = gemini_run.run("check", "check-T08-test", "v1", "T08")
    state = g.load_run("check-T08-test")
    r.check("run again: the company is done, the no-reply note cleared, the run finished",
            second == 0 and "T08" in state["results"] and not state["no_reply"] and "finished" in state, str(state))
    r.check("nothing was written to the real run folder", not real_work.joinpath("runs", "check-T08-test.json").exists())
finally:
    g.call, gemini_run.read_key, g.WORK, gemini_run.LEDGER = real_call, real_read_key, real_work, real_ledger
    g.load_pages = real_load_pages
r.check("the report gives every score twice (in full, hard rows set aside)",
        sum(1 for line in gemini_score.report(srows, res) if line.startswith("## ")) == 2)

shutil.rmtree(tmp)
sys.exit(r.finish())
