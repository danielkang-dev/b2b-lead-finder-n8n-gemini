"""Phase 0 step 4: Canadian Importers Database (2024) rows near Toronto, by product code. Counts only.

Usage:  .venv/bin/python scripts/phase0/cid_filter.py [radius_km]   (default 100)
Reads the files cid_pull.py downloaded into data/phase0/cid/ and writes the matching Ontario rows to
data/phase0/cid/<date>-cid-toronto-<radius>km.csv (git-ignored).

- Product codes (HS6) in four groups: pigments, resins, paints, inks (CODES below; each code's
  description is read from the file, and the run stops if a code isn't in it).
- Non-resident importers (a province that isn't a Canadian one) and customs brokers (BROKER below,
  on the company name) are counted and dropped. The list names companies only: no people.
- The file gives city, province and postal code, no street address. Each row is placed at its
  city's centre from the Canadian Geographical Names Database (marked "city centre, not exact").
  Lookups are cached in data/phase0/cid/city-points.json, so a re-run doesn't ask again.

Contains information licensed under the Open Government Licence – Canada.
"""

import csv
import json
import re
import sys
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path
from urllib.parse import quote

import web
from cid_pull import OUT as CID, read_rows
from npri_filter import CENTRE, km

ROOT = Path(__file__).resolve().parents[2]
GEONAMES = "https://geogratis.gc.ca/services/geoname/en/geonames.json?province=35&q="
CACHE = CID / "city-points.json"

CODES = {
    "pigments": ["320417", "320611", "320619", "320620", "320641", "320642", "320649", "321290",
                 "280300", "282110"],
    "resins": ["390690", "390730", "390750", "390791", "390799", "390920", "390950", "391000"],
    "paints": ["320810", "320820", "320890", "320910", "320990", "321000"],
    "inks": ["321511", "321519"],
}
GROUP = {code: group for group, codes in CODES.items() for code in codes}
PROVINCES = {"Ontario", "Quebec", "British Columbia", "Alberta", "Manitoba", "Saskatchewan", "Nova Scotia",
             "New Brunswick", "Newfoundland and Labrador", "Prince Edward Island", "Northwest Territories",
             "Yukon", "Nunavut"}
BROKER = re.compile(r"\b(customs|brokers?|brokerage|courier|freight|forwarders?|forwarding|logistics?)\b", re.I)
# Place types, best first: the city or town itself before a community of the same name.
RANK = ["CITY", "TOWN", "VILG", "MUN1", "MUN2", "UNP"]


def descriptions():
    rows = read_rows(sorted(CID.glob("*-cid-bdic-hs6description2024.xls"))[-1])
    next(rows)
    return {r[0].zfill(6): r[1] for r in rows if r and r[0]}


def importers():
    path = sorted(CID.glob("*-cid-bdic-majorimportersbyhs62024.xls"))[-1]
    rows = read_rows(path)
    header = next(rows)
    assert header[:6] == ["HS6-SH6", "COMPANY-ENTREPRISE", "CITY-VILLE", "PROVINCE_ENG", "PROVINCE_FRA",
                          "POSTAL_CODE-CODE_POSTAL"], f"importers columns moved: {header}"
    for r in rows:
        r = r + [""] * (7 - len(r))
        yield {"hs6": r[0].zfill(6), "company": r[1], "city": r[2], "province": r[3], "postal": r[5],
               "year": r[6]}


def place_name(city):
    """The file's place name as the Names Database writes it: stray punctuation and spaces removed,
    "St " and "Ste " with their dot ("St Catharines" -> "St. Catharines"). Found 15 Oct 2026."""
    name = re.sub(r"\s+", " ", city).strip(" ,.;")
    return re.sub(r"^(St|Ste)\.? ", r"\1. ", name)


def lookup(city, cache):
    """(lat, lon, note) for an Ontario place name, or None. note says which entry was used."""
    city = place_name(city)
    key = city.lower()
    if key not in cache:
        got = web.fetch(GEONAMES + quote(city.strip()), accept="application/json")
        if not got.ok:
            print(f"  lookup failed for {city!r}: {got.error or 'HTTP ' + str(got.status)} (not cached)")
            return None
        items = json.loads(got.text()).get("items", []) if got.text().lstrip().startswith("{") \
            else json.loads(got.text())
        cache[key] = [{"id": i["id"], "name": i["name"], "lat": i["latitude"], "lon": i["longitude"],
                       "type": (i.get("concise") or {}).get("code", "")}
                      for i in items if i.get("name", "").lower() == key
                      and (i.get("status") or {}).get("code") == "official"]
    found = cache[key]
    for kind in RANK:
        same = [i for i in found if i["type"] == kind]
        if same:
            _, clat, clon, _ = CENTRE
            best = min(same, key=lambda i: km(clat, clon, i["lat"], i["lon"]))
            note = f"CGNDB {best['id']} {kind}" + (f", one of {len(same)} of that name (nearest used)"
                                                  if len(same) > 1 else "")
            return best["lat"], best["lon"], note
    return None


