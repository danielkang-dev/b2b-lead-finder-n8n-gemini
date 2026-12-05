"""Phase 0 step 9: the Gemini harness. Classifies a company from its own public pages (P14, P16, P17).

Library only; the command line is gemini_run.py. Nothing here prints page text, and the key is
only ever put in a request header (gemini_key.py reads it).

- Model pinned (MODEL, never a "latest" alias); price per million tokens from Google's pricing page.
- Request: the prompt file is the system instruction; the user part is the business name and the
  saved text of the pages read at step 6 (home, at most 1 about and 2 product pages, never people
  pages), each page capped at PAGE_WORDS_MAX words; a fixed reply shape (REPLY_SCHEMA); thinking level
  and output tokens fixed. Grounding with Google Search is never turned on (it keeps prompts 30 days).
- Reply check (P16): a malformed or empty reply is a failure, never a verdict.
- Quote check (P14): the quote must be on the page it cites, compared after evening out spaces, line
  breaks and capitals (site_check.even, the test set's own check), and be QUOTE_MIN_WORDS words or
  more; otherwise the verdict becomes "unclear". The model's own verdict is kept beside it.
- Spend ledger (data/phase0/gemini/ledger.jsonl): a hold is written before each try and the actual
  cost after it, the pattern of decision B. A try whose hold would take the total past STOP_USD is
  refused before anything is sent. A try with no reported usage counts at its full hold.
- Held-back guard: the 15 held-back companies are refused outside the one final run; once the
  final run exists, no more check or tuning runs.
"""

import hashlib
import json
import math
import os
import re
import time
from datetime import datetime
from pathlib import Path

import requests

from site_check import even, folder
from test_set import SEGMENTS, read as read_test_set

ROOT = Path(__file__).resolve().parents[2]
WORK = ROOT / "data" / "phase0" / "gemini"     # git-ignored: ledger, run results, raw replies
PROMPTS = ROOT / "prompts"                     # moved here from scripts/phase0/prompts (MVP session 1); n8n reads it too

API = "https://generativelanguage.googleapis.com/v1beta"
MODEL = "gemini-3.8-flash"          # stable; confirmed on the key with `gemini_run.py models` before any call
PRICE_IN_PER_M = 0.75               # US$ per million input tokens (text)
PRICE_OUT_PER_M = 3.75              # US$ per million output tokens, thinking included
PRICE_SOURCE = ("ai.google.dev/gemini-api/docs/pricing, last updated 16 Oct 2026, read 19 Oct 2026: "
                "paid tier, to 31 Dec 2026 (US$1.50 and US$7.50 from 1 Jan 2027)")
THINKING_LEVEL = "low"
MAX_OUTPUT_TOKENS = 4096            # a hard cut-off that includes thinking tokens (Google's thinking page)
STOP_USD = 1.80                     # the script's own stop, under Daniel's US$2.00 limit (M6)
CHARS_PER_TOKEN_HOLD = 3            # English runs about 4 characters a token; 3 over-counts on purpose
TIMEOUT = (10, 30)                  # connect, then wait for the reply (Phase 0 rule: 30 s on every call)
MAX_RETRIES = 2                     # only on time-outs, connection errors, 429 and 5xx
RETRY_WAITS_S = (2, 4)
RETRY_AFTER_CAP_S = 30
MIN_GAP_S = 2.0
PAGE_WORDS_MAX = 1500
QUOTE_MIN_WORDS = 5
TUNING_ROUNDS = 4

VERDICTS = ("formulator", "applicator", "distributor", "other", "unclear")
NO_SEGMENT = "none"
SEGMENT_CHOICES = tuple(sorted(SEGMENTS)) + (NO_SEGMENT,)
REPLY_FIELDS = ("verdict", "segment", "confidence", "quote", "page")
REPLY_SCHEMA = {
    "type": "object",
    "properties": {
        "verdict": {"type": "string", "enum": list(VERDICTS)},
        "segment": {"type": "string", "enum": list(SEGMENT_CHOICES)},
        "confidence": {"type": "number", "minimum": 0, "maximum": 1},
        "quote": {"type": "string"},
        "page": {"type": "string"},
    },
    "required": list(REPLY_FIELDS),
    "additionalProperties": False,
}
RETRYABLE = {429, 500, 502, 503, 504}

