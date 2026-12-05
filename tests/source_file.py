"""Offline tests for the source file builder (Phase 2 step 6): no network, made-up rows only.

Builds a source file from a tiny made-up NPRI geolocations file and ODB zip in a temporary folder, with the
place cache filled in advance and every web call made to fail, then checks what was kept, what was left out
and why, and that the file is safe to hand to n8n.
Run with the project venv:  .venv/bin/python tests/source_file.py
"""

import csv
import io
import json
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts" / "sources"))
sys.path.insert(0, str(ROOT / "scripts" / "phase0"))
sys.path.insert(0, str(ROOT / "tests"))

from leadgen_test_lib import Results  # noqa: E402
import build_source_file as b  # noqa: E402
import web  # noqa: E402

r = Results("Source file builder (offline)")
PERSON = "Pat Madeup-Person"  # a made-up name in a contact column: must never reach the file


def no_network(*args, **kwargs):
    raise AssertionError("the builder tried to use the network")


web.fetch = no_network
web.download = no_network


def npri_file(path):
    """The geolocations layout npri_filter.COLS reads (27 columns), plus a contact column at the end."""
    header = [f"col{i}" for i in range(27)]
    header[0], header[1], header[2], header[3] = "Reporting_Year", "NPRI ID / No INRP", "Company", "Facility"
    header[11], header[12], header[14] = "Latitude", "Longitude", "NAICS / Code SCIAN"
    header[26] = "Contact Name"

    def row(year, npri_id, company, prov, lat, lon, naics, city="Toronto", postal="M4H 1G7"):
        cells = [""] * 27
        cells[0], cells[1], cells[2], cells[3] = year, npri_id, company, "Plant 1"
        cells[4], cells[6], cells[7], cells[8] = "1 Made Up Street", city, prov, postal
        cells[11], cells[12], cells[14], cells[26] = lat, lon, naics, PERSON
        return cells

    rows = [row("2024", "9001", "Acme Coatings (made up)", "ON", "43.70", "-79.35", "325510"),
            row("2019", "9002", "Acme Adhesives (made up)", "ON", "43.71", "-79.36", "325520"),
            row("2024", "9003", "Peinture Exemple (made up)", "QC", "45.50", "-73.57", "325510", "Montréal"),
            row("2010", "9004", "Pointless Paints (made up)", "ON", "", "", "325510"),
            row("2023", "9005", "Inky Example (made up)", "ON", "43.25", "-79.87", "325910", "Hamilton"),
            row("2023", "9006", "", "ON", "43.25", "-79.87", "325910", "Hamilton")]
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)


ODB_COLUMNS = ["idx", "business_name", "derived_NAICS", "source_NAICS_primary", "latitude", "longitude",
               "full_address", "postal_code", "city", "prov_terr", "total_no_employees", "status", "provider",
               "geo_source", "CSDNAME", "contact_name"]


def odb_zip(path):
    def row(idx, name, derived, primary, lat, lon, city, employees, provider):
        return dict(zip(ODB_COLUMNS, [idx, name, derived, primary, lat, lon, "2 Made Up Road", "L6T3V1", city,
                                      "ON", employees, "..", provider, "Source", city, PERSON]))

    rows = [row("odb-a", "Colour Example Inc. (made up)", "32", "325130", "43.69", "-79.70", "Brampton", "62",
                "City of Brampton"),
            row("odb-b", "York Five-Digit (made up)", "32", "32551", "..", "..", "Vaughan", "5--9",
                "Regional Municipality of York"),
            row("odb-c", "Kitchener Centre Paint (made up)", "325510", "", "..", "..", "Kitchener", "20 to 49",
                "City of Kitchener"),
            row("odb-d", "Two Places Paint (made up)", "325510", "", "..", "..", "Springfield", "..",
                "City of Kitchener"),
            row("odb-e", "Unknown Place Paint (made up)", "325510", "", "..", "..", "Nowhere", "..",
                "City of Kitchener"),
            row("odb-f", "Other Code Ltd (made up)", "325999", "", "43.69", "-79.70", "Brampton", "..",
                "City of Brampton")]
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=ODB_COLUMNS)
    w.writeheader()
    w.writerows(rows)
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("ODBus_v1/ODBus_v1.csv", buf.getvalue())


PLACES = {
    "kitchener": [{"id": "TEST1", "name": "Kitchener", "lat": 43.418611, "lon": -80.472778, "type": "CITY"}],
    "springfield": [{"id": "TEST2", "name": "Springfield", "lat": 44.0, "lon": -79.0, "type": "CITY"},
                    {"id": "TEST3", "name": "Springfield", "lat": 46.0, "lon": -81.0, "type": "CITY"}],
}


def read_back(path):
    text = path.read_text(encoding="utf-8")
    comments = [line[2:] for line in text.splitlines() if line.startswith("# ")]
    body = "\n".join(line for line in text.splitlines() if not line.startswith("#"))
    rows = list(csv.DictReader(io.StringIO(body)))
    return text, comments, rows


