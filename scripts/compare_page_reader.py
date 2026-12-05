"""Phase 2 step 8: the n8n page reader on Phase 0's 51 websites, compared with Phase 0's own reading (41 of 51
readable, 15 Oct 2026). Prints one line per site and the totals; never prints page text.

Usage:  .venv/bin/python scripts/compare_page_reader.py [--only <text>,<text>]
  --only: just the sites whose company name contains one of these (to re-read a few); nothing is written.
Reads phase0/2026-10-15-websites.csv (company, start_url, name_on_site) and Phase 0's results in
data/phase0/pages/<site>/meta.json. Sends each site, one at a time, to the test workflow's measure route
(POST http://localhost:5690/webhook/lead-gen-measure-read, localhost only), which reads it for real with the
read site sub-workflow: free public pages, nothing written, no spend. The name looked for is Phase 0's own
(name_on_site), so the two readings are compared like for like. Also reported: whether the business name as
the source writes it (the company column) would be found the n8n way, on the capped page text n8n sends back
(close to, not exactly, its full-text check).
Writes data/phase2/<date>-page-reader-comparison.json (git-ignored; no page text).
"""

import csv
import json
import re
import sys
import time
import urllib.error
import urllib.request
from collections import Counter
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "phase0"))
from site_check import DEFAULT as WEBSITES, folder  # noqa: E402

ROUTE = "http://localhost:5690/webhook/lead-gen-measure-read"
OUT = ROOT / "data" / "phase2"
TRAILING = {"inc", "incorporated", "ltd", "limited", "ltee", "ltée", "lt", "corp", "corporation", "co", "company",
            "llc", "ulc", "lp", "canada", "division", "e"}


def even(text):
    return " " + re.sub(r"[\W_]+", " ", str(text).lower()).strip() + " "


def name_parts(name):
    """The read site sub-workflow's name rule, in Python (workflows/read-site.json, nameParts)."""
    out = []
    for part in re.split(r"[,()/]", name):
        w = even(part).split()
        while w and w[-1] in TRAILING:
            w.pop()
        if w and w[0] == "the":
            w = w[1:]
        if len("".join(w)) >= 3:
            out.append(" ".join(w))
    return out


def read(url, name):
    body = json.dumps({"items": [{"url": url, "company_name": name}]}).encode("utf-8")
    req = urllib.request.Request(ROUTE, data=body, method="POST", headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=300) as resp:
            return json.loads(resp.read().decode("utf-8"))["items"][0]
    except (urllib.error.URLError, TimeoutError, ValueError, KeyError, IndexError) as err:
        return {"readable": False, "why_not": f"the measure route failed: {type(err).__name__}", "pages": [], "words": 0}


def main():
    if "data/" not in (ROOT / ".gitignore").read_text().splitlines():
        print("data/ isn't git-ignored: stopping.")
        return 1
    with open(WEBSITES, newline="", encoding="utf-8") as f:
        rows = [r for r in csv.DictReader(f) if r["start_url"].strip()]
    only = [o.strip().lower() for o in sys.argv[sys.argv.index("--only") + 1].split(",")] if "--only" in sys.argv else []
    if only:
        rows = [r for r in rows if any(o in r["company"].lower() for o in only)]
    print(f"{WEBSITES.name}: {len(rows)} sites, read one at a time through n8n.\n")
    results = []
    for row in rows:
        meta_path = folder(row["start_url"]) / "meta.json"
        before = json.loads(meta_path.read_text()) if meta_path.exists() else None
        started = time.monotonic()
        got = read(row["start_url"], row["name_on_site"])
        took = time.monotonic() - started
        home_about = [p.get("text", "") for p in got.get("pages", []) if p.get("kind") in ("home", "about")]
        business = any(f" {p} " in even(" ".join(home_about)) for p in name_parts(row["company"]))
        res = {"company": row["company"], "start_url": row["start_url"], "seconds": round(took, 1),
               "phase0": None if before is None else {"readable": before["readable"], "why_not": before["why_not"],
                                                     "words": before["words"],
                                                     "pages": [p["kind"] for p in before["pages"]]},
               "n8n": {"readable": got.get("readable"), "why_not": got.get("why_not"), "words": got.get("words"),
                       "pages": [p.get("kind") for p in got.get("pages", []) if p.get("text")],
                       "final_url": got.get("final_url"), "phones": len(got.get("phones", [])),
                       "business_name_found": business},
               }
        results.append(res)
        p0 = "?" if before is None else ("R" if before["readable"] else "-")
        nn = "R" if got.get("readable") else "-"
        print(f"  Phase 0 {p0}  n8n {nn}  {row['company'][:40]:40s} {got.get('words', 0):6d} words "
              f"{took:5.1f} s" + (f"  ({got.get('why_not')})" if got.get("why_not") else ""))

    n = len(results)
    p0 = sum(1 for x in results if x["phase0"] and x["phase0"]["readable"])
    nn = sum(1 for x in results if x["n8n"]["readable"])
    both = sum(1 for x in results if x["phase0"] and x["phase0"]["readable"] and x["n8n"]["readable"])
    print(f"\nReadable: Phase 0 {p0} of {n}; n8n {nn} of {n}; both {both}.")
    differ = [x for x in results if x["phase0"] and x["phase0"]["readable"] != x["n8n"]["readable"]]
    print(f"Readable in one and not the other: {len(differ)}")
    for x in differ:
        print(f"  {x['company'][:40]:40s} Phase 0 {'readable' if x['phase0']['readable'] else x['phase0']['why_not']}; "
              f"n8n {'readable' if x['n8n']['readable'] else x['n8n']['why_not']}")
    print("n8n not readable, by reason:", dict(Counter(re.sub(r"\d+ words", "N words", x["n8n"]["why_not"] or "")
                                                     for x in results if not x["n8n"]["readable"])))
    same_pages = sum(1 for x in results if x["phase0"] and x["phase0"]["readable"] and x["n8n"]["readable"]
                     and sorted(x["phase0"]["pages"]) == sorted(x["n8n"]["pages"]))
    print(f"Same kinds of pages read (both readable): {same_pages} of {both}")
    print(f"Readable in n8n with the business name (source spelling) found on home or about: "
          f"{sum(1 for x in results if x['n8n']['readable'] and x['n8n']['business_name_found'])} of {nn} "
          f"(on capped text; the finder relies on this check)")
    print(f"Home pages with exactly one phone number: {sum(1 for x in results if x['n8n']['phones'] == 1)} of {n}")
    if only:
        return 0
    OUT.mkdir(parents=True, exist_ok=True)
    out = OUT / f"{date.today().isoformat()}-page-reader-comparison.json"
    out.write_text(json.dumps(results, indent=1))
    print(f"\nWritten: {out.relative_to(ROOT)} (no page text).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
