#!/usr/bin/env python3
"""Scores the re-score's reply (MVP session 1, was Phase 2 step 10). No network.

  python3 scripts/rescore_score.py data/rescore/<date>-reply.json

Reads the re-score route's reply and Daniel's confirmed labels (the test set),
and prints Phase 0's scores (scripts/phase0/gemini_score.py, unchanged): on the
15 held back, the formal score, and on all 40, each in full and with the hard
rows set aside.

The bar (Daniel, 20 Oct 2026): at least 12 of 15 held back right on formulator
or not, counted both ways. Read here as (confirmed by Daniel, 9 Nov 2026, as
gate 0's bar): in both counts (in full, and with the hard rows set aside),
formulator or not right, of those called formulators how many are, and of the
real formulators how many were found, each at least 80% (12 of 15). A miss on
any one stops the session for Daniel's decision. A bad AI reply, a refused hold
and a missing answer count as wrong.
"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts" / "phase0"))
import gemini_score as gs  # noqa: E402
from test_set import read as read_test_set  # noqa: E402

BAR = 0.8


def results_from(reply):
    """{test-set id: result} in Phase 0's shape. A segment comes back as a slug; the labels use 'not stated'."""
    out = {}
    for r in reply["results"]:
        failure = r.get("failure") or ("" if r.get("outcome") == "verdict" else r.get("outcome") or "no answer")
        segment = r.get("segment") or ""
        out[r["ref"]] = {"failure": failure, "verdict": r.get("verdict"), "model_verdict": r.get("model_verdict"),
                         "segment": "not stated" if segment == "not_stated" else segment,
                         "confidence": r.get("confidence"), "quote_found": r.get("quote_found") is True}
    return out


def passes(rows, results):
    hard = gs.HARD_NOTE
    lines, ok = [], True
    for title, subset in (("in full", rows), ("hard rows set aside", [r for r in rows if hard not in r["note"]])):
        s = gs.scores(subset, results)
        checks = (("formulator or not", s["sides"], s["n"]), ("called formulators that are", s["found"], s["called"]),
                  ("real formulators found", s["found"], s["real"]))
        for name, a, b in checks:
            good = b > 0 and a / b >= BAR
            ok = ok and good
            lines.append(f"- {title}: {name} {a} of {b}: {'meets' if good else 'BELOW'} the bar ({BAR:.0%})")
    return ok, lines


def main(path):
    reply = json.loads(Path(path).read_text(encoding="utf-8"))
    if not reply.get("ok"):
        sys.exit(f"the re-score didn't complete: {str(reply)[:300]}")
    _, rows = read_test_set()
    results = results_from(reply)
    held = [r for r in rows if r["split"] == "held_back"]
    print(f"# Re-score: search {reply['search_id']}, {len(results)} answers; counts {json.dumps(reply.get('counts'))}\n")
    print("# The 15 held back (the formal score)\n")
    print("\n".join(gs.report(held, results)))
    ok, lines = passes(held, results)
    print("## Against the bar\n")
    print("\n".join(lines))
    print(f"\n**{'PASS' if ok else 'MISS'}**: the held-back score {'meets' if ok else 'misses'} the bar.\n")
    print("# All 40\n")
    print("\n".join(gs.report(rows, results)))
    wrong = [(r["id"], r["company"], r["draft_verdict"], gs.predicted(results.get(r["id"])),
              (results.get(r["id"]) or {}).get("failure", "")) for r in rows
             if gs.predicted(results.get(r["id"])) != r["draft_verdict"]]
    print("# Wrong or failed\n")
    print("\n".join(f"- {i} {name}: label {label}, got {got}" + (f" ({why})" if why else "")
                    for i, name, label, got, why in wrong) or "- none")
    return 0 if ok else 1


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: python3 scripts/rescore_score.py data/rescore/<date>-reply.json")
    sys.exit(main(sys.argv[1]))
