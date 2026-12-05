"""Phase 0 step 3: download the Open Database of Businesses (ODB) into data/phase0/odb/ and
describe it: the zip's files, each CSV's columns and row count. Prints names and counts only.

Usage:  .venv/bin/python scripts/phase0/odb_pull.py
Source: Statistics Canada, Open Database of Businesses, version 1.0 (November 2023),
https://www150.statcan.gc.ca/n1/pub/21-26-0003/212600032023001-eng.htm
Adapted from Statistics Canada, Open Database of Businesses, version 1.0 (November 2023).
This does not constitute an endorsement by Statistics Canada of this product.
"""

import csv
import io
import sys
import zipfile
from datetime import date
from pathlib import Path

import web

URL = "https://www150.statcan.gc.ca/n1/pub/21-26-0003/2023001/ODBus_2023.zip"
ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "data" / "phase0" / "odb"


def is_zip(first_bytes):
    return "" if first_bytes[:4] == b"PK\x03\x04" else "not a zip file"


def describe(path):
    with zipfile.ZipFile(path) as z:
        print(f"{path.name}: {path.stat().st_size:,} bytes, {len(z.infolist())} files:")
        for info in z.infolist():
            print(f"  {info.filename}  ({info.file_size:,} bytes unzipped)")
        for info in z.infolist():
            if not info.filename.lower().endswith(".csv"):
                continue
            with z.open(info) as f:
                head = f.read(4096)
            enc = "utf-8-sig"
            try:
                head.decode(enc)
            except UnicodeDecodeError:
                enc = "cp1252"
            with z.open(info) as f:
                rows = csv.reader(io.TextIOWrapper(f, encoding=enc, errors="replace", newline=""))
                header = next(rows)
                count = sum(1 for _ in rows)
            print(f"\n{info.filename}: {count:,} data rows, encoding {enc}, {len(header)} columns:")
            for i, col in enumerate(header):
                print(f"  {i:2d}  {col}")


def main():
    if "data/" not in (ROOT / ".gitignore").read_text().splitlines():
        print("data/ isn't git-ignored: stopping.")
        return 1
    OUT.mkdir(parents=True, exist_ok=True)
    found = sorted(OUT.glob("*-ODBus_2023.zip"))
    if found:
        path = found[-1]
        print(f"Already downloaded: {path.name} (not downloaded again)")
    else:
        path = OUT / f"{date.today().isoformat()}-ODBus_2023.zip"
        got = web.download(URL, path, check_head=is_zip)
        for note in got.notes:
            print(f"  {note}")
        if got.error:
            print(f"Download failed: {got.error}")
            return 1
    describe(path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
