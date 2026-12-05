"""Phase 0 step 4: download the Canadian Importers Database (2024 release) files Phase 0 needs into
data/phase0/cid/: the HS6 product descriptions and the major importers by HS6 product code.
Prints names, sizes, sheets, row counts and the first rows (titles and headers) only.

Usage:  .venv/bin/python scripts/phase0/cid_pull.py
Source: Innovation, Science and Economic Development Canada, Canadian Importers Database (2024),
https://open.canada.ca/data/en/dataset/e5eae1d4-687c-4db2-9273-a8d2d711144c
Licence: Open Government Licence – Canada (shown on the dataset's catalogue record, read 15 Oct 2026
with list_resources.py). Contains information licensed under the Open Government Licence – Canada.
The catalogue calls the files XLSX and names them .xls; they are Excel binary workbooks (.xlsb).
"""

import sys
import zipfile
from datetime import date
from pathlib import Path

from pyxlsb import biff12, open_workbook
from pyxlsb.handlers import CellHandler
from pyxlsb.reader import BIFF12Reader

import web

BASE = "https://ised-isde.canada.ca/site/ised/sites/default/files/documents/"
FILES = {
    "hs6-description": "cid-bdic-hs6description2024.xls",
    "importers-by-hs6": "cid-bdic-majorimportersbyhs62024.xls",
}
ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "data" / "phase0" / "cid"


CELL_RSTRING = 0x003E   # BrtCellRString: a cell holding its own (rich) text


class RichStringCell(CellHandler):
    """Record type 62, BrtCellRString: column, style, a flags byte, then the UTF-16 text (formatting
    runs after it are ignored). pyxlsb 1.0.10 has no handler for it and skips it silently, and its
    rows() only places cell types 1 to 11, so these files' text cells read as blank (15 Oct 2026)."""

    def read(self, reader, recid, reclen):
        col, style = reader.read_int(), reader.read_int()
        reader.read_byte()
        return self.cls._make([col, reader.read_string(), None, style])


BIFF12Reader.handlers.setdefault(CELL_RSTRING, RichStringCell())
CELL_TYPES = set(range(biff12.BLANK, biff12.FORMULA_BOOLERR + 1)) | {CELL_RSTRING}


def is_zip(first_bytes):
    """xlsx and xlsb are both zip packages; which one is decided after download (is_xlsb)."""
    return "" if first_bytes[:4] == b"PK\x03\x04" else "not a zip package (xlsx or xlsb)"


def is_xlsb(path):
    with zipfile.ZipFile(path) as z:
        return "xl/workbook.bin" in z.namelist()


def text(v):
    """A cell value as a string ("" for blank); whole numbers without ".0"."""
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v).strip()


def read_rows(path, sheet=None):
    """Yields each non-blank row of a sheet (the first, unless named) as a list of strings.
    Uses pyxlsb's own record reader, placing cells the way its rows() does, plus type 62 cells."""
    with open_workbook(str(path)) as wb:
        strings = wb.stringtable
        with wb.get_sheet(sheet or wb.sheets[0]) as ws:
            ws._reader.seek(ws._data_offset)
            row = {}
            for rec_id, rec in ws._reader:
                if rec_id == biff12.ROW:
                    if any(row.values()):
                        yield [row.get(i, "") for i in range(max(row) + 1)]
                    row = {}
                elif rec_id in CELL_TYPES:
                    v = strings[rec.v] if rec_id == biff12.STRING and strings is not None else rec.v
                    row[rec.c] = text(v)
                elif rec_id == biff12.SHEETDATA_END:
                    break
            if any(row.values()):
                yield [row.get(i, "") for i in range(max(row) + 1)]


def describe(path):
    with open_workbook(str(path)) as wb:
        names = list(wb.sheets)
    for name in names:
        count, head = 0, []
        for row in read_rows(path, name):
            count += 1
            if len(head) < 3:
                head.append(row)
        print(f"  sheet '{name}': {count:,} non-blank rows; first rows:")
        for row in head:
            print(f"    {row}")


def main():
    if "data/" not in (ROOT / ".gitignore").read_text().splitlines():
        print("data/ isn't git-ignored: stopping.")
        return 1
    OUT.mkdir(parents=True, exist_ok=True)
    failed = 0
    for label, name in FILES.items():
        found = sorted(OUT.glob(f"*-{name}"))
        if found:
            path = found[-1]
            print(f"{label}: already downloaded as {path.name} (not downloaded again)")
        else:
            path = OUT / f"{date.today().isoformat()}-{name}"
            got = web.download(BASE + name, path, check_head=is_zip)
            for note in got.notes:
                print(f"  {note}")
            if got.error:
                print(f"{label}: download failed: {got.error}")
                failed += 1
                continue
        if not is_xlsb(path):
            print(f"{label}: {path.name} isn't an xlsb workbook: check the format before reading it.")
            failed += 1
            continue
        print(f"{label}: {path.name}, {path.stat().st_size:,} bytes, xlsb")
        describe(path)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
