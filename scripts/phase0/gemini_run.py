"""Phase 0 steps 9 and 10: the Gemini harness's command line.

Usage:  .venv/bin/python scripts/phase0/gemini_run.py <command>
  models                     list the models the key can see (free, no tokens); checks gemini.MODEL is one
  estimate                   no network: pages, words and tokens per company, and the step 10 plan's cost
  check <id> --prompt vN     one call on one tuning company (never a held-back one): key, model, reply shape
  tune <round> --prompt vN   a tuning round on the 25 (rounds 1 to 4). Run again, it finishes only the
                             companies it hasn't done
  final --prompt vN          the one final run on the 15 held back, with a prompt already scored on the 25
  score <run>                the scores for a run (no network)
  show <run> <id>            one company's result and the model's thought summary, for tuning (no network)
  list <run> [<run2>]        one line per company: verdict, segment, confidence, quote found, quote and
                             page; with a second run, only the companies whose verdict or segment differ
  spend                      the ledger's total (no network)
Only models, check, tune and final read the key or use the network. Run files, raw replies and the
ledger are in data/phase0/gemini/ (git-ignored). Prints verdicts and counts, never page text or the key.
"""

import json
import sys
from datetime import datetime

import gemini as g
from gemini_key import KeyProblem, read_key
from gemini_score import report

LEDGER = g.WORK / "ledger.jsonl"
CHECK_COMPANY = "T08"   # suggested for the single check call: a plain formulator page, in the tuning 25


def _stop(message, code=1):
    print(message)
    return code


def models():
    try:
        found = g.list_models(read_key())
    except (KeyProblem, g.PermanentError) as err:
        return _stop(f"Stopped: {err}")
    print(f"{len(found)} models on the key:")
    for name, version, display, limit_in, limit_out, methods, thinking in sorted(found):
        if "generateContent" in methods:
            print(f"  {name:45s} version {version or '-':12s} in {limit_in} out {limit_out} "
                  f"thinking {thinking} ({display})")
    pinned = [m for m in found if m[0] == f"models/{g.MODEL}"]
    print(f"\nPinned model {g.MODEL}: " + (f"on the key, version {pinned[0][1]}." if pinned else "NOT on the key."))
    return 0 if pinned else 1


def estimate(version="v1"):
    _, rows = g.read_test_set()
    system_text, _ = g.prompt_text(version)
    print(f"Prompt {version}; pages capped at {g.PAGE_WORDS_MAX} words; model {g.MODEL}, "
          f"US${g.PRICE_IN_PER_M} in and US${g.PRICE_OUT_PER_M} out per million tokens ({g.PRICE_SOURCE}).\n")
    per = {}
    quote_kept = 0
    for r in rows:
        pages = g.load_pages(r)
        mode = "final" if r["split"] == "held_back" else "tune"   # nothing is sent here
        chars = len(json.dumps(g.build_request(r, mode, pages, system_text)))
        label_page = next((t for _, a, t in pages if a == r["page"]), None)
        if label_page is None:
            label_page = next((t for k, a, t in pages if a.rstrip("/") == r["page"].rstrip("/")), "")
        kept = g.even(r["quote"]) in g.even(label_page)
        quote_kept += kept
        per[r["id"]] = (chars, r["split"])
        print(f"  {r['id']} {r['split']:9s} pages {len(pages)} words {sum(len(t.split()) for _, _, t in pages):5d} "
              f"request {chars:6d} chars (about {chars // 4} tokens)" + ("" if kept else "  label quote cut off by the cap"))
    tune = [c for c, s in per.values() if s == "tune"]
    final = [c for c, s in per.values() if s == "held_back"]
    calls = {"check": [per[CHECK_COMPANY][0]], "tune": tune * g.TUNING_ROUNDS, "final": final}
    print(f"\nLabelled quotes still inside the text sent: {quote_kept} of {len(rows)}.")
    print(f"Plan: {sum(len(v) for v in calls.values())} calls (1 check, {g.TUNING_ROUNDS} rounds x 25, 1 x 15).")
    for out_tokens, label in ((500, "expected, low thinking (500 output tokens a call)"),
                              (1500, "high side (1,500 output tokens a call)"),
                              (g.MAX_OUTPUT_TOKENS, f"worst case (every call at {g.MAX_OUTPUT_TOKENS} output tokens)")):
        divisor = g.CHARS_PER_TOKEN_HOLD if out_tokens == g.MAX_OUTPUT_TOKENS else 4
        total = sum(c / divisor * g.PRICE_IN_PER_M / 1e6 + out_tokens * g.PRICE_OUT_PER_M / 1e6
                    for v in calls.values() for c in v)
        print(f"  {label}: US${total:.2f}")
    return 0


