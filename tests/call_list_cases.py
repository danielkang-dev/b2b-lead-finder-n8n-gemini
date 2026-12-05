"""Offline tests for the call-list source builder (MVP session 2 step 2): no network, made-up rows only.

Builds a call-list source file from a made-up tracker copy (the real tracker's 17 columns) in a temporary
folder, with the place cache filled in advance and every web call made to fail, then checks that only
company columns reach the file, that the tracker copy is unchanged, and that the file is safe to hand to n8n.
Run with the project venv:  .venv/bin/python tests/call_list_cases.py
"""

import csv
import hashlib
import io
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts" / "sources"))
sys.path.insert(0, str(ROOT / "scripts" / "phase0"))
sys.path.insert(0, str(ROOT / "tests"))

from leadgen_test_lib import Results  # noqa: E402
import build_call_list as b  # noqa: E402
import web  # noqa: E402

r = Results("Call-list source builder (offline)")


def no_network(*args, **kwargs):
    raise AssertionError("the builder tried to use the network")


web.fetch = no_network
web.download = no_network

HEADER = ["Priority", "Company", "Stage", "Follow Up", "Phone", "Direct line/ext", "Contact", "Title", "Email",
          "Call Status", "Last Contact Date", "Calls", "Call Notes", "Other names", "City", "Website",
          "Research notes"]
# Made-up values in the columns that must never reach the file.
SECRETS = ["Pat Madeup-Person", "Sam Example-Contact", "416-555-0101", "x123", "pat@acme-made-up.example",
           "Technical Director (made up)", "Left a voicemail (made up)", "Acme Old Name (made up)",
           "Research note (made up)", "Follow up Tuesday (made up)", "Voicemail (made up)"]


def tracker_row(company, stage, city, website, contact="", **extra):
    row = dict.fromkeys(HEADER, "")
    row.update({"Priority": "1", "Company": company, "Stage": stage, "City": city, "Website": website,
                "Contact": contact, "Phone": "416-555-0101", "Direct line/ext": "x123",
                "Email": "pat@acme-made-up.example" if contact else "", "Title": "Technical Director (made up)" if contact else "",
                "Call Status": "Voicemail (made up)", "Call Notes": "Left a voicemail (made up)",
                "Other names": "Acme Old Name (made up)", "Research notes": "Research note (made up)",
                "Follow Up": "Follow up Tuesday (made up)", "Last Contact Date": "2026-11-02", "Calls": "2"})
    row.update(extra)
    return row


ROWS = [
    tracker_row("Acme Coatings Inc. (made up)", "Prospect", "Toronto", "https://www.acme-made-up.example/about",
                contact="Pat Madeup-Person"),
    tracker_row("Bright Inks Ltd (made up)", "Prospect", "Mississauga, ON", "brightinks-made-up.example"),
    tracker_row("ACME COATINGS INC (MADE UP)", "Prospect", "", "", contact=""),  # the same company again
    tracker_row("Quebec Paints (made up)", "Not a fit", "Laval, QC", "qcpaints-made-up.example"),
    tracker_row("Nowhere Colour (made up)", "Prospect", "Nowhereville", ""),
    tracker_row("Twin Town Paint (made up)", "Prospect", "Springfield", ""),
    tracker_row("No City Paint (made up)", "Account", "", "nocity-made-up.example", contact="Sam Example-Contact"),
    tracker_row("", "Prospect", "Toronto", ""),  # no company name: skipped
    tracker_row("Two Sites Coatings (made up)", "Prospect", "Brampton / Oakville", ""),
    tracker_row("Bracket Colour (made up)", "Prospect", "Caledon (Bolton)", ""),
]

PLACES = {
    "toronto": [{"id": "T1", "name": "Toronto", "lat": 43.741700, "lon": -79.373300, "type": "CITY"}],
    "mississauga": [{"id": "T2", "name": "Mississauga", "lat": 43.585660, "lon": -79.657110, "type": "CITY"}],
    "brampton": [{"id": "T5", "name": "Brampton", "lat": 43.6833, "lon": -79.7667, "type": "CITY"}],
    "caledon": [{"id": "T6", "name": "Caledon", "lat": 43.8667, "lon": -79.8667, "type": "TOWN"}],
    "springfield": [{"id": "T3", "name": "Springfield", "lat": 44.0, "lon": -79.0, "type": "CITY"},
                    {"id": "T4", "name": "Springfield", "lat": 46.0, "lon": -81.0, "type": "CITY"}],
}


def write_tracker(path, rows):
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=HEADER)
        w.writeheader()
        w.writerows(rows)


def read_back(path):
    text = path.read_text(encoding="utf-8")
    body = "\n".join(line for line in text.splitlines() if not line.startswith("#"))
    return text, list(csv.DictReader(io.StringIO(body)))


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


