"""Phase 2 step 6: the discover stage's source file. Prints counts only.

Builds data/sources/<date>-ontario-sources.csv from the Phase 0 downloads: every Ontario facility or business
in the three target industry codes, one row per source record, each with a map point. n8n reads the newest
file (mounted read-only at /data/sources) and picks the rows in each search's area and segments.

Usage:  .venv/bin/python scripts/sources/build_source_file.py
Options (the offline tests use them):
  --npri <file>    NPRI geolocations CSV (default: the newest in data/phase0/npri/)
  --odb <file>     Open Database of Businesses zip (default: the newest in data/phase0/odb/)
  --out <folder>   where the file goes (default: data/sources/)
  --places <file>  place-point cache (default: data/sources/place-points.json, first filled from Phase 0's)
  --date <date>    the date in the file name (default: today)
  --offline        never look a place up on the web; a place not in the cache can't be placed

Rules (Phase 2 plan and gate 0, 20 Oct 2026):
  - NPRI: Ontario facilities in NAICS 325510, 325910 or 325130, at their own map point ("exact").
  - ODB: Ontario businesses whose 6-digit code is one of the three; 5-digit matches stay out of v1 (open
    item 27). Each at its own map point, else its municipality's centre from the Canadian Geographical Names
    Database ("city_centre", not exact), else left out and counted. A place name that matches more than one
    place of the same kind isn't guessed: left out and counted.
  - The importers database isn't used: importer-only companies are left out of Phase 2.
  - No contact columns: no name of a person is read into the file.
  - Each row keeps its source, the source's record id, the name and address as the source wrote them, its
    industry code, its headcount (ODB: one number or a band, as given), and in source_detail where it came
    from (NPRI: the facility and its last report year; ODB: the original municipal source and its licence).
    Postal codes, provinces and the rest are normalised by n8n, not here.
  - Never overwrites a file. The attribution lines head the file, each starting with "#".

Contains information licensed under the Open Government Licence – Canada.
Adapted from Statistics Canada, Open Database of Businesses, version 1.0 (November 2023).
This does not constitute an endorsement by Statistics Canada of this product.
"""

import argparse
import csv
import io
import json
import re
import sys
import zipfile
from collections import Counter
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "phase0"))

from candidates import ODB_LICENCE  # noqa: E402
from cid_filter import CACHE as PHASE0_PLACES, lookup, place_name  # noqa: E402
from npri_filter import TARGET, read_rows as read_npri  # noqa: E402
from odb_filter import headcount, present  # noqa: E402

DATA = ROOT / "data"
NPRI_URL = "https://open.canada.ca/data/en/dataset/40e01423-7728-429c-ac9d-2954385ccdfb"
ODB_URL = "https://www150.statcan.gc.ca/n1/pub/21-26-0003/212600032023001-eng.htm"
COLUMNS = ["source", "source_record_id", "name", "street", "city", "province", "postal_code", "country",
           "latitude", "longitude", "location_quality", "location_note", "industry_code",
           "employees_low", "employees_high", "source_detail", "source_url"]
ATTRIBUTION = [
    "Contains information licensed under the Open Government Licence – Canada.",
    "Adapted from Statistics Canada, Open Database of Businesses, version 1.0 (November 2023). "
    "This does not constitute an endorsement by Statistics Canada of this product.",
]
ONTARIO = {"on", "ont", "ontario"}


def newest(folder, pattern):
    files = sorted(folder.glob(pattern))
    if not files:
        sys.exit(f"No {pattern} in {folder.relative_to(ROOT)}/: run that source's Phase 0 pull script first.")
    return files[-1]


def six_digit(row):
    """The row's 6-digit industry code (derived_NAICS, else source_NAICS_primary), or ""."""
    for col in ("derived_NAICS", "source_NAICS_primary"):
        digits = re.sub(r"\D", "", row.get(col) or "")
        if len(digits) >= 6:
            return digits[:6]
    return ""


def npri_rows(path, counts):
    _, rows = read_npri(path)
    for r in rows:
        counts["npri: read"] += 1
        if r["province"].strip().lower() not in ONTARIO:
            continue
        code = r["naics"][:6]
        if code not in TARGET:
            continue
        counts["npri: Ontario, target code"] += 1
        if not r["company"].strip():
            counts["npri: left out, no company name"] += 1
            continue
        try:
            lat, lon = float(r["lat"]), float(r["lon"])
        except ValueError:
            counts["npri: left out, no map point"] += 1
            continue
        street = ", ".join(p for p in (r["address1"].strip(), r["address2"].strip()) if p)
        detail = f"NPRI facility {r['facility'].strip() or '(not named)'}, last report {r['year'][:4] or 'not given'}"
        yield {"source": "npri", "source_record_id": r["npri_id"], "name": r["company"].strip(), "street": street,
               "city": r["city"].strip(), "province": r["province"].strip(), "postal_code": r["postal"].strip(),
               "country": "CA", "latitude": f"{lat:.6f}", "longitude": f"{lon:.6f}", "location_quality": "exact",
               "location_note": "NPRI map point", "industry_code": code, "employees_low": "",
               "employees_high": "", "source_detail": detail + "; Open Government Licence - Canada",
               "source_url": NPRI_URL}


