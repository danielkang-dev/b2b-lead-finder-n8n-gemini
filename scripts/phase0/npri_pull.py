"""Phase 0 step 2: download one NPRI bulk file into data/phase0/npri/ and describe its columns.

Usage:  .venv/bin/python scripts/phase0/npri_pull.py geolocations|releases
Source: NPRI bulk data, Environment and Climate Change Canada, open.canada.ca dataset
40e01423-7728-429c-ac9d-2954385ccdfb. Contains information licensed under the Open Government
Licence – Canada. The raw file may hold contact names (not covered by the licence): it stays in
the git-ignored data/phase0/ and is on the P7 retention list. This script prints column names,
row counts and sizes only, never values.
"""

import csv
import io
import sys
from datetime import date
from pathlib import Path
from urllib.parse import quote

import web

# The catalogue's direct links (data-donnees.ec.gc.ca/data/...) redirect to the Data Mart's
# JavaScript page shell, not the file (14 Oct 2026). The Data Mart's file address is tried instead.
FOLDER = ("/substances/plansreports/reporting-facilities-pollutant-release-and-transfer-data/"
          "bulk-data-files-for-all-years-releases-disposals-transfers-and-facility-locations/")
API = "https://data-donnees.az.ec.gc.ca/api/file?path="
FILES = {
    "geolocations": "NPRI-INRP_GeolocationsGeolocalisation_1993-present.csv",
    "releases": "NPRI-INRP_ReleasesRejets_1993-present.csv",
}
ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "data" / "phase0" / "npri"


def newest(name):
    found = sorted(OUT.glob(f"*-{name}"))
    return found[-1] if found else None


def sensible_header(first_bytes):
    """"" if the first line reads as a CSV header with at least 5 columns, one naming the NPRI id."""
    line = first_bytes.split(b"\n", 1)[0]
    for enc in ("utf-8-sig", "cp1252"):
        try:
            cols = next(csv.reader([line.decode(enc)]))
            break
        except (UnicodeDecodeError, StopIteration, csv.Error):
            cols = []
    if len(cols) < 5:
        return f"first line has {len(cols)} columns"
    if not any("npri" in c.lower() for c in cols):
        return "no column names the NPRI id"
    return ""


def describe(path):
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "cp1252"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    rows = csv.reader(io.StringIO(text))
    header = next(rows)
    count = sum(1 for _ in rows)
    print(f"{path.name}: {len(raw):,} bytes, {count:,} data rows, encoding {enc}, {len(header)} columns:")
    for i, col in enumerate(header):
        print(f"  {i:2d}  {col}")


def main(which):
    name = FILES[which]
    if not (ROOT / ".gitignore").read_text().splitlines().count("data/"):
        print("data/ isn't git-ignored: stopping.")
        return 1
    OUT.mkdir(parents=True, exist_ok=True)
    path = newest(name)
    if path:
        print(f"Already downloaded: {path.name} (not downloaded again)")
    else:
        path = OUT / f"{date.today().isoformat()}-{name}"
        got = web.download(API + quote(FOLDER + name, safe=""), path, check_head=sensible_header)
        for note in got.notes:
            print(f"  {note}")
        if got.error:
            print(f"Download failed: {got.error}")
            return 1
        print(f"Downloaded {name} ({got.notes[-1]}, {got.content_type})")
    describe(path)
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.argv[1] not in FILES:
        print(__doc__)
        sys.exit(2)
    sys.exit(main(sys.argv[1]))