with tempfile.TemporaryDirectory() as tmp:
    tmp = Path(tmp)
    tracker = tmp / "2026-01-02-call-tracker.csv"
    write_tracker(tracker, ROWS)
    (tmp / "places.json").write_text(json.dumps(PLACES))
    before = sha(tracker)
    base = ["--tracker", str(tracker), "--out", str(tmp / "out"), "--places", str(tmp / "places.json"), "--offline"]

    print("Build:")
    code = b.main(base + ["--date", "2026-01-02"])
    out = tmp / "out" / "2026-01-02-call-list.csv"
    r.check("the builder finishes and writes <date>-call-list.csv", code == 0 and out.exists(), f"exit {code}")
    text, rows = read_back(out)
    by_id = {x["source_record_id"]: x for x in rows}

    print("Only company columns reach the file:")
    for s in SECRETS:
        r.check(f"not in the file: {s}", s not in text)
    r.check("the header is the source file's columns, then domain and named_contact",
            list(rows[0].keys()) == b.SOURCE_COLUMNS + ["domain", "named_contact"], str(list(rows[0])))
    r.check("the tracker copy is byte-for-byte unchanged", sha(tracker) == before)

    print("One row per company:")
    acme = by_id.get("acme coatings inc made up")
    r.check("two rows naming the same company are one row, keyed by the normalised name",
            acme is not None and sum(1 for x in rows if x["source_record_id"] == "acme coatings inc made up") == 1,
            str(sorted(by_id)))
    r.check("its named contact is yes (one of its rows has a name)", acme and acme["named_contact"] == "yes")
    r.check("a company with no name on the tracker: named contact no",
            by_id["bright inks ltd made up"]["named_contact"] == "no")
    r.check("the row with no company name is skipped", "" not in by_id)

    print("Columns as n8n needs them:")
    r.check("source call_list, no industry code, no postal code, province ON, country CA",
            all(x["source"] == "call_list" and x["industry_code"] == "" and x["postal_code"] == ""
                and x["province"] == "ON" and x["country"] == "CA" for x in rows))
    r.check("placed at its city's centre, from the cache (city_centre)",
            acme["location_quality"] == "city_centre" and acme["latitude"] == "43.741700" and "T1" in acme["location_note"],
            str(acme))
    r.check("'Mississauga, ON' is placed at Mississauga, with the city written without the province",
            by_id["bright inks ltd made up"]["latitude"] == "43.585660"
            and by_id["bright inks ltd made up"]["city"] == "Mississauga", str(by_id["bright inks ltd made up"]))
    r.check("the website goes in domain as given (n8n's normalise makes it a bare domain)",
            acme["domain"] == "https://www.acme-made-up.example/about", acme["domain"])
    r.check("the source detail names the call list and the tracker copy",
            acme["source_detail"] == "Daniel's call list (tracker copy 2026-01-02-call-tracker.csv)", acme["source_detail"])

    print("Placed by Daniel's rules (10 Nov 2026), each saying so:")
    two = by_id.get("two sites coatings made up", {})
    r.check("'Brampton / Oakville': the first city listed, with the note naming the cell",
            two.get("latitude") == "43.683300" and two.get("city") == "Brampton"
            and "the first of 2 cities listed: Brampton / Oakville" in two.get("location_note", ""), str(two))
    bracket = by_id.get("bracket colour made up", {})
    r.check("'Caledon (Bolton)': the name before the brackets",
            bracket.get("latitude") == "43.866700" and bracket.get("city") == "Caledon"
            and "the name before the brackets" in bracket.get("location_note", ""), str(bracket))
    twin = by_id.get("twin town paint made up", {})
    r.check("a name that matches two places: the one nearest Toronto's centre, marked 'nearest used'",
            twin.get("latitude") == "44.000000" and "nearest used" in twin.get("location_note", ""), str(twin))

    print("Left out, never guessed:")
    for rid, why in (("quebec paints made up", "a city in another province"),
                     ("nowhere colour made up", "a city not in the cache, offline"),
                     ("no city paint made up", "no city")):
        r.check(f"left out: {why}", rid not in by_id)
    r.check("kept: just the companies that can be placed", sorted(by_id) == ["acme coatings inc made up",
            "bracket colour made up", "bright inks ltd made up", "twin town paint made up",
            "two sites coatings made up"], str(sorted(by_id)))

    print("Stable, and safe to run again:")
    write_tracker(tmp / "reordered.csv", list(reversed(ROWS)))
    b.main(["--tracker", str(tmp / "reordered.csv")] + base[2:] + ["--date", "2026-01-03"])
    _, again = read_back(tmp / "out" / "2026-01-03-call-list.csv")
    r.check("rows moved in the sheet: the same record ids", sorted(x["source_record_id"] for x in again) == sorted(by_id))
    first = out.read_bytes()
    r.check("a second build on the same date refuses to overwrite",
            b.main(base + ["--date", "2026-01-02"]) == 1 and out.read_bytes() == first)
    r.check("a date that isn't YYYY-MM-DD is refused", b.main(base + ["--date", "2 Jan"]) == 1)
    r.check("an --out inside the repo but outside data/ is refused",
            b.main(base[:2] + ["--out", str(ROOT / "docs"), "--places", str(tmp / "places.json"), "--offline",
                               "--date", "2026-01-04"]) == 1 and not (ROOT / "docs" / "2026-01-04-call-list.csv").exists())
    bad = tmp / "bad.csv"
    write_tracker(bad, ROWS)
    bad.write_text(bad.read_text().replace("Website", "Web site", 1))
    r.check("a tracker copy with a needed column missing is refused", b.main(["--tracker", str(bad)] + base[2:]
            + ["--date", "2026-01-05"]) == 1)
    r.check("no partial file left behind", not list((tmp / "out").glob("*.partial")))
    r.check("the tracker copy is still unchanged at the end", sha(tracker) == before)

sys.exit(r.finish())
