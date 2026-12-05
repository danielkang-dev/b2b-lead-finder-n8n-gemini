"""Phase 0 step 5: the candidate list. Merges the near-Toronto rows from NPRI, the Open Database of
Businesses (ODB) and the Canadian Importers Database (CID), matches duplicates, and counts what each
field covers. Prints counts only.

Usage:  .venv/bin/python scripts/phase0/candidates.py
Reads the newest *-toronto-100km.csv from data/phase0/npri/, odb/ and cid/ (written by the filter
scripts) and writes data/phase0/candidates/<date>-candidates-toronto-100km.csv (git-ignored).

Matching (review P12), on real records only, and only where a row already names the business:
  1. same name key and postal code ("name and postal code");
  2. same name key once legal endings are dropped (Inc, Ltd, Corp and the like), and same postal code
     ("name without legal ending and postal code").
  A name match at a different postal code is counted as a possible duplicate (a second site, a move, or
  a different firm) and not merged. Websites (P12's next rule) come in step 6.
The name key is the database's normalise_name(): lower case, each run of anything but letters and
digits made one space, trimmed (db/migrations/0001_initial.sql).

ODB rows keep their original municipal source and its licence. The ODB licence's "identify" clause is a
gate 0 proper check (desk research, point 3): ODB rows are only matched to remove duplicates.

Contains information licensed under the Open Government Licence – Canada.
Adapted from Statistics Canada, Open Database of Businesses, version 1.0 (November 2023).
This does not constitute an endorsement by Statistics Canada of this product.
"""

import csv
import io
import json
import re
import sys
import zipfile
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

from cid_filter import CACHE as CITY_CACHE, lookup
from npri_filter import NEAR, TARGET
from odb_filter import headcount, point_of, present

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data" / "phase0"
OUT = DATA / "candidates"

LEGAL = {"inc", "incorporated", "ltd", "limited", "ltee", "ltée", "lt", "e", "corp", "corporation", "co", "company",
         "llc", "ulc", "lp", "the"}
# ODB provider -> its dataset's licence, from ODBus_v1/ODBus_Sources.csv (checked by sources_check()).
ODB_LICENCE = {
    "City of Brampton": "CC BY 4.0",
    "City of Hamilton": "City of Hamilton Open Data Licence",
    "City of Kitchener": "Open Government Licence - The Corporation of the City of Kitchener",
    "City of Mississauga": "City of Mississauga terms of use (any lawful purpose; terms passed on)",
    "City of Toronto": "Open Government Licence - Toronto",
    "City of Welland": "Open Government Licence - City of Welland",
    "Regional Municipality of Durham": "Regional Municipality of Durham Open Data Licence",
    "Regional Municipality of Peel": "Peel: Statistics Canada Open Licence (Business Establishments) or "
                                     "Peel Open Data Licence (Caledon 2018)",
    "Regional Municipality of York": "Regional Municipality of York Open Data Licence",
}
ROLE = {**{c: "target code" for c in TARGET},
        "332810": "near miss: applicator code", "325520": "near miss: adhesives code",
        "325210": "near miss: resins code", "325999": "near miss: other chemicals code",
        "326198": "near miss: plastics code", "424690": "near miss: distributor code",
        "424950": "near miss: distributor code"}


def name_key(name):
    """The database's normalise_name(), in Python."""
    return re.sub(r"[\W_]+", " ", (name or "").lower()).strip()


def base_key(name):
    """name_key with legal endings (and a leading "the") dropped: "Acme Coatings Inc." -> "acme coatings"."""
    words = name_key(name).split()
    while words and words[-1] in LEGAL:
        words.pop()
    if words and words[0] == "the":
        words = words[1:]
    return " ".join(words)


def postal(value):
    """"A1A 1A1", or "" when it isn't a Canadian postal code."""
    v = re.sub(r"\s+", "", (value or "").upper())
    return f"{v[:3]} {v[3:]}" if re.fullmatch(r"[A-Z]\d[A-Z]\d[A-Z]\d", v) else ""


def newest(folder, pattern):
    files = sorted((DATA / folder).glob(pattern))
    if not files:
        sys.exit(f"No {pattern} in data/phase0/{folder}/: run that source's filter script first.")
    return files[-1]


