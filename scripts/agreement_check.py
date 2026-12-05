"""MVP session 2 step 5: the tool's verdicts against Daniel's own screen (his call tracker copy). Prints counts only.

Usage:  .venv/bin/python scripts/agreement_check.py <search_id> [--tracker <file>]

Daniel's screen (10 Nov 2026): every company on his call tracker is his target, except rows whose Stage is in
NOT_TARGET_STAGES (empty: his Stage values are New, Info Sent, Customer, Reached and Sample Sent, and none
means "not a target"). The tool's target is a company the export routes to Leads (a formulator in a leads
segment). Tracker rows are matched to the search's companies by their call-list record id (the normalised
name, as scripts/sources/build_call_list.py writes it), which follows merges.

Each tracker company gets one category:
  both_target            Daniel and the tool both say target
  tool_says_not          Daniel's target; the tool's verdict routes it elsewhere (distributor, applicator,
                         other, unclear, powder coating, or "Needs review: evidence on another website",
                         open item 40, 11 Nov 2026)
  daniel_says_not        the tool says target; Daniel's Stage says not
  both_not               neither says target
  tool_no_verdict        the tool couldn't judge it (no website, unreadable, the cap, set aside)
  not_in_search          not among the search's companies (outside the area, or not placed)
and whether the public sources (NPRI or the ODB) found it too. Tool targets not on the tracker are new finds.

Writes, never overwriting, data/exports/<date>-search-<id>-agreement.csv (company names; git-ignored data/); a
second check the same day gets -2, -3 ...
The tracker copy is opened read-only and never changed.
"""

import argparse
import csv
import json
import sys
from collections import Counter
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "scripts" / "sources"))
sys.path.insert(0, str(ROOT / "scripts" / "phase0"))

import export_xlsx as ex  # noqa: E402
from build_call_list import read_tracker  # noqa: E402

NOT_TARGET_STAGES = set()  # Daniel, 10 Nov 2026: none of his Stage values means "not a target"
CATEGORIES = ["both_target", "tool_says_not", "daniel_says_not", "both_not", "tool_no_verdict", "not_in_search"]
COLUMNS = ["company", "tracker_stage", "category", "tool_tab", "tool_verdict", "tool_reason",
           "public_sources_found_it", "company_id"]


def compare(tracker, data, profile, not_target=NOT_TARGET_STAGES):
    """(rows, counts). tracker: read_tracker()'s companies. data: export_xlsx.fetch()'s. Company names only."""
    by_key = {}
    for c in data["companies"]:
        for s in c.get("sources") or []:
            if s["source"] == "call_list":
                by_key[s["record"]] = c
    rows, counts = [], Counter()
    for t in tracker:
        daniel = (t["stage"] or "") not in not_target
        c = by_key.get(t["key"])
        if c is None:
            cat, tab, verdict, reason, public, cid = "not_in_search", "", "", "", "", ""
        else:
            tab, reason = ex.route(c, profile)
            verdict = c.get("verdict") or ""
            public = "yes" if any(s["source"] in ("npri", "odb") for s in c.get("sources") or []) else "no"
            cid = c["company_id"]
            tool = tab == "leads"
            if not verdict:
                cat = "tool_no_verdict"
            elif daniel and tool:
                cat = "both_target"
            elif daniel:
                cat = "tool_says_not"
            elif tool:
                cat = "daniel_says_not"
            else:
                cat = "both_not"
        counts[cat] += 1
        if public == "yes":
            counts["public_sources_found_it"] += 1
        rows.append({"company": t["company"], "tracker_stage": t["stage"], "category": cat, "tool_tab": tab,
                     "tool_verdict": verdict, "tool_reason": reason, "public_sources_found_it": public,
                     "company_id": cid})
    matched = {id(c) for c in by_key.values()}
    new = [c for c in data["companies"] if id(c) not in matched and ex.route(c, profile)[0] == "leads"]
    counts["new_finds"] = len(new)
    for c in sorted(new, key=lambda c: (c["name"], c["company_id"])):
        rows.append({"company": c["name"], "tracker_stage": "", "category": "new_find", "tool_tab": "leads",
                     "tool_verdict": c.get("verdict") or "", "tool_reason": "",
                     "public_sources_found_it": "yes", "company_id": c["company_id"]})
    judged = counts["both_target"] + counts["tool_says_not"] + counts["daniel_says_not"] + counts["both_not"]
    counts["judged"] = judged
    counts["tracker_companies"] = len(tracker)
    return rows, counts


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("search_id", type=int)
    ap.add_argument("--tracker", type=Path)
    a = ap.parse_args(argv)
    tracker_path = a.tracker or sorted((ROOT / "data").glob("*-call-tracker.csv"))[-1]
    tracker, _ = read_tracker(tracker_path)
    try:
        data = ex.fetch(a.search_id)
    except (RuntimeError, ValueError) as e:
        print(f"Agreement check stopped: {e}")
        return 1
    profile = json.loads((ex.PROFILES / f"{data['search']['profile']}.json").read_text(encoding="utf-8"))
    try:
        (out,) = ex.next_free(lambda tag: (ex.EXPORTS / f"{date.today().isoformat()}-search-{a.search_id}{tag}-agreement.csv",))
    except FileExistsError as e:
        print(f"Agreement check stopped: {e}")
        return 1
    rows, counts = compare(tracker, data, profile)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.name + ".partial")
    with open(tmp, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=COLUMNS, lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
    tmp.rename(out)
    print(f"Search {a.search_id}, tracker copy {tracker_path.name}: {counts['tracker_companies']} companies.")
    for cat in CATEGORIES:
        print(f"  {cat}: {counts[cat]}")
    print(f"  public sources found it too: {counts['public_sources_found_it']}")
    print(f"  new finds (tool target, not on the tracker): {counts['new_finds']}")
    if counts["judged"]:
        print(f"Agreement where both judged: {counts['both_target'] + counts['both_not']} of {counts['judged']}.")
    print(f"Written: {out.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