def main(radius):
    desc = descriptions()
    missing = [c for c in GROUP if c not in desc]
    if missing:
        print(f"Codes not in the HS6 description file: {missing}: stopping.")
        return 1
    print("Product codes (HS6), from the 2024 description file:")
    for group, codes in CODES.items():
        for c in codes:
            print(f"  {group:8s} {c}  {desc[c][:110]}")

    rows = [r for r in importers() if r["hs6"] in GROUP]
    print(f"\nRows in these codes, all Canada: {len(rows):,} "
          f"({len({r['company'] for r in rows}):,} company names). Data year(s): {dict(Counter(r['year'] for r in rows))}")
    non_res = [r for r in rows if r["province"] not in PROVINCES]
    brokers = [r for r in rows if r["province"] in PROVINCES and BROKER.search(r["company"])]
    print(f"Dropped: non-resident importers {len(non_res):,} rows ({len({r['company'] for r in non_res}):,} names); "
          f"customs brokers and freight firms by name {len(brokers):,} rows ({len({r['company'] for r in brokers}):,} names)")
    on = [r for r in rows if r["province"] == "Ontario" and not BROKER.search(r["company"])]
    print(f"Ontario, after the drops: {len(on):,} rows, {len({r['company'] for r in on}):,} company names, "
          f"{len({place_name(r['city']).lower() for r in on})} place names; postal code on "
          f"{sum(1 for r in on if r['postal'])}")

    cache = json.loads(CACHE.read_text()) if CACHE.exists() else {}
    _, clat, clon, source = CENTRE
    kept, unplaced, notes = [], Counter(), Counter()
    try:
        for city in sorted({place_name(r["city"]) for r in on}, key=str.lower):
            lookup(city, cache)
    finally:
        CACHE.write_text(json.dumps(cache, indent=1, sort_keys=True))
    for r in on:
        place = lookup(r["city"], cache)
        if not place:
            unplaced[place_name(r["city"])] += 1
            continue
        dist = km(clat, clon, place[0], place[1])
        if "nearest used" in place[2]:
            notes["name matched more than one place"] += 1
        if dist <= radius:
            kept.append({**r, "group": GROUP[r["hs6"]], "location": "city centre, not exact",
                         "place": place[2], "distance_km": f"{dist:.1f}"})

    print(f"\nCentre: Toronto ({source}). Radius {radius} km. Rows that couldn't be placed: "
          f"{sum(unplaced.values())} (from {len(unplaced)} place names). Rows placed on a name that matched "
          f"more than one place (nearest used): {notes['name matched more than one place']}")
    if unplaced:
        print("  Not placed (place name: rows):", ", ".join(f"{c} {n}" for c, n in unplaced.most_common(25)))

    by_company = defaultdict(set)
    for r in kept:
        by_company[r["company"]].add(r["group"])
    print(f"\nWithin {radius} km: {len(kept)} rows, {len(by_company)} company names.")
    print("By group (rows / company names):")
    for group in CODES:
        g = [r for r in kept if r["group"] == group]
        print(f"  {group:8s} {len(g):5d} {len({r['company'] for r in g}):5d}")
    raw = lambda gs: bool(gs & {"pigments", "resins"})
    made = lambda gs: bool(gs & {"paints", "inks"})
    combos = Counter("raw materials and finished paint or ink" if raw(gs) and made(gs)
                     else "raw materials only" if raw(gs) else "finished paint or ink only"
                     for gs in by_company.values())
    print("Company names by what they import:", dict(combos))
    print(f"Company names importing both pigments and resins: "
          f"{sum(1 for gs in by_company.values() if {'pigments', 'resins'} <= gs)}")

    out = CID / f"{date.today().isoformat()}-cid-toronto-{radius}km.csv"
    with open(out, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["hs6", "group", "company", "city", "province", "postal", "year",
                                          "location", "place", "distance_km"])
        w.writeheader()
        w.writerows(sorted(kept, key=lambda r: (r["company"], r["hs6"])))
    print(f"\nWritten: {out.relative_to(ROOT)} ({len(kept)} rows).")
    return 0


if __name__ == "__main__":
    sys.exit(main(int(sys.argv[1]) if len(sys.argv) > 1 else 100))