def read_csv(path):
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def sources_check():
    """Every ODB provider in the rows has a licence here; the dataset list is printed from the zip."""
    zpath = newest("odb", "*-ODBus_2023.zip")
    with zipfile.ZipFile(zpath) as z, z.open("ODBus_v1/ODBus_Sources.csv") as f:
        rows = list(csv.reader(io.TextIOWrapper(f, encoding="utf-8-sig", errors="replace")))
    print("ODB source list, Ontario rows near Toronto (city: dataset; licence as listed):")
    for r in rows[1:]:
        if r and r[0].strip() == "ON" and re.search(r"Brampton|Hamilton|Kitchener|Mississauga|Toronto|Welland|"
                                                    r"Durham|Peel|Caledon|York|Ajax", r[1]):
            print(f"  {r[1]}: {r[2]}; {r[6].strip() or r[5].strip()[:90]}")


def load():
    sites = []
    for r in read_csv(newest("npri", "*-npri-toronto-100km.csv")):
        sites.append({"source": "npri", "source_id": r["npri_id"], "name": r["company"], "postal": postal(r["postal"]),
                      "city": r["city"], "lat": float(r["lat"]), "lon": float(r["lon"]), "location": "map point",
                      "distance_km": float(r["distance_km"]), "codes": {r["naics"]}, "groups": set(),
                      "headcount": None, "npri_year": r["year"][:4], "provider": "",
                      "licence": "Open Government Licence - Canada"})
    for r in read_csv(newest("odb", "*-odb-toronto-100km.csv")):
        place = point_of(r)
        sites.append({"source": "odb", "source_id": r["idx"], "name": r["business_name"],
                      "postal": postal(r["postal_code"]), "city": r["city"], "lat": place[0], "lon": place[1],
                      "location": r["location"], "distance_km": float(r["distance_km"]),
                      "codes": {r["code"]} if r["code"] != "name" else set(), "groups": set(),
                      "name_only": r["code"] == "name", "match": r["match"],
                      "headcount": headcount(r["total_no_employees"]) if present(r["total_no_employees"]) else None,
                      "npri_year": "", "provider": r["provider"], "licence": ODB_LICENCE.get(r["provider"], "")})
    cache = json.loads(CITY_CACHE.read_text())
    by_site = defaultdict(list)
    for r in read_csv(newest("cid", "*-cid-toronto-100km.csv")):
        by_site[(r["company"], postal(r["postal"]))].append(r)
    for (company, pc), rows in by_site.items():
        lat, lon, _ = lookup(rows[0]["city"], cache)
        sites.append({"source": "cid", "source_id": f"{company} | {pc}", "name": company, "postal": pc,
                      "city": rows[0]["city"], "lat": lat, "lon": lon, "location": "city centre, not exact",
                      "distance_km": float(rows[0]["distance_km"]), "codes": set(),
                      "groups": {r["group"] for r in rows}, "headcount": None, "npri_year": "", "provider": "",
                      "licence": "Open Government Licence - Canada"})
    missing = sorted({s["provider"] for s in sites if s["source"] == "odb" and not s["licence"]})
    if missing:
        sys.exit(f"ODB providers with no licence in ODB_LICENCE: {missing}: add them first.")
    return sites