_last_call = [0.0]
_session = requests.Session()


class SpendStop(Exception):
    """The next try would take the ledger past STOP_USD. Nothing was sent."""


class HeldBack(Exception):
    """A held-back company was asked for outside the final run, or the run order was broken."""


class PermanentError(Exception):
    """Gemini refused the request in a way a retry won't fix (bad request, key, model): stop the run."""


class LedgerProblem(Exception):
    """The ledger can't be read as written: stop rather than guess the spend."""


# ---------- test set, pages, prompt ----------

def rows_for(mode, rows, company=None):
    """The test-set rows a run may send. mode: "check" (one tuning company), "tune" (the 25),
    "final" (the 15 held back). Refuses a held-back company outside "final"."""
    if mode == "check":
        row = next((r for r in rows if r["id"] == company), None)
        if row is None:
            raise HeldBack(f"{company}: not in the test set")
        guard(row, mode)
        return [row]
    if mode == "tune":
        return [r for r in rows if r["split"] == "tune"]
    if mode == "final":
        return [r for r in rows if r["split"] == "held_back"]
    raise HeldBack(f"unknown mode {mode!r}")


def guard(row, mode):
    """The held-back guard, checked again just before each request is built."""
    if row["split"] not in ("tune", "held_back"):
        raise HeldBack(f"{row['id']}: no split recorded")
    if row["split"] == "held_back" and mode != "final":
        raise HeldBack(f"{row['id']} is held back: only the one final run may send it")
    if row["split"] == "tune" and mode == "final":
        raise HeldBack(f"{row['id']} is a tuning company: the final run sends only the 15 held back")


def business_name(row):
    """The name as the source wrote it: the test set's own notes in brackets are dropped."""
    return re.sub(r"\s*\([^)]*\)\s*$", "", row["company"]).strip()


def load_pages(row, pages_root=None):
    """[(kind, address, text)] for the pages saved at step 6, each capped at PAGE_WORDS_MAX words.
    The address is where the page finally came from (after redirects); a page that landed on an
    address already sent (an about link that redirects home) isn't sent twice."""
    site = folder(row["website"]) if pages_root is None else pages_root / folder(row["website"]).name
    meta = json.loads((site / "meta.json").read_text(encoding="utf-8"))
    if not meta.get("readable"):
        raise ValueError(f"{row['id']}: site not readable at step 6 ({meta.get('why_not', '')})")
    out = []
    for page in meta["pages"]:
        if page.get("text_file") and all(page["final_url"] != address for _, address, _ in out):
            words = (site / page["text_file"]).read_text(encoding="utf-8").split()
            out.append((page["kind"], page["final_url"], " ".join(words[:PAGE_WORDS_MAX])))
    return out


def prompt_text(version, prompts=PROMPTS):
    path = prompts / f"classify-{version}.txt"
    text = path.read_text(encoding="utf-8")
    return text, hashlib.sha256(text.encode("utf-8")).hexdigest()


def user_text(row, pages):
    parts = [f"Business name (from public records): {business_name(row)}"]
    for n, (kind, address, text) in enumerate(pages, 1):
        parts.append(f"=== PAGE {n} ({kind}): {address}\n{text}")
    return "\n\n".join(parts)


def build_request(row, mode, pages, system_text):
    guard(row, mode)
    return {
        "systemInstruction": {"parts": [{"text": system_text}]},
        "contents": [{"role": "user", "parts": [{"text": user_text(row, pages)}]}],
        "generationConfig": {
            "responseMimeType": "application/json",
            "responseJsonSchema": REPLY_SCHEMA,
            "maxOutputTokens": MAX_OUTPUT_TOKENS,
            "thinkingConfig": {"thinkingLevel": THINKING_LEVEL, "includeThoughts": True},
        },
    }


def generate_url(model=MODEL):
    if model != MODEL:
        raise PermanentError(f"model {model!r} isn't the pinned model {MODEL!r}")
    return f"{API}/models/{model}:generateContent"


