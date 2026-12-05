"""Phase 0 step 3: Open Database of Businesses rows near Toronto, by industry code. Counts only.

Usage:  .venv/bin/python scripts/phase0/odb_filter.py [radius_km]   (default 100)
Reads the newest ODB zip in data/phase0/odb/ and writes the matching rows, each with its original
source ("provider"), to data/phase0/odb/<date>-odb-toronto-<radius>km.csv (git-ignored).
A row matches on its industry code (derived_NAICS, else source_NAICS_primary). Rows with no
6-digit code are counted, and kept only if the business name names the trade (marked "name").

Adapted from Statistics Canada, Open Database of Businesses, version 1.0 (November 2023).
This does not constitute an endorsement by Statistics Canada of this product.
Rows are only matched to other sources where they already name the business, to remove
duplicates; the licence's "identify" clause is a gate 0 proper check (desk research, point 3).
"""

import csv
import io
import re
import sys
import zipfile
from collections import Counter
from datetime import date
from pathlib import Path

from npri_filter import CENTRE, NEAR, TARGET, km

ROOT = Path(__file__).resolve().parents[2]
ODB = ROOT / "data" / "phase0" / "odb"
NAME_HINT = re.compile(r"\b(coatings?|paints?|inks?|pigments?|colou?rants?|varnish|lacquers?|powder coat\w*)\b", re.I)
# Some sources (York Region) give only a 5-digit industry code (source_NAICS_primary) and a 2-digit
# derived_NAICS. These 5-digit codes are matched to our codes and marked "5-digit match" (Daniel,
# 14 Oct 2026). 32521 and 32599 also cover other 6-digit codes, so those matches are less exact.
FIVE = {"32551": "325510", "32591": "325910", "32513": "325130", "33281": "332810", "32552": "325520",
        "32521": "325210", "32599": "325999"}

# Rows with no map point are placed at their municipality's centre, marked "city centre, not exact"
# (Daniel, 14 Oct 2026). Canadian Geographical Names Database (NRCan), official names, read 14 Oct 2026:
# the CITY or TOWN entry, or for King the municipality entry (MUN2), since its other entry is a community.
CITY_POINTS = {
    "Vaughan": (43.85281, -79.5354, "CGNDB FCZRF"),
    "Markham": (43.87653, -79.2634, "CGNDB FDNFZ"),
    "Richmond Hill": (43.8747222, -79.4394444, "CGNDB FCKYR"),
    "Newmarket": (44.05794, -79.45835, "CGNDB FDGED"),
    "Aurora": (43.99763, -79.46988, "CGNDB FDJFO"),
    "Whitchurch-Stouffville": (44.0086111, -79.3175, "CGNDB FDOLC"),
    "Georgina": (44.280555, -79.324444, "CGNDB FBHBU"),
    "King": (43.97478, -79.59459, "CGNDB FBUQA"),
    "East Gwillimbury": (44.1391667, -79.4238889, "CGNDB FEEUC"),
}

KEEP = ["idx", "business_name", "derived_NAICS", "source_NAICS_primary", "NAICS_descr", "latitude", "longitude",
        "full_address", "postal_code", "city", "prov_terr", "total_no_employees", "status", "provider",
        "geo_source", "CSDNAME"]


def present(value):
    """StatCan marks a missing value as ".." (sometimes "."); blank, "NA" and York's "NOT AVAILABLE" too."""
    return (value or "").strip().upper() not in ("", "..", ".", "NA", "N/A", "NOT AVAILABLE")


def headcount(value):
    """(low, high) from "62", "62.0" or a band like "20 to 49"; None when missing or unreadable."""
    value = (value or "").strip()
    if m := re.fullmatch(r"(\d+)(?:\.0+)?", value):
        return int(m[1]), int(m[1])
    if m := re.fullmatch(r"(\d+)\s*(?:to|-+)\s*(\d+)", value):   # "20 to 49", "20-49", York's "20--49"
        return int(m[1]), int(m[2])
    return None


def code_of(row):
    """(code, how): a 6-digit code ("6-digit"), else one of FIVE ("5-digit match"), else ("", "")."""
    for col in ("derived_NAICS", "source_NAICS_primary"):
        digits = re.sub(r"\D", "", row.get(col, "") or "")
        if len(digits) >= 6:
            return digits[:6], "6-digit"
    for col in ("source_NAICS_primary", "derived_NAICS"):
        digits = re.sub(r"\D", "", row.get(col, "") or "")
        if len(digits) == 5 and digits in FIVE:
            return FIVE[digits], "5-digit match"
    return "", ""


