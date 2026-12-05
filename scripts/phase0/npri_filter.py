"""Phase 0 step 2: NPRI facilities near a centre, by industry code. Prints counts only.

Usage:  .venv/bin/python scripts/phase0/npri_filter.py [radius_km]   (default 100)
Reads the newest NPRI geolocations file in data/phase0/npri/ and writes the facilities within the
radius of Toronto, in the target and near-miss industry codes, to
data/phase0/npri/<date>-npri-toronto-<radius>km.csv (git-ignored).

Centre point: Canadian Geographical Names Database (Natural Resources Canada), "Toronto", CITY,
official, id FEUZB: 43.7417, -79.3733 (read 14 Oct 2026). Contains information licensed under the
Open Government Licence – Canada.
"""

import csv
import io
import math
import sys
from collections import Counter
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
NPRI = ROOT / "data" / "phase0" / "npri"
CENTRE = ("Toronto, ON", 43.7417, -79.3733, "CGNDB FEUZB (NRCan), read 14 Oct 2026")

TARGET = {"325510": "paint and coatings", "325910": "printing ink", "325130": "dyes and pigments"}
# Near misses, counted (and kept) for the test set's applicators, distributors and "other" groups.
NEAR = {"332810": "coating, engraving, heat treating (applicators)", "325520": "adhesives",
        "325210": "resins and synthetic rubber", "325999": "other chemical products",
        "424690": "other chemical wholesale (distributors)", "424950": "paint wholesale (distributors)",
        "326198": "other plastic products"}

COLS = {"year": 0, "npri_id": 1, "company": 2, "facility": 3, "address1": 4, "address2": 5, "city": 6,
        "province": 7, "postal": 8, "lat": 11, "lon": 12, "naics": 14, "naics_title": 15, "cma": 25}


def km(lat1, lon1, lat2, lon2):
    r = 6371.0088
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def read_rows(path=None):
    """(file name, rows) from the newest geolocations file, or from path (Phase 2's source file builder)."""
    files = [path] if path else sorted(NPRI.glob("*-NPRI-INRP_GeolocationsGeolocalisation_1993-present.csv"))
    if not files:
        sys.exit("No NPRI geolocations file: run npri_pull.py geolocations first.")
    raw = files[-1].read_bytes()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("cp1252")
    rows = csv.reader(io.StringIO(text))
    header = next(rows)
    assert "NPRI ID" in header[COLS["npri_id"]] and "NAICS" in header[COLS["naics"]] \
        and "Latitude" in header[COLS["lat"]], "NPRI columns moved: check npri_pull.py's column list"
    good, short = [], 0
    for row in rows:
        if len(row) > max(COLS.values()):
            good.append({k: row[i].strip() for k, i in COLS.items()})
        elif any(cell.strip() for cell in row):
            short += 1
    if short:
        print(f"Set aside: {short} row(s) with too few columns to read.")
    return files[-1].name, good


def main(radius):
    name, rows = read_rows()
    _, clat, clon, source = CENTRE
    codes = {**TARGET, **NEAR}
    print(f"File: {name}: {len(rows):,} facilities. Centre: Toronto ({source}). Radius {radius} km.")
    no_point = Counter()
    kept = []
    for row in rows:
        code = row["naics"][:6]
        if code not in codes:
            continue
        try:
            lat, lon = float(row["lat"]), float(row["lon"])
        except ValueError:
            no_point[code] += 1
            continue
        dist = km(clat, clon, lat, lon)
        if dist <= radius:
            kept.append({**row, "naics": code, "distance_km": f"{dist:.1f}"})
    all_by_code = Counter(r["naics"][:6] for r in rows if r["naics"][:6] in codes)

    print("\nBy industry code (all Canada / with no map point / within the radius / of those, last report 2020 or later):")
    for code, label in codes.items():
        near = [r for r in kept if r["naics"] == code]
        recent = sum(1 for r in near if r["year"][:4].isdigit() and int(r["year"][:4]) >= 2020)
        tag = "target" if code in TARGET else "near miss"
        print(f"  {code} {label:52s} {tag:9s} {all_by_code[code]:5d} {no_point[code]:4d} {len(near):5d} {recent:5d}")

    target = [r for r in kept if r["naics"] in TARGET]
    years = Counter(r["year"][:4] for r in target)
    print("\nTarget codes within the radius, by year of last filed report:")
    for band, test in (("2023 or later", lambda y: y >= 2023), ("2020 to 2022", lambda y: 2020 <= y <= 2022),
                       ("2010 to 2019", lambda y: 2010 <= y <= 2019), ("before 2010", lambda y: y < 2010)):
        print(f"  {band:14s} {sum(n for y, n in years.items() if y.isdigit() and test(int(y))):4d}")
    companies = {r["company"].lower() for r in target}
    print(f"\nTarget facilities within the radius: {len(target)}, under {len(companies)} company names.")
    print(f"Postal code present: {sum(1 for r in target if r['postal'])} of {len(target)}; "
          f"map point present: all kept rows (rows without one can't be placed: {sum(no_point[c] for c in TARGET)} "
          f"target-code rows across Canada).")

    out = NPRI / f"{date.today().isoformat()}-npri-toronto-{radius}km.csv"
    with open(out, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(kept[0].keys()) if kept else list(COLS) + ["distance_km"])
        w.writeheader()
        w.writerows(sorted(kept, key=lambda r: (r["naics"] not in TARGET, r["naics"], float(r["distance_km"]))))
    print(f"\nWritten: {out.relative_to(ROOT)} ({len(kept)} rows, target and near-miss codes).")
    return 0


if __name__ == "__main__":
    sys.exit(main(int(sys.argv[1]) if len(sys.argv) > 1 else 100))
