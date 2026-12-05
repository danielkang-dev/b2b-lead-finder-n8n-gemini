"""Phase 0 step 10: scores a Gemini run against Daniel's confirmed labels. No network.

Every score is given twice (Daniel, 15 Oct 2026): in full, and with the 6 rows noted "Hard: page
doesn't say it makes" set aside. The split is never redrawn.
- Exact verdict: right when the verdict (after the quote check) is the label. A failed reply,
  "unclear" and a missing result all count as wrong.
- Formulator or not (the split that decides spend later), both ways: of the companies called
  formulators, how many are; of the real formulators, how many were found. Its "right" count takes
  only real verdicts: failed, missing and "unclear" replies count as wrong here too.
- Per group, and a confusion table (label by verdict; failed and missing replies as "failed").
- Quotes: of the replies with a verdict other than the model's own "unclear", how many quotes were
  found on the page they cite.
- Confidence: accuracy at or above each level, with how many companies reach it.
- Segment: where both the label and the verdict are formulator, how often the segments agree.
"""

GROUPS = ("formulator", "applicator", "distributor", "other")
COLUMNS = ("formulator", "applicator", "distributor", "other", "unclear", "failed")
LEVELS = (0.5, 0.6, 0.7, 0.8, 0.9)
HARD_NOTE = "Hard: page doesn't say it makes"


def predicted(result):
    if not result or result.get("failure"):
        return "failed"
    return result["verdict"]


def scores(rows, results):
    """rows: the test-set rows of the run's companies; results: {id: result}."""
    s = {"n": len(rows), "missing": sum(1 for r in rows if r["id"] not in results),
         "confusion": {g: {c: 0 for c in COLUMNS} for g in GROUPS}}
    right = called = real = found = sides = 0
    for r in rows:
        label, guess = r["draft_verdict"], predicted(results.get(r["id"]))
        s["confusion"][label][guess] += 1
        right += guess == label
        called += guess == "formulator"
        real += label == "formulator"
        found += guess == "formulator" and label == "formulator"
        # Right on the split only with a real verdict: a failed, missing or "unclear" reply never counts as
        # a right "not formulator" (it says nothing about the company).
        sides += guess not in ("failed", "unclear") and (guess == "formulator") == (label == "formulator")
    s.update(right=right, called=called, real=real, found=found, sides=sides)
    s["groups"] = {g: (s["confusion"][g][g], sum(s["confusion"][g].values())) for g in GROUPS}
    answered = [results[r["id"]] for r in rows if predicted(results.get(r["id"])) != "failed"]
    quoted = [x for x in answered if x["model_verdict"] != "unclear"]
    s["quotes"] = (sum(1 for x in quoted if x["quote_found"]), len(quoted))
    s["levels"] = {}
    for level in LEVELS:
        at = [r for r in rows if predicted(results.get(r["id"])) != "failed"
              and results[r["id"]]["confidence"] >= level]
        s["levels"][level] = (sum(1 for r in at if results[r["id"]]["verdict"] == r["draft_verdict"]), len(at))
    both = [r for r in rows if r["draft_verdict"] == "formulator" and predicted(results.get(r["id"])) == "formulator"]
    s["segments"] = (sum(1 for r in both if results[r["id"]]["segment"] == r["draft_segment"]), len(both))
    return s


def _pct(a, b):
    return f"{a} of {b}" + (f" ({100 * a / b:.0f}%)" if b else "")


def report(rows, results):
    """Text lines: the scores in full, then with the hard rows set aside."""
    lines = []
    hard = [r for r in rows if HARD_NOTE in r["note"]]
    for title, subset in (("All companies", rows), (f"Hard rows set aside ({len(hard)})",
                                                    [r for r in rows if HARD_NOTE not in r["note"]])):
        s = scores(subset, results)
        lines += [f"## {title}: {s['n']} companies" + (f", {s['missing']} with no result" if s["missing"] else ""),
                  f"- Exact verdict: {_pct(s['right'], s['n'])}",
                  f"- Formulator or not: {_pct(s['sides'], s['n'])} right. Called formulator: {s['called']}, "
                  f"of which really formulators: {_pct(s['found'], s['called'])}. Real formulators: {s['real']}, "
                  f"found: {_pct(s['found'], s['real'])}",
                  "- Per group: " + "; ".join(f"{g} {_pct(*s['groups'][g])}" for g in GROUPS if s["groups"][g][1]),
                  f"- Quotes found on the cited page: {_pct(*s['quotes'])}",
                  "- At or above confidence: " + "; ".join(
                      f"{level:.1f}: {_pct(*s['levels'][level])} right" for level in LEVELS),
                  f"- Segment agrees (label and verdict both formulator): {_pct(*s['segments'])}",
                  "", "| Label \\ verdict | " + " | ".join(COLUMNS) + " |",
                  "|---|" + "---|" * len(COLUMNS)]
        lines += [f"| {g} | " + " | ".join(str(s["confusion"][g][c]) for c in COLUMNS) + " |"
                  for g in GROUPS if sum(s["confusion"][g].values())]
        lines.append("")
    return lines
