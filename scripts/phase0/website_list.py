"""Phase 0 step 6: the companies to find websites for, one line each, from the newest candidate list.

Usage:  .venv/bin/python scripts/phase0/website_list.py [role] [limit]
  role: "target code" (default), or a near-miss role such as "near miss: applicator code",
        "importer only", "name only" (as in the candidate list's role column).
Prints: company (as first found), other names, city, postal codes, sources, last NPRI year, headcount.
Companies are grouped by name without legal ending. Most recently active first (NPRI 2020+ or in the
ODB or importers database), then the rest.
"""

import csv
import sys
from collections import defaultdict
from pathlib import Path

from candidates import base_key

ROOT = Path(__file__).resolve().parents[2]


def main(role, limit):
    path = sorted((ROOT / "data" / "phase0" / "candidates").glob("*-candidates-toronto-100km.csv"))[-1]
    with open(path, newline="", encoding="utf-8") as f:
        rows = [r for r in csv.DictReader(f) if r["role"] == role]
    companies = defaultdict(list)
    for r in rows:
        companies[base_key(r["name"])].append(r)

    def recent(sites):
        return any(s["npri_last_year"] >= "2020" or "odb" in s["sources"] or "cid" in s["sources"] for s in sites)

    ordered = sorted(companies.items(), key=lambda kv: (not recent(kv[1]), kv[0]))
    print(f"{path.name}: role {role!r}: {len(rows)} sites, {len(companies)} companies "
          f"({sum(1 for _, s in ordered if recent(s))} recently active).")
    for i, (key, sites) in enumerate(ordered[:limit], 1):
        names = sorted({n for s in sites for n in s["names_as_found"].split(" | ")})
        print(f"{i:3d}. {sites[0]['name']}"
              + (f"  [also: {'; '.join(n for n in names if n != sites[0]['name'])}]" if len(names) > 1 else "")
              + f" | {sites[0]['city']} | {', '.join(sorted({s['postal'] for s in sites}))}"
              + f" | {'+'.join(sorted({s['sources'] for s in sites}))}"
              + f" | NPRI {max((s['npri_last_year'] for s in sites), default='') or '-'}"
              + f" | staff {next((s['headcount'] for s in sites if s['headcount']), '-')}"
              + (" | recent" if recent(sites) else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "target code", int(sys.argv[2]) if len(sys.argv) > 2 else 999))
