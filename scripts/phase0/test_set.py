"""Phase 0 step 7: checks the labelled test set (P17) and draws the tuning / held-back split once.

Usage:  .venv/bin/python scripts/phase0/test_set.py [--confirmed-by TEXT] [--split]
  --confirmed-by: fills blank daniel_confirms cells with TEXT (only after all checks pass).
Reads phase0/2026-10-15-test-set.csv and the saved page text in data/phase0/pages/ (no fetching).
Checks: 40 rows with unique ids; groups 20 formulators, 8 applicators, 6 distributors, 6 other; verdicts
and segments from the allowed lists (a segment for formulators only); every website was read and is
readable; every quote is found on its page after evening out spaces, line breaks and capitals (the same
comparison the Gemini quote check uses, P14). Prints counts and problems only, never page text.

--split: draws the 25 / 15 split with a fixed seed, by group (formulators 12 / 8, applicators 5 / 3,
distributors 4 / 2, other 4 / 2), and writes it into the split column. Refuses if any row already has a
split (the split is drawn once and committed before Gemini sees anything), or if any label isn't confirmed.
"""

import csv
import json
import random
import sys
from collections import Counter
from pathlib import Path

from site_check import even, folder

ROOT = Path(__file__).resolve().parents[2]
TEST_SET = ROOT / "phase0" / "2026-10-15-test-set.csv"
SEED = 20261015
GROUPS = {"formulator": (20, 12), "applicator": (8, 5), "distributor": (6, 4), "other": (6, 4)}
VERDICTS = set(GROUPS)
SEGMENTS = {"industrial_oem", "coil", "wood", "protective_marine", "automotive_refinish", "printing_inks",
            "pigment_dispersions", "architectural", "powder_coating", "multiple", "not stated"}


def read():
    with open(TEST_SET, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        return reader.fieldnames, list(reader)


def check(rows):
    problems = []
    if len(rows) != 40:
        problems.append(f"{len(rows)} rows, not 40")
    if len({r["id"] for r in rows}) != len(rows):
        problems.append("ids aren't unique")
    counts = Counter(r["group"] for r in rows)
    for group, (n, _) in GROUPS.items():
        if counts[group] != n:
            problems.append(f"{group}: {counts[group]} rows, not {n}")
    for r in rows:
        rid = r["id"]
        if r["draft_verdict"] not in VERDICTS:
            problems.append(f"{rid}: verdict {r['draft_verdict']!r} not allowed")
        if r["draft_verdict"] == "formulator" and r["draft_segment"] not in SEGMENTS:
            problems.append(f"{rid}: formulator needs a segment from the list, has {r['draft_segment']!r}")
        if r["draft_verdict"] != "formulator" and r["draft_segment"]:
            problems.append(f"{rid}: only formulators get a segment")
        meta_path = folder(r["website"]) / "meta.json"
        if not meta_path.exists():
            problems.append(f"{rid}: website not read yet ({r['website']})")
            continue
        meta = json.loads(meta_path.read_text())
        if not meta["readable"]:
            problems.append(f"{rid}: website not readable ({meta['why_not']})")
        page = next((p for p in meta["pages"] if r["page"] in (p["final_url"], p["url"])), None)
        if not page or not page.get("text_file"):
            problems.append(f"{rid}: page isn't one of the pages read for this site")
            continue
        text = (meta_path.parent / page["text_file"]).read_text(encoding="utf-8")
        if not r["quote"].strip() or even(r["quote"]) not in even(text):
            problems.append(f"{rid}: quote not found on its page")
    return problems


def write(fields, rows):
    with open(TEST_SET, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)


def confirm(fields, rows, text):
    """Fills blank daniel_confirms cells with text (Daniel's confirmation, as he gave it)."""
    blank = [r for r in rows if not r["daniel_confirms"].strip()]
    for r in blank:
        r["daniel_confirms"] = text
    write(fields, rows)
    print(f"daniel_confirms filled on {len(blank)} row(s).")


def split(fields, rows):
    if any(r["split"] for r in rows):
        print("A split is already set: not drawn again.")
        return 1
    if any(not r["daniel_confirms"].strip() for r in rows):
        print("Not every label is confirmed by Daniel: split not drawn.")
        return 1
    rng = random.Random(SEED)
    for group, (_, n_tune) in GROUPS.items():
        ids = sorted(r["id"] for r in rows if r["group"] == group)
        rng.shuffle(ids)
        tune = set(ids[:n_tune])
        for r in rows:
            if r["group"] == group:
                r["split"] = "tune" if r["id"] in tune else "held_back"
    write(fields, rows)
    print(f"Split drawn with seed {SEED} and written.")
    return 0


def main(do_split, confirmed_by=""):
    fields, rows = read()
    problems = check(rows)
    for p in problems:
        print(f"  problem: {p}")
    print(f"{TEST_SET.name}: {len(rows)} rows; groups {dict(Counter(r['group'] for r in rows))}; "
          f"{'all checks passed' if not problems else f'{len(problems)} problem(s)'}.")
    if problems:
        return 1
    if confirmed_by:
        confirm(fields, rows, confirmed_by)
        fields, rows = read()
    print(f"Confirmed by Daniel: {sum(1 for r in rows if r['daniel_confirms'].strip())} of {len(rows)}.")
    if do_split:
        result = split(fields, rows)
        if result:
            return result
        fields, rows = read()
    if any(r["split"] for r in rows):
        print("Split by group (tune / held back):",
              {g: (sum(1 for r in rows if r["group"] == g and r["split"] == "tune"),
                   sum(1 for r in rows if r["group"] == g and r["split"] == "held_back")) for g in GROUPS})
    return 0


if __name__ == "__main__":
    by = sys.argv[sys.argv.index("--confirmed-by") + 1] if "--confirmed-by" in sys.argv else ""
    sys.exit(main("--split" in sys.argv, by))