def run(mode, name, version, company=None):
    _, rows = g.read_test_set()
    try:
        targets = g.rows_for(mode, rows, company)
        system_text, sha = g.prompt_text(version)
        g.check_run_order(mode, name, version, sha)
    except (g.HeldBack, FileNotFoundError) as err:
        return _stop(f"Refused, nothing sent: {err}")
    try:
        spent_before = g.spent_usd(g.ledger_entries(LEDGER))
        key = read_key()
    except (KeyProblem, g.LedgerProblem) as err:
        return _stop(f"Stopped, nothing sent: {err}")
    state = g.load_run(name) or {"run": name, "mode": mode, "prompt_version": version, "prompt_sha256": sha,
                                 "model": g.MODEL, "thinking_level": g.THINKING_LEVEL,
                                 "page_words_max": g.PAGE_WORDS_MAX, "started": datetime.now().isoformat(timespec="seconds"),
                                 "results": {}}
    todo = [r for r in targets if r["id"] not in state["results"]]
    print(f"Run {name}: {mode}, prompt {version}, model {g.MODEL}, thinking {g.THINKING_LEVEL}; "
          f"{len(todo)} to do of {len(targets)}. Spent before: US${spent_before:.4f}.")
    in_a_row = 0
    for r in todo:
        pages = g.load_pages(r)
        body = g.build_request(r, mode, pages, system_text)
        before = g.spent_usd(g.ledger_entries(LEDGER))
        tag = {"run": name, "company": r["id"], "prompt_version": version}
        try:
            status, reply, tries, error = g.call(body, key=key, ledger=LEDGER, tag=tag)
        except (g.SpendStop, g.LedgerProblem) as err:
            g.save_run(state)
            return _stop(f"Spend stop: {err}", 2)
        except g.PermanentError as err:
            g.save_run(state)
            return _stop(f"Stopped at {r['id']}: {err}")
        if error:   # no reply at all (service trouble): not a result, so running the command again retries it
            state.setdefault("no_reply", {})[r["id"]] = error
            g.save_run(state)
            print(f"  {r['id']} no reply: {error}  tries {tries}")
            in_a_row += 1
            if in_a_row >= 3:
                return _stop("Stopped: 3 companies in a row got no reply (service trouble). Run the same command "
                             "again later: it finishes only the companies not done.")
            continue
        in_a_row = 0
        state.get("no_reply", {}).pop(r["id"], None)
        result = g.check_reply(status, reply, pages)
        result.update(tries=tries, cost_usd=round(g.spent_usd(g.ledger_entries(LEDGER)) - before, 6),
                      model_version=(reply or {}).get("modelVersion", "") if isinstance(reply, dict) else "",
                      usage=(reply or {}).get("usageMetadata") if isinstance(reply, dict) else None)
        raw = g.WORK / "replies" / name / f"{r['id']}.json"
        raw.parent.mkdir(parents=True, exist_ok=True)
        raw.write_text(json.dumps({"status": status, "error": error, "tries": tries,
                                   "pages": [(k, a, len(t.split())) for k, a, t in pages], "reply": reply},
                                  indent=1), encoding="utf-8")
        state["results"][r["id"]] = result
        g.save_run(state)
        shown = result["failure"] or (f"{result['verdict']}" + (f" ({result['model_verdict']} before the quote check: "
                                       f"{result['quote_note']})" if result["verdict"] != result["model_verdict"] else ""))
        label = "" if mode == "final" else f"  label {r['draft_verdict']}"
        print(f"  {r['id']} {shown}{label}  conf {result['confidence']}  US${result['cost_usd']:.4f}  tries {tries}")
    if state.get("no_reply"):
        g.save_run(state)
        return _stop(f"{len(state['no_reply'])} companies got no reply: run the same command again to finish them.")
    state["finished"] = datetime.now().isoformat(timespec="seconds")
    g.save_run(state)
    print(f"Done. Spent so far by the ledger: US${g.spent_usd(g.ledger_entries(LEDGER)):.4f} "
          f"(stop at US${g.STOP_USD:.2f}).")
    return 0