# ---------- reply check (P16) and quote check (P14) ----------

def failed(reason):
    return {"failure": reason, "verdict": None, "model_verdict": None, "segment": None,
            "confidence": None, "quote": None, "page": None, "quote_found": False, "quote_note": ""}


def check_reply(status, body, pages):
    """The reply as a result dict. "failure" is set (and verdict None) when the reply is malformed or
    empty: a failure is never a verdict. Otherwise the quote check may turn the verdict to "unclear"."""
    if status != 200:
        return failed(f"HTTP {status}")
    if not isinstance(body, dict):
        return failed("reply isn't a JSON object")
    block = (body.get("promptFeedback") or {}).get("blockReason")
    if block:
        return failed(f"prompt blocked ({block})")
    version = body.get("modelVersion") or ""
    if version and not version.startswith(MODEL):
        return failed(f"reply came from {version!r}, not the pinned {MODEL!r}")
    candidates = body.get("candidates")
    if not isinstance(candidates, list) or not candidates or not isinstance(candidates[0], dict):
        return failed("no candidates in the reply")
    finish = candidates[0].get("finishReason")
    if finish != "STOP":
        return failed(f"finish reason {finish}")
    parts = (candidates[0].get("content") or {}).get("parts") or []
    text = "".join(p.get("text", "") for p in parts if isinstance(p, dict) and not p.get("thought"))
    if not text.strip():
        return failed("empty reply")
    try:
        reply = json.loads(text)
    except ValueError:
        return failed("reply text isn't JSON")
    if not isinstance(reply, dict):
        return failed("reply isn't a JSON object")
    if set(reply) != set(REPLY_FIELDS):
        return failed(f"reply fields {sorted(reply)} aren't {sorted(REPLY_FIELDS)}")
    verdict, segment, confidence = reply["verdict"], reply["segment"], reply["confidence"]
    quote, page = reply["quote"], reply["page"]
    if verdict not in VERDICTS:
        return failed(f"verdict {verdict!r} not allowed")
    if verdict == "formulator" and segment not in SEGMENTS:
        return failed(f"formulator without a segment from the list ({segment!r})")
    if verdict != "formulator" and segment != NO_SEGMENT:
        return failed(f"segment {segment!r} given for a {verdict}")
    if isinstance(confidence, bool) or not isinstance(confidence, (int, float)) or not 0 <= confidence <= 1:
        return failed(f"confidence {confidence!r} isn't a number from 0 to 1")
    if not isinstance(quote, str) or not isinstance(page, str):
        return failed("quote or page isn't text")
    if verdict != "unclear" and not (quote.strip() and page.strip()):
        return failed("a verdict without its quote and page")
    found, note = quote_check(quote, page, pages)
    return {"failure": "", "verdict": verdict if found or verdict == "unclear" else "unclear",
            "model_verdict": verdict, "segment": segment if verdict == "formulator" else "",
            "confidence": float(confidence), "quote": quote, "page": page.strip(),
            "quote_found": found, "quote_note": note}


def quote_check(quote, page, pages):
    """(found, note). Found: the quote, evened out, is on the page it cites (as sent) and is
    QUOTE_MIN_WORDS words or more."""
    q = even(quote)
    if not quote.strip():
        return False, "no quote"
    if len(q.split()) < QUOTE_MIN_WORDS:
        return False, f"quote under {QUOTE_MIN_WORDS} words"
    cited = [text for _, address, text in pages if address == page.strip()]
    if not cited:
        return False, "cited page isn't one of the pages sent"
    if any(q in even(text) for text in cited):
        return True, ""
    if any(q in even(text) for _, _, text in pages):
        return False, "quote is on another page sent, not the one cited"
    return False, "quote not found on the pages sent"


# ---------- spend ledger ----------

def ledger_entries(path):
    if not path.exists():
        return []
    entries = []
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            entry = json.loads(line)
        except ValueError:
            raise LedgerProblem(f"{path.name} line {n} isn't JSON: fix it by hand, the spend can't be guessed")
        if entry.get("kind") not in ("hold", "actual") or not entry.get("call_id"):
            raise LedgerProblem(f"{path.name} line {n} isn't a hold or actual entry")
        entries.append(entry)
    return entries