def odb_rows(path, places, offline, counts):
    with zipfile.ZipFile(path) as z, z.open("ODBus_v1/ODBus_v1.csv") as f:
        rows = list(csv.DictReader(io.TextIOWrapper(f, encoding="utf-8-sig", errors="replace", newline="")))
    for r in rows:
        counts["odb: read"] += 1
        if (r.get("prov_terr") or "").strip().lower() not in ONTARIO:
            continue
        code = six_digit(r)
        if code not in TARGET:
            continue
        counts["odb: Ontario, target code (6-digit)"] += 1
        if not present(r.get("business_name")):
            counts["odb: left out, no business name"] += 1
            continue
        provider = (r.get("provider") or "").strip()
        if provider not in ODB_LICENCE:
            sys.exit(f"ODB provider {provider!r} has no licence in candidates.ODB_LICENCE: add it first.")
        city = (r.get("city") or "").strip() or (r.get("CSDNAME") or "").strip()
        try:
            lat, lon = float(r["latitude"]), float(r["longitude"])
            quality, note = "exact", "ODB map point" + (f" ({r['geo_source'].strip()})" if present(r.get("geo_source")) else "")
        except (TypeError, ValueError):
            place = place_point(city, places, offline, counts)
            if not place:
                continue
            lat, lon, note = place
            quality = "city_centre"
        band = headcount(r.get("total_no_employees")) if present(r.get("total_no_employees")) else None
        yield {"source": "odb", "source_record_id": r["idx"].strip(), "name": (r.get("business_name") or "").strip(),
               "street": (r.get("full_address") or "").strip() if present(r.get("full_address")) else "",
               "city": city, "province": r["prov_terr"].strip(),
               "postal_code": (r.get("postal_code") or "").strip() if present(r.get("postal_code")) else "",
               "country": "CA", "latitude": f"{lat:.6f}", "longitude": f"{lon:.6f}", "location_quality": quality,
               "location_note": note, "industry_code": code,
               "employees_low": band[0] if band else "", "employees_high": band[1] if band else "",
               "source_detail": f"ODB, from {provider} ({ODB_LICENCE[provider]})", "source_url": ODB_URL}


def place_point(city, places, offline, counts):
    """(lat, lon, note) for an Ontario municipality's centre, or None (counted, with the reason)."""
    if not city:
        counts["odb: left out, no map point and no municipality"] += 1
        return None
    key = place_name(city).lower()
    if offline and key not in places:
        counts["odb: left out, municipality not in the place cache (offline)"] += 1
        return None
    found = lookup(city, places)
    if not found:
        counts["odb: left out, municipality not found in the Names Database"] += 1
        return None
    if "nearest used" in found[2]:
        counts["odb: left out, municipality name matches more than one place"] += 1
        return None
    counts["odb: placed at its municipality's centre"] += 1
    return found[0], found[1], f"{found[2]}: centre of {place_name(city)}"


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--npri", type=Path)
    ap.add_argument("--odb", type=Path)
    ap.add_argument("--out", type=Path, default=DATA / "sources")
    ap.add_argument("--places", type=Path)
    ap.add_argument("--date", default=date.today().isoformat())
    ap.add_argument("--offline", action="store_true")
    a = ap.parse_args(argv)
    if a.out.resolve().is_relative_to(ROOT) and "data/" not in (ROOT / ".gitignore").read_text().splitlines():
        print("data/ isn't git-ignored: stopping.")
        return 1
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", a.date):
        print(f"--date must be YYYY-MM-DD, not {a.date!r}")
        return 1
    out = a.out / f"{a.date}-ontario-sources.csv"
    if out.exists():
        print(f"{out} already exists: not overwritten (build another day's file, or move this one first).")
        return 1
    npri = a.npri or newest(DATA / "phase0" / "npri", "*-NPRI-INRP_GeolocationsGeolocalisation_1993-present.csv")
    odb = a.odb or newest(DATA / "phase0" / "odb", "*-ODBus_2023.zip")
    places_path = a.places or a.out / "place-points.json"
    if places_path.exists():
        places = json.loads(places_path.read_text())
    else:
        places = json.loads(PHASE0_PLACES.read_text()) if not a.places and PHASE0_PLACES.exists() else {}

    counts = Counter()
    try:
        rows = list(npri_rows(npri, counts)) + list(odb_rows(odb, places, a.offline, counts))
    finally:
        a.out.mkdir(parents=True, exist_ok=True)
        places_path.write_text(json.dumps(places, indent=1, sort_keys=True))
    rows.sort(key=lambda r: (r["source"], r["source_record_id"]))
    keys = Counter((r["source"], r["source_record_id"]) for r in rows)
    repeated = [k for k, n in keys.items() if n > 1]
    if repeated:
        print(f"Source record ids repeated: {repeated[:5]}: stopping (each record must be one row).")
        return 1

    providers = sorted({r["source_detail"].split("ODB, from ", 1)[1] for r in rows if r["source"] == "odb"})
    lines = [f"Ontario source records for the lead generation tool, built {a.date} by "
             "scripts/sources/build_source_file.py from NPRI and the Open Database of Businesses."] + ATTRIBUTION + \
            [f"Includes information from {p}." for p in providers]
    tmp = out.with_name(out.name + ".partial")
    with open(tmp, "w", newline="", encoding="utf-8") as f:
        for line in lines:
            f.write(f"# {line}\n")
        w = csv.DictWriter(f, fieldnames=COLUMNS, lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
    tmp.rename(out)

    print(f"NPRI: {npri.name}. ODB: {odb.name}.")
    for k in sorted(counts):
        print(f"  {k}: {counts[k]}")
    print("Rows by source and industry code:", dict(sorted(Counter((r['source'], r['industry_code']) for r in rows).items())))
    print("Rows by location:", dict(Counter(r["location_quality"] for r in rows)))
    print(f"Rows with a headcount: {sum(1 for r in rows if r['employees_low'] != '')}")
    print(f"Written: {out} ({len(rows)} rows, {len(lines)} attribution lines).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
