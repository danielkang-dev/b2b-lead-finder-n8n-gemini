"""MVP session 2 step 2: Daniel's call list as a source. Prints counts only.

Reads Daniel's CSV copy of his call tracker (downloaded from the sheet into the git-ignored data/; the
tracker itself is never touched) and writes data/sources/<date>-call-list.csv in the source file's columns,
plus domain and named_contact. n8n reads the newest call-list file beside the newest Ontario source file
and treats each row like any other source record.

Usage:  .venv/bin/python scripts/sources/build_call_list.py
Options (the offline tests use them):
  --tracker <file>  the tracker copy (default: the newest data/*-call-tracker.csv)
  --out <folder>    where the file goes (default: data/sources/)
  --places <file>   place-point cache (default: data/sources/place-points.json)
  --date <date>     the date in the file name (default: today)
  --offline         never look a place up on the web; a place not in the cache can't be placed

Rules (MVP plan, 9 Nov 2026; session 2 plan, 10 Nov 2026):
  - Only five columns are read: Company, Website, City, Stage and Contact. Stage is only counted (printed
    as its values and their counts, no company names). Contact is only "is there a name, yes or no": the
    name itself is never written, and no phone, email, title, notes or other names are read into the file.
  - The tracker copy is opened read-only and never changed.
  - One row per company: rows whose names normalise the same (as the database's normalise_name does) are
    one company; the first website and city given are kept, and named_contact is yes if any row has one.
    source_record_id is that normalised name, so it stays the same when rows move in the sheet.
  - No industry code (a call-list row counts as in scope: Daniel put it there), no postal code (the
    tracker has none), no headcount.
  - Map point: the city's centre, from the place cache or the Canadian Geographical Names Database
    (Ontario places only), as the ODB rows without a point are placed. Daniel's calls (10 Nov 2026):
    several cities listed ("Brampton / Oakville") use the first; a district in brackets ("Caledon
    (Bolton)") uses the main name; a name that matches more than one place uses the one nearest
    Toronto's centre (Phase 0's "nearest used" rule; fine for Toronto-area searches, to revisit for
    another centre). Each says so in location_note. A city that names another province, or can't be
    found, is left out and counted, never guessed.
  - The website goes in the domain column as the tracker gives it (trimmed); n8n's normalise step turns
    it into a bare domain, or blanks and counts it if it isn't one.
  - Never overwrites a file, and never writes inside the repo outside data/.
"""

import argparse
import csv
import json
import re
import sys
from collections import Counter
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "phase0"))
sys.path.insert(0, str(ROOT / "scripts" / "sources"))

from build_source_file import COLUMNS as SOURCE_COLUMNS  # noqa: E402
from cid_filter import lookup, place_name  # noqa: E402

DATA = ROOT / "data"
COLUMNS = SOURCE_COLUMNS + ["domain", "named_contact"]
NEEDED = ["Company", "Website", "City", "Stage", "Contact"]
ONTARIO = {"on", "ont", "ontario"}


def name_key(name):
    """The database's normalise_name(): lowercase, every run of non-letters-or-digits one space, trimmed."""
    return re.sub(r"[\W_]+", " ", (name or "").lower()).strip()