def spent_usd(entries):
    """Each try counts at its actual cost once known, else at its full hold (a crash mid-call)."""
    holds = {e["call_id"]: float(e["hold_usd"]) for e in entries if e["kind"] == "hold"}
    actual = {e["call_id"]: float(e["cost_usd"]) for e in entries if e["kind"] == "actual"}
    return sum(actual.get(c, h) for c, h in holds.items()) + sum(v for c, v in actual.items() if c not in holds)


def _append(path, entry):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry) + "\n")
        f.flush()
        os.fsync(f.fileno())


def hold_usd(body):
    """Worst case for one try: the request over-counted at CHARS_PER_TOKEN_HOLD characters a token,
    plus every output token allowed (thinking included)."""
    tokens_in = math.ceil(len(json.dumps(body)) / CHARS_PER_TOKEN_HOLD)
    return round(tokens_in * PRICE_IN_PER_M / 1e6 + MAX_OUTPUT_TOKENS * PRICE_OUT_PER_M / 1e6, 6)


def cost_usd(usage):
    """Cost from the reply's usageMetadata, or None when it isn't there. Every prompt token at the full
    input price (cached tokens aren't discounted here) and thoughts added to the output: over, not under."""
    if not isinstance(usage, dict):
        return None
    prompt = usage.get("promptTokenCount")
    output = usage.get("candidatesTokenCount", 0)
    thoughts = usage.get("thoughtsTokenCount", 0)
    if not all(isinstance(v, int) and not isinstance(v, bool) and v >= 0 for v in (prompt, output, thoughts)):
        return None
    return round(prompt * PRICE_IN_PER_M / 1e6 + (output + thoughts) * PRICE_OUT_PER_M / 1e6, 6)


# ---------- the call ----------

def _post(url, key, body):
    """The real POST. The key goes in the x-goog-api-key header only."""
    gap = _last_call[0] + MIN_GAP_S - time.monotonic()
    if gap > 0:
        time.sleep(gap)
    _last_call[0] = time.monotonic()
    resp = _session.post(url, json=body, timeout=TIMEOUT,
                         headers={"x-goog-api-key": key, "Content-Type": "application/json"})
    return resp.status_code, resp.text, resp.headers.get("Retry-After", "")


def _error_message(text, key):
    try:
        message = json.loads(text)["error"]["message"]
    except (ValueError, KeyError, TypeError):
        message = text[:200]
    return str(message).replace(key, "[key]")[:300] if key else str(message)[:300]


def call(body, *, key, ledger, tag, post=_post, sleep=time.sleep):
    """One generateContent request, with up to MAX_RETRIES retries on time-outs, connection errors,
    429 and 5xx. Each try: spend checked, hold written, request sent, actual written.
    tag: {"run", "company", "prompt_version"} for the ledger.
    Returns (status, reply body or None, tries, error text). Raises SpendStop or PermanentError."""
    url = generate_url()
    status, reply, error = 0, None, ""
    for attempt in range(MAX_RETRIES + 1):
        hold = hold_usd(body)
        spent = spent_usd(ledger_entries(ledger))
        if spent + hold > STOP_USD + 1e-9:
            raise SpendStop(f"spent US${spent:.4f} by the ledger; this try could cost up to US${hold:.4f}, "
                            f"which would pass the US${STOP_USD:.2f} stop. Nothing sent.")
        call_id = f"{tag['run']}:{tag['company']}:{datetime.now().strftime('%Y%m%dT%H%M%S.%f')}:{attempt + 1}"
        _append(ledger, {"kind": "hold", "call_id": call_id, "time": datetime.now().isoformat(timespec="seconds"),
                         "model": MODEL, "try": attempt + 1, "hold_usd": hold, **tag})
        retry_after, usage = "", None
        try:
            status, text, retry_after = post(url, key, body)
            try:
                reply = json.loads(text)
            except ValueError:
                reply = None
            usage = reply.get("usageMetadata") if isinstance(reply, dict) else None
            error = "" if status == 200 else f"HTTP {status}: {_error_message(text, key)}"
        except requests.exceptions.Timeout:
            status, reply, error = 0, None, f"timed out after {TIMEOUT[1]} s"
        except requests.exceptions.RequestException as err:
            status, reply, error = 0, None, f"connection error: {type(err).__name__}"
        cost = cost_usd(usage)
        _append(ledger, {"kind": "actual", "call_id": call_id, "time": datetime.now().isoformat(timespec="seconds"),
                         "status": status, "usage": usage if isinstance(usage, dict) else None,
                         "cost_usd": hold if cost is None else cost, "cost_from": "hold" if cost is None else "usage"})
        if status == 200:
            return status, reply, attempt + 1, ""
        if status and status not in RETRYABLE:
            raise PermanentError(error)
        if attempt < MAX_RETRIES:
            wait = RETRY_WAITS_S[min(attempt, len(RETRY_WAITS_S) - 1)]
            if retry_after.strip().isdigit():
                wait = min(int(retry_after.strip()), RETRY_AFTER_CAP_S)
            sleep(wait)
    return status, reply, MAX_RETRIES + 1, error