def score(name):
    state = g.load_run(name)
    if not state:
        return _stop(f"No run {name}.")
    _, rows = g.read_test_set()
    ids = set(r["id"] for r in g.rows_for(state["mode"], rows, next(iter(state["results"]), None)
                                                 if state["mode"] == "check" else None))
    print(f"# Run {name}: {state['mode']}, prompt {state['prompt_version']}, model {state['model']}, "
          f"thinking {state['thinking_level']}\n")
    print("\n".join(report([r for r in rows if r["id"] in ids], state["results"])))
    cost = sum(x.get("cost_usd", 0) for x in state["results"].values())
    versions = sorted({x.get("model_version", "") for x in state["results"].values()})
    print(f"Cost of this run by the ledger: US${cost:.4f}; model versions in the replies: {versions}")
    return 0


def show(name, company):
    state = g.load_run(name)
    if not state or company not in state["results"]:
        return _stop(f"No result for {company} in run {name}.")
    print(json.dumps(state["results"][company], indent=1))
    raw = json.loads((g.WORK / "replies" / name / f"{company}.json").read_text(encoding="utf-8"))
    parts = ((((raw.get("reply") or {}).get("candidates") or [{}])[0].get("content") or {}).get("parts") or [])
    for p in parts:
        if p.get("thought"):
            print("\nThought summary:\n" + p.get("text", ""))
    return 0


def listing(name, other=None):
    runs = [g.load_run(n) for n in (name, other) if n]
    if not all(runs):
        return _stop("No such run.")
    first = runs[0]["results"]
    if other:
        second = runs[1]["results"]
        diff = [c for c in first if c in second and (first[c]["verdict"], first[c]["segment"])
                != (second[c]["verdict"], second[c]["segment"])]
        print(f"{len(diff)} of {len(set(first) & set(second))} companies differ between {name} and {other}:")
        for c in diff:
            print(f"  {c}: {first[c]['verdict']} {first[c]['segment'] or '-'} | {second[c]['verdict']} "
                  f"{second[c]['segment'] or '-'}")
        return 0
    for c, x in first.items():
        print(f"{c} {x['verdict'] or 'FAILED'} {x['segment'] or '-'} conf {x['confidence']} "
              f"found {x['quote_found']} | {(x['quote'] or x['failure'])[:150]} | {x['page'] or ''}")
    return 0


def spend():
    total = g.spent_usd(g.ledger_entries(LEDGER))
    print(f"Spent by the ledger: US${total:.4f} of the US${g.STOP_USD:.2f} stop (Daniel's limit US$2.00).")
    return 0


def main(args):
    prompt = args[args.index("--prompt") + 1] if "--prompt" in args else None
    words = [a for i, a in enumerate(args) if not a.startswith("--") and (i == 0 or args[i - 1] != "--prompt")]
    cmd = words[0] if words else ""
    if cmd == "models":
        return models()
    if cmd == "estimate":
        return estimate(prompt or "v1")
    if cmd == "check" and len(words) == 2 and prompt:
        return run("check", f"check-{words[1]}-{prompt}", prompt, words[1])
    if cmd == "tune" and len(words) == 2 and prompt and words[1].isdigit() and 1 <= int(words[1]) <= g.TUNING_ROUNDS:
        return run("tune", f"tune-{words[1]}", prompt)
    if cmd == "final" and prompt:
        return run("final", "final", prompt)
    if cmd == "score" and len(words) == 2:
        return score(words[1])
    if cmd == "show" and len(words) == 3:
        return show(words[1], words[2])
    if cmd == "list" and len(words) in (2, 3):
        return listing(*words[1:])
    if cmd == "spend":
        return spend()
    return _stop(__doc__)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