def point_of(row):
    """(lat, lon, how): the row's own map point, else its municipality's centre, else None."""
    try:
        return float(row["latitude"]), float(row["longitude"]), "map point"
    except (TypeError, ValueError):
        pass
    city = (row.get("city") or "").strip().title()
    if city in CITY_POINTS:
        lat, lon, _ = CITY_POINTS[city]
        return lat, lon, "city centre, not exact"
    return None


def main(radius):
    path = sorted(ODB.glob("*-ODBus_2023.zip"))[-1]
    _, clat, clon, source = CENTRE
    codes = {**TARGET, **NEAR}
    with zipfile.ZipFile(path) as z, z.open("ODBus_v1/ODBus_v1.csv") as f:
        rows = list(csv.DictReader(io.TextIOWrapper(f, encoding="utf-8-sig", errors="replace", newline="")))
    on = [r for r in rows if (r["prov_terr"] or "").strip().upper() in ("ON", "ONTARIO")]
    print(f"File: {path.name}: {len(rows):,} businesses, {len(on):,} in Ontario. Centre: Toronto ({source}). "
          f"Radius {radius} km.")

    with_code = sum(1 for r in on if len(re.sub(r"\D", "", r["derived_NAICS"] or "")) >= 6
                    or len(re.sub(r"\D", "", r["source_NAICS_primary"] or "")) >= 6)
    with_five = sum(1 for r in on if code_of(r)[1] == "5-digit match")
    with_point = sum(1 for r in on if present(r["latitude"]) and present(r["longitude"]))
    by_city = sum(1 for r in on if point_of(r) and point_of(r)[2] != "map point")
    with_emp = sum(1 for r in on if present(r["total_no_employees"]))
    print(f"Ontario rows with a 6-digit industry code: {with_code:,}; matched by a 5-digit code: {with_five:,}; "
          f"with a map point: {with_point:,}; placed by city centre: {by_city:,}; with a headcount: {with_emp:,}")

    kept, no_point = [], Counter()
    for r in on:
        code, how = code_of(r)
        if code not in codes:
            code, how = ("name", "name") if not code and NAME_HINT.search(r["business_name"] or "") else ("", "")
        if not how:
            continue
        place = point_of(r)
        if not place:
            no_point[code] += 1
            continue
        dist = km(clat, clon, place[0], place[1])
        if dist <= radius:
            kept.append({**{k: (r.get(k) or "").strip() for k in KEEP}, "code": code, "match": how,
                         "location": place[2], "distance_km": f"{dist:.1f}"})

    print("\nBy industry code, within the radius (all / 6-digit / 5-digit match / placed by city centre / "
          "with a headcount), and Ontario rows that can't be placed:")
    for code, label in list(codes.items()) + [("name", "no usable code; name names the trade")]:
        near = [r for r in kept if r["code"] == code]
        six = sum(1 for r in near if r["match"] == "6-digit")
        five = sum(1 for r in near if r["match"] == "5-digit match")
        city = sum(1 for r in near if r["location"] != "map point")
        emp = sum(1 for r in near if present(r["total_no_employees"]))
        tag = "target" if code in TARGET else ("near miss" if code in NEAR else "name only")
        print(f"  {code:6s} {label:50s} {tag:9s} {len(near):5d} {six:5d} {five:5d} {city:5d} {emp:5d} {no_point[code]:6d}")

    target = [r for r in kept if r["code"] in TARGET]
    print(f"\nTarget-code rows within the radius: {len(target)}; by original source:")
    for prov, n in Counter(r["provider"] for r in target).most_common():
        print(f"  {n:4d}  {prov}")
    print("Target-code rows by status:", dict(Counter(r["status"] if present(r["status"]) else "(missing)"
                                                      for r in target)))
    bands = [headcount(r["total_no_employees"]) for r in target]
    known = [b for b in bands if b]
    print(f"Headcount on target rows: {len(known)} of {len(target)} "
          f"({sum(1 for b in known if b[0] == b[1])} exact, {sum(1 for b in known if b[0] != b[1])} as a band); "
          f"under 50: {sum(1 for lo, hi in known if hi < 50)}, 50 or more: {sum(1 for lo, hi in known if lo >= 50)}, "
          f"band spans 50: {sum(1 for lo, hi in known if lo < 50 <= hi)}")

    out = ODB / f"{date.today().isoformat()}-odb-toronto-{radius}km.csv"
    with open(out, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=KEEP + ["code", "match", "location", "distance_km"])
        w.writeheader()
        w.writerows(sorted(kept, key=lambda r: (r["code"] not in TARGET, r["code"], float(r["distance_km"]))))
    print(f"\nWritten: {out.relative_to(ROOT)} ({len(kept)} rows).")
    return 0


if __name__ == "__main__":
    sys.exit(main(int(sys.argv[1]) if len(sys.argv) > 1 else 100))