def read_tracker(path):
    """The tracker copy's companies: [{key, company, website, city, stage, named_contact, rows}], one per
    normalised name, in first-seen order. Reads only the NEEDED columns. Raises ValueError if one is missing."""
    with open(path, "r", newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        missing = [c for c in NEEDED if c not in (reader.fieldnames or [])]
        if missing:
            raise ValueError(f"the tracker copy has no column(s) {', '.join(missing)}")
        companies = {}
        blank = 0
        for raw in reader:
            row = {c: (raw.get(c) or "").strip() for c in NEEDED}
            key = name_key(row["Company"])
            if not key:
                blank += 1
                continue
            c = companies.setdefault(key, {"key": key, "company": row["Company"], "website": "", "city": "",
                                           "stage": row["Stage"], "named_contact": False, "rows": 0})
            c["rows"] += 1
            c["website"] = c["website"] or row["Website"]
            c["city"] = c["city"] or row["City"]
            c["stage"] = c["stage"] or row["Stage"]
            c["named_contact"] = c["named_contact"] or bool(row["Contact"])
    return list(companies.values()), blank


def split_city(city):
    """(place, province or "", how) from the tracker's City cell. "Mississauga, ON" -> Mississauga, on;
    "Brampton / Oakville" -> Brampton (the first of 2 listed); "Caledon (Bolton)" -> Caledon."""
    how = []
    parts = [p.strip() for p in re.split(r"\s*/\s*", city.strip()) if p.strip()]
    first = parts[0] if parts else ""
    if len(parts) > 1:
        how.append(f"the first of {len(parts)} cities listed")
    main = re.sub(r"\s*\([^)]*\)\s*", " ", first).strip()
    if main != first:
        how.append("the name before the brackets")
    m = re.fullmatch(r"(.*?)[,\s]+(on|ont|ontario|qc|quebec|québec|bc|ab|mb|sk|ns|nb|nl|pe|pei|nt|yt|nu)\.?",
                     main, re.I)
    return (m.group(1), m.group(2).lower(), how) if m else (main, "", how)


def place(city, places, offline, counts):
    """(lat, lon, note) for the city's centre, or None (counted, with the reason)."""
    if not city:
        counts["left out, no city"] += 1
        return None
    name, prov, how = split_city(city)
    if prov and prov not in ONTARIO:
        counts["left out, a city in another province"] += 1
        return None
    key = place_name(name).lower()
    if offline and key not in places:
        counts["left out, city not in the place cache (offline)"] += 1
        return None
    found = lookup(name, places)
    if not found:
        counts["left out, city not found in the Names Database (Ontario)"] += 1
        return None
    for h in how:
        counts[f"placed using {h}"] += 1
    if "nearest used" in found[2]:
        counts["placed using the nearest of several places of that name"] += 1
    note = f"{found[2]}: centre of {place_name(name)}" + (f" ({'; '.join(how)}: {city.strip()})" if how else "")
    return found[0], found[1], note


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--tracker", type=Path)
    ap.add_argument("--out", type=Path, default=DATA / "sources")
    ap.add_argument("--places", type=Path)
    ap.add_argument("--date", default=date.today().isoformat())
    ap.add_argument("--offline", action="store_true")
    a = ap.parse_args(argv)

    out_dir = a.out.resolve()
    if out_dir.is_relative_to(ROOT):
        if not out_dir.is_relative_to(DATA.resolve()):
            print(f"--out {a.out} is inside the repo but not inside data/: stopping (the file holds company names).")
            return 1
        if "data/" not in (ROOT / ".gitignore").read_text().splitlines():
            print("data/ isn't git-ignored: stopping.")
            return 1
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", a.date):
        print(f"--date must be YYYY-MM-DD, not {a.date!r}")
        return 1
    out = a.out / f"{a.date}-call-list.csv"
    if out.exists():
        print(f"{out} already exists: not overwritten (build another day's file, or move this one first).")
        return 1
    tracker = a.tracker
    if tracker is None:
        found = sorted(DATA.glob("*-call-tracker.csv"))
        if not found:
            print("No data/*-call-tracker.csv: download a CSV copy of the call tracker into data/ first.")
            return 1
        tracker = found[-1]
    try:
        companies, blank = read_tracker(tracker)
    except ValueError as e:
        print(f"{tracker.name}: {e}: stopping.")
        return 1
    places_path = a.places or a.out / "place-points.json"
    places = json.loads(places_path.read_text()) if places_path.exists() else {}

    counts = Counter()
    rows = []
    try:
        for c in companies:
            point = place(c["city"], places, a.offline, counts)
            if not point:
                continue
            lat, lon, note = point
            rows.append({"source": "call_list", "source_record_id": c["key"], "name": c["company"], "street": "",
                         "city": place_name(split_city(c["city"])[0]), "province": "ON", "postal_code": "",
                         "country": "CA", "latitude": f"{lat:.6f}", "longitude": f"{lon:.6f}",
                         "location_quality": "city_centre", "location_note": note, "industry_code": "",
                         "employees_low": "", "employees_high": "",
                         "source_detail": f"Daniel's call list (tracker copy {tracker.name})", "source_url": "",
                         "domain": c["website"], "named_contact": "yes" if c["named_contact"] else "no"})
    finally:
        if not a.offline or places_path.exists():
            places_path.parent.mkdir(parents=True, exist_ok=True)
            places_path.write_text(json.dumps(places, indent=1, sort_keys=True))

    lines = [f"Daniel's call list as a source for the lead generation tool, built {a.date} by "
             "scripts/sources/build_call_list.py from his call tracker copy. Company columns only: no contact "
             "names, phones or emails."]
    a.out.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.name + ".partial")
    with open(tmp, "w", newline="", encoding="utf-8") as f:
        for line in lines:
            f.write(f"# {line}\n")
        w = csv.DictWriter(f, fieldnames=COLUMNS, lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
    tmp.rename(out)

    print(f"Tracker copy: {tracker.name}.")
    print(f"  rows with no company name, skipped: {blank}")
    print(f"  companies: {len(companies)} (from {sum(c['rows'] for c in companies)} rows; "
          f"{sum(1 for c in companies if c['rows'] > 1)} named on more than one row, merged)")
    print(f"  with a website: {sum(1 for c in companies if c['website'])}")
    print(f"  with a named contact: {sum(1 for c in companies if c['named_contact'])}")
    print(f"  placed at their city's centre: {len(rows)}")
    for k in sorted(counts):
        print(f"  {k}: {counts[k]}")
    print("Stage values (companies each, no names):")
    for stage, n in sorted(Counter(c["stage"] or "(blank)" for c in companies).items(), key=lambda x: (-x[1], x[0])):
        print(f"  {stage}: {n}")
    print(f"Written: {out} ({len(rows)} rows).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