with tempfile.TemporaryDirectory() as tmp:
    tmp = Path(tmp)
    npri_file(tmp / "npri.csv")
    odb_zip(tmp / "odb.zip")
    (tmp / "places.json").write_text(json.dumps(PLACES))
    args = ["--npri", str(tmp / "npri.csv"), "--odb", str(tmp / "odb.zip"), "--out", str(tmp / "out"),
            "--places", str(tmp / "places.json"), "--date", "2026-01-02", "--offline"]

    print("Build:")
    code = b.main(args)
    out = tmp / "out" / "2026-01-02-ontario-sources.csv"
    r.check("the builder finishes and writes <date>-ontario-sources.csv", code == 0 and out.exists(), f"exit {code}")
    text, comments, rows = read_back(out)
    by_id = {f"{x['source']}:{x['source_record_id']}": x for x in rows}

    print("What is kept:")
    r.check("kept: the Ontario target-code rows that can be placed, nothing else",
            sorted(by_id) == ["npri:9001", "npri:9005", "odb:odb-a", "odb:odb-c"], str(sorted(by_id)))
    r.check("the header is the columns n8n reads, in order", list(rows[0].keys()) == b.COLUMNS, str(list(rows[0])))
    r.check("NPRI rows sit at their own map point (exact)",
            by_id["npri:9001"]["location_quality"] == "exact" and by_id["npri:9001"]["latitude"] == "43.700000",
            str(by_id["npri:9001"]))
    r.check("an ODB row with no map point sits at its municipality's centre (city_centre), from the cache",
            by_id["odb:odb-c"]["location_quality"] == "city_centre" and by_id["odb:odb-c"]["latitude"] == "43.418611"
            and "TEST1" in by_id["odb:odb-c"]["location_note"], str(by_id["odb:odb-c"]))
    r.check("headcount as the source gives it: one number", (by_id["odb:odb-a"]["employees_low"],
            by_id["odb:odb-a"]["employees_high"]) == ("62", "62"), str(by_id["odb:odb-a"]))
    r.check("headcount as the source gives it: a band", (by_id["odb:odb-c"]["employees_low"],
            by_id["odb:odb-c"]["employees_high"]) == ("20", "49"), str(by_id["odb:odb-c"]))
    r.check("NPRI has no headcount: left blank, not guessed", by_id["npri:9001"]["employees_low"] == "")
    r.check("an ODB row names its original municipal source and licence",
            by_id["odb:odb-a"]["source_detail"] == "ODB, from City of Brampton (CC BY 4.0)", by_id["odb:odb-a"]["source_detail"])
    r.check("an NPRI row names its facility and last report year",
            by_id["npri:9001"]["source_detail"].startswith("NPRI facility Plant 1, last report 2024"),
            by_id["npri:9001"]["source_detail"])
    r.check("names, addresses and postal codes as the source wrote them (n8n normalises)",
            by_id["odb:odb-a"]["postal_code"] == "L6T3V1" and by_id["npri:9005"]["city"] == "Hamilton")

    print("What is left out, and why:")
    for rid, why in (("npri:9002", "another industry code"), ("npri:9003", "another province"),
                     ("npri:9004", "no map point"), ("npri:9006", "no company name"),
                     ("odb:odb-b", "a 5-digit code only (open item 27)"),
                     ("odb:odb-d", "a municipality name that matches two places (not guessed)"),
                     ("odb:odb-e", "a municipality not in the cache, offline"),
                     ("odb:odb-f", "another industry code")):
        r.check(f"left out: {rid}, {why}", rid not in by_id)
    r.check("no contact column, and no person's name, anywhere in the file", PERSON not in text
            and "contact" not in rows[0] and "Contact Name" not in text)

    print("Attribution:")
    r.check("the file starts with the attribution lines, each starting with #", text.startswith("# "))
    r.check("the Open Government Licence line", any("Open Government Licence – Canada" in c for c in comments))
    r.check("the Statistics Canada line, with its no-endorsement sentence",
            any("Adapted from Statistics Canada, Open Database of Businesses, version 1.0 (November 2023)" in c
                and "does not constitute an endorsement" in c for c in comments))
    r.check("one line for each municipal source in the file",
            "Includes information from City of Brampton (CC BY 4.0)." in comments
            and any(c.startswith("Includes information from City of Kitchener") for c in comments)
            and not any("Regional Municipality of York" in c for c in comments), str(comments))

    print("Safe to run again:")
    before = out.read_bytes()
    r.check("a second build on the same date refuses to overwrite", b.main(args) == 1 and out.read_bytes() == before)
    r.check("a date that isn't YYYY-MM-DD is refused", b.main(args[:-3] + ["--date", "21 Oct", "--offline"]) == 1)
    r.check("no partial file left behind", not list((tmp / "out").glob("*.partial")))

sys.exit(r.finish())