def list_models(key, get=None):
    """Every model the key can see (free; no tokens). [(name, version, display name, input limit,
    output limit, methods, thinking)]. The key goes in the header only."""
    get = get or (lambda url: _session.get(url, timeout=TIMEOUT, headers={"x-goog-api-key": key}))
    models, token = [], ""
    for _ in range(20):
        url = f"{API}/models?pageSize=1000" + (f"&pageToken={token}" if token else "")
        resp = get(url)
        if resp.status_code != 200:
            raise PermanentError(f"listing models: HTTP {resp.status_code}: {_error_message(resp.text, key)}")
        data = resp.json()
        for m in data.get("models", []):
            models.append((m.get("name", ""), m.get("version", ""), m.get("displayName", ""),
                           m.get("inputTokenLimit"), m.get("outputTokenLimit"),
                           m.get("supportedGenerationMethods", []), m.get("thinking")))
        token = data.get("nextPageToken", "")
        if not token:
            return models
    raise PermanentError("listing models: more than 20 pages")


# ---------- runs ----------

# The folder is looked up at each call (work=None means WORK), so the offline tests can point it at
# a temp folder and never touch the real run files.

def run_path(name, work=None):
    return (work or WORK) / "runs" / f"{name}.json"


def load_run(name, work=None):
    path = run_path(name, work)
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def save_run(run, work=None):
    path = run_path(run["run"], work)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".partial")
    tmp.write_text(json.dumps(run, indent=1), encoding="utf-8")
    tmp.replace(path)


def all_runs(work=None):
    folder_ = (work or WORK) / "runs"
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(folder_.glob("*.json"))] if folder_.exists() else []


def check_run_order(mode, name, version, sha, work=None):
    """Refuses a run that breaks the order: a prompt version changed after use; any check or tuning
    run once the final run exists; a final run whose prompt wasn't scored on all 25 first (a finished
    tuning round); a second final run (a final run that stopped part-way may only finish its missing
    companies)."""
    runs = all_runs(work)
    for r in runs:
        if r["prompt_version"] == version and r["prompt_sha256"] != sha:
            raise HeldBack(f"prompt {version} changed after run {r['run']} used it: save the change as a new version")
    final = next((r for r in runs if r["mode"] == "final"), None)
    if mode in ("check", "tune") and final:
        raise HeldBack("the final run exists: no more check or tuning runs (the 15 would no longer be held back)")
    if mode == "final":
        if not any(r["mode"] == "tune" and r["prompt_sha256"] == sha and r.get("finished") for r in runs):
            raise HeldBack(f"prompt {version} hasn't been scored on all 25 yet (a finished tuning round): "
                           "the final run uses a tuned prompt")
        if final and (final["run"] != name or final["prompt_sha256"] != sha):
            raise HeldBack("a final run exists already: only one final run")
    if mode == "tune":
        existing = load_run(name, work)
        if existing and existing["prompt_sha256"] != sha:
            raise HeldBack(f"run {name} used prompt {existing['prompt_version']}: start the next round instead")