def merge(sites):
    """Union-find over sites. Returns (groups as lists of site indexes, Counter of links by rule)."""
    parent = list(range(len(sites)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    links = Counter()
    for rule, key in (("name and postal code", lambda s: (name_key(s["name"]), s["postal"])),
                      ("name without legal ending and postal code", lambda s: (base_key(s["name"]), s["postal"]))):
        first = {}
        for i, s in enumerate(sites):
            k = key(s)
            if not k[0] or not k[1]:
                continue
            if k in first and find(first[k]) != find(i):
                parent[find(i)] = find(first[k])
                links[rule] += 1
            first.setdefault(k, i)
    groups = defaultdict(list)
    for i in range(len(sites)):
        groups[find(i)].append(i)
    return list(groups.values()), links


def role(members):
    codes = set().union(*(m["codes"] for m in members))
    if codes & set(TARGET):
        return "target code"
    roles = sorted({ROLE[c] for c in codes if c in ROLE})
    if roles:
        return "; ".join(roles)
    if any(m["groups"] for m in members):
        return "importer only"
    return "name only"


def main():
    sources_check()
    sites = load()
    print(f"\nSites read: {dict(Counter(s['source'] for s in sites))} "
          f"(CID: one per company and postal code). Postal code on {sum(1 for s in sites if s['postal'])} of {len(sites)}.")
    groups, links = merge(sites)
    print(f"Matches: {dict(links)}. Candidates after merging: {len(groups)}.")

    rows = []
    for g in groups:
        members = [sites[i] for i in g]
        srcs = sorted({m["source"] for m in members})
        best = min(members, key=lambda m: (m["location"] != "map point", ["npri", "odb", "cid"].index(m["source"])))
        bands = [m["headcount"] for m in members if m["headcount"]]
        rows.append({
            "name": best["name"], "names_as_found": " | ".join(sorted({m["name"] for m in members})),
            "postal": best["postal"], "city": best["city"], "lat": f"{best['lat']:.5f}", "lon": f"{best['lon']:.5f}",
            "location": best["location"], "distance_km": f"{best['distance_km']:.1f}",
            "role": role(members), "sources": "+".join(srcs),
            "industry_codes": " ".join(sorted(set().union(*(m["codes"] for m in members)))),
            "imports": " ".join(sorted(set().union(*(m["groups"] for m in members)))),
            "headcount": f"{bands[0][0]}-{bands[0][1]}" if bands else "",
            "under_50": ("yes" if bands[0][1] < 50 else "no" if bands[0][0] >= 50 else "band spans 50") if bands else "",
            "npri_last_year": max((m["npri_year"] for m in members if m["npri_year"]), default=""),
            "odb_provider": " | ".join(sorted({m["provider"] for m in members if m["provider"]})),
            "licences": " | ".join(sorted({m["licence"] for m in members})),
            "source_ids": " | ".join(f"{m['source']}:{m['source_id']}" for m in members),
            "base_key": base_key(best["name"]),
        })

    # Possible duplicates: the same name without legal ending at a different postal code (not merged).
    by_base = defaultdict(list)
    for r in rows:
        if r["base_key"]:
            by_base[r["base_key"]].append(r)
    possible = {k: v for k, v in by_base.items() if len(v) > 1}

    target = [r for r in rows if r["role"] == "target code"]
    print("\nCandidates by role (all / in more than one source):")
    for name, n in Counter(r["role"] for r in rows).most_common():
        print(f"  {n:4d} {sum(1 for r in rows if r['role'] == name and '+' in r['sources']):4d}  {name}")
    print("By source combination:", dict(Counter(r["sources"] for r in rows).most_common()))
    print("Target-code candidates by source combination:", dict(Counter(r["sources"] for r in target).most_common()))
    print(f"Possible duplicates (same name without legal ending, different postal code; not merged): "
          f"{len(possible)} names over {sum(len(v) for v in possible.values())} candidates, "
          f"{sum(1 for v in possible.values() if any(r['role'] == 'target code' for r in v))} of them with a target-code row")
    if "--show-possible" in sys.argv:
        for k, v in sorted(possible.items()):
            if any(r["role"] == "target code" for r in v):
                print(f"  {k}: " + "; ".join(f"{r['sources']} {r['postal']} {r['city']} ({r['role']}, "
                                             f"NPRI {r['npri_last_year'] or '-'})" for r in v))

    target_names = {r["base_key"] for r in target}
    print(f"Companies (same name without legal ending counted once): {len(by_base)} in all; "
          f"{len(target_names)} with at least one target-code site.")

    t = len(target)
    print(f"\nField coverage, {t} target-code candidates (P18):")
    print(f"  map point of its own: {sum(1 for r in target if r['location'] == 'map point')}; "
          f"city centre only: {sum(1 for r in target if r['location'] != 'map point')}")
    print(f"  postal code: {sum(1 for r in target if r['postal'])}")
    print(f"  headcount: {sum(1 for r in target if r['headcount'])} "
          f"(under 50: {sum(1 for r in target if r['under_50'] == 'yes')}, "
          f"50 or more: {sum(1 for r in target if r['under_50'] == 'no')}, "
          f"band spans 50: {sum(1 for r in target if r['under_50'] == 'band spans 50')})")
    print(f"  NPRI report 2020 or later: {sum(1 for r in target if r['npri_last_year'] >= '2020')}; "
          f"NPRI only before 2020: {sum(1 for r in target if r['npri_last_year'] and r['npri_last_year'] < '2020')}")
    print(f"  also an importer (CID): {sum(1 for r in target if r['imports'])}")
    print("  ownership (parent company) and revenue: no source has them (0); website: step 6")

    OUT.mkdir(parents=True, exist_ok=True)
    out = OUT / f"{date.today().isoformat()}-candidates-toronto-100km.csv"
    fields = [k for k in rows[0] if k != "base_key"]
    with open(out, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(sorted(rows, key=lambda r: (r["role"] != "target code", r["role"], float(r["distance_km"]))))
    print(f"\nWritten: {out.relative_to(ROOT)} ({len(rows)} candidates).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
