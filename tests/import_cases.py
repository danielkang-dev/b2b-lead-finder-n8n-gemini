#!/usr/bin/env python3
"""The contact importer (MVP session 3 step 6, 11 Nov 2026): made-up Clay and Apollo files, no network.

Offline: the column map (Clay-style and Apollo's own headers; a field two columns could feed, or a missing
title or company column, stops the import), title groups (a title in no group isn't saved, its title listed),
work details only (free-mail email, mobile phone), no guessed emails (guessed, invalid, unknown status), phone
format, websites read from addresses, nothing printed but counts.
Database (needs Postgres; made-up companies, everything inside BEGIN ... ROLLBACK, so nothing is left): company
by company_id or website, never by name alone; both given must agree (a merged record's website counts as the
company's own); do-not-contact blocks; CASL basis "vendor"; one run log row per run; **the same file imported
twice adds nothing** (the re-run failure test, P16, on made-up rows; the real one runs on Daniel's files).

Usage:  .venv/bin/python tests/import_cases.py        Exit 0 = every case passed.
"""

import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "tests"))

from leadgen_test_lib import Results  # noqa: E402
import import_contacts as ic  # noqa: E402

r = Results("Contact importer")
SAMPLE = json.loads((ROOT / "profiles" / "sample.json").read_text(encoding="utf-8"))

# Made-up company ids stand in for the ones the database gives the made-up companies (swapped in the SQL).
CLAY = """company_name,domain,city,company_id,on_call_tracker,Full Name,Job Title,Work Email,Email Validation,Direct Phone
Zz Test A Paint,zz-a.example,Toronto,900000001,no,Ann Alpha,Technical Director,ann@zz-a.example,valid,(416) 555-0100 ext. 12
Zz Test A Paint,zz-a.example,Toronto,900000001,no,Bob Beta,Purchasing Manager,bob@zz-a.example,catch-all,
Zz Test A Paint,zz-a.example,Toronto,900000001,no,Cy Gamma,Sales Manager,cy@zz-a.example,valid,
Zz Test A Paint,zz-a.example,Toronto,900000001,no,Di Delta,Lab Manager,di@gmail.com,valid,
Zz Test A Paint,zz-a.example,Toronto,900000001,no,Ed Eps,R&D Chemist,ed@zz-a.example,guessed,
Zz Test A Paint,zz-a.example,Toronto,900000001,no,Flo Zeta,QC Manager,flo@zz-a.example,weird-status,
Zz Test B Paint,zz-b-other.example,Toronto,900000002,no,Gus Eta,Owner,gus@zz-b.example,valid,
Zz Test C Paint,zz-c.ca.example,Toronto,900000003,no,Hal Theta,Chemist,hal@zz-c.example,valid,
Zz Test D Paint,,Toronto,999999999,no,Ida Iota,Buyer,ida@zz-d.example,valid,
Zz Test E Paint,zz-e.example,Toronto,900000005,no,Jo Kappa,Formulation Chemist,optout@zz-e.example,valid,
Zz Test E Paint,zz-e.example,Toronto,abc,no,Kim Lambda,Chemist,kim@zz-e.example,valid,
"""
# Apollo's own export headers (a subset), no company_id: matched by website only.
APOLLO = """First Name,Last Name,Title,Company,Email,Email Status,Mobile Phone,Work Direct Phone,Website,Person Linkedin Url
Lou,Mu,Purchasing Manager,Zz Test A Paint,lou@zz-a.example,Verified,+1 416 555 0199,4165550188,http://www.zz-a.example/about,https://linkedin.example/lou
Mo,Nu,VP Technical,Zz Test F Paint,max@zz-f.example,Extrapolated,,,https://zz-nobody.example,
Ned,Xi,Plant Manager,Zz Test A Paint,ned@zz-a.example,Verified,,,zz-a.example,
Oz,Omi,Technical Director,Zz Test No Site,oz@zz-x.example,Verified,,,,
"""


def write(folder, name, text):
    p = Path(folder) / name
    p.write_text(text, encoding="utf-8")
    return p


print("Columns:")
cols = ic.map_columns(CLAY.splitlines()[0].split(","))
r.check("Clay-style headers: company_id, domain, Full Name, Job Title, Work Email, Email Validation, Direct Phone",
        cols == {"company_id": "company_id", "domain": "domain", "full_name": "Full Name", "title": "Job Title",
                 "email": "Work Email", "email_status": "Email Validation", "direct_phone": "Direct Phone"}, str(cols))
cols = ic.map_columns(APOLLO.splitlines()[0].split(","))
r.check("Apollo's headers: First/Last Name, Title, Email, Email Status, Work Direct Phone, Website; Mobile not read",
        cols == {"first_name": "First Name", "last_name": "Last Name", "title": "Title", "email": "Email",
                 "email_status": "Email Status", "direct_phone": "Work Direct Phone", "domain": "Website"}, str(cols))
for label, headers, overrides, part in [
    ("two columns that could be the email stop the import", ["Title", "Email", "Work Email", "domain"], {}, "more than one"),
    ("--map settles which column it is", ["Title", "Email", "Work Email", "domain"], {"email": "Work Email"}, None),
    ("no title column stops the import", ["Name", "Email", "domain"], {}, "no title column"),
    ("no company_id or website column stops it (never by name alone)", ["Name", "Title", "Company"], {}, "never matched by name"),
    ("--map naming a column that isn't there stops it", ["Name", "Title", "domain"], {"email": "Mail"}, "there's no column"),
]:
    try:
        ic.map_columns(headers, overrides)
        r.check(label, part is None)
    except ValueError as e:
        r.check(label, part is not None and part in str(e), str(e))

print("Cleaning rows:")
with tempfile.TemporaryDirectory() as tmp:
    clay_meta, clay_rows, _ = ic.read_file(write(tmp, "clay.csv", CLAY), "clay", SAMPLE)
    apollo_meta, apollo_rows, _ = ic.read_file(write(tmp, "apollo.csv", APOLLO), "apollo", SAMPLE)
by = {x["row"]: x for x in clay_rows}
c = clay_meta["counts"]
r.check("a title in no group isn't saved, and only its title is listed (Sales Manager; Plant Manager)",
        4 not in by and clay_meta["unmatched_titles"] == {"Sales Manager": 1}
        and apollo_meta["unmatched_titles"] == {"Plant Manager": 1}, f"{clay_meta['unmatched_titles']} {apollo_meta['unmatched_titles']}")
r.check("title groups from the approved variants (R&D Chemist technical, Owner owner)",
        by[6]["title_group"] == "technical" and by[8]["title_group"] == "owner")
r.check("a verified email is verified; catch-all is unverified",
        by[2]["email_status"] == "verified" and by[3]["email_status"] == "unverified")
r.check("a free-mail email isn't saved; the person is, by name",
        by[5]["email"] is None and by[5]["full_name"] == "Di Delta"
        and c.get("email not saved: a free-mail address (work details only)") == 1, str(c))
r.check("a guessed email isn't saved (no guessed emails)",
        by[6]["email"] is None and c.get("email not saved: marked guessed by the vendor") == 1)
r.check("an email status the importer doesn't know isn't saved",
        by[7]["email"] is None and c.get("email not saved: an email status the importer doesn't know") == 1)
r.check("Apollo's Extrapolated (a pattern guess) isn't saved", apollo_rows[1]["email"] is None)
_cols = ic.map_columns(APOLLO.splitlines()[0].split(","))
_rows, _, _ = ic.clean([{"First Name": "Pat", "Last Name": "Pi", "Title": "Technical Director",
                         "Email": "pat@zz-a.example", "Email Status": "Verifying", "Website": "zz-a.example"}],
                       _cols, SAMPLE)
r.check("Apollo's Verifying (still being checked) is saved as unverified (Daniel, 13 Nov 2026)",
        _rows[0]["email"] == "pat@zz-a.example" and _rows[0]["email_status"] == "unverified", str(_rows))
r.check("phone: '(416) 555-0100 ext. 12' reads +14165550100, extension 12",
        (by[2]["direct_phone"], by[2]["direct_phone_ext"]) == ("+14165550100", "12"))
r.check("Apollo: the work direct phone is read, the mobile isn't",
        apollo_rows[0]["direct_phone"] == "+14165550188" and "+14165550199" not in json.dumps(apollo_rows))
r.check("a website is read from an address ('http://www.zz-a.example/about' is zz-a.example)",
        apollo_rows[0]["domain"] == "zz-a.example")
r.check("a company_id that isn't a whole number isn't saved", 12 not in by
        and c.get("not saved: company_id not a whole number") == 1)
r.check("first and last name make the name (Apollo)", apollo_rows[0]["full_name"] == "Lou Mu")
r.check("the run log carries the file's name and sha256, never a name or email",
        clay_meta["file_name"] == "clay.csv" and len(clay_meta["file_sha256"]) == 64
        and "Ann" not in json.dumps(clay_meta) and "@" not in json.dumps(clay_meta))

with tempfile.TemporaryDirectory() as tmp:
    outside = write(tmp, "outside.csv", CLAY)
    import contextlib
    import io
    printed = io.StringIO()
    with contextlib.redirect_stdout(printed):
        code = ic.main([str(outside), "--source", "clay"])
    r.check("a file outside data/imports/ is refused, nothing read", code == 1 and "must be in data/imports" in
            printed.getvalue(), printed.getvalue())

print("Saving (database, BEGIN ... ROLLBACK):")
ids = {"900000001": "zz-a.example", "900000002": "zz-b.example", "900000003": "zz-c.com.example",
       "900000005": "zz-e.example"}


def call(meta, rows):
    """save_contact_rows with the made-up ids swapped for the made-up companies' real ones."""
    swap = " ".join(f"WHEN '{k}' THEN (SELECT company_id FROM companies WHERE domain = '{v}')" for k, v in ids.items())
    return (f"SELECT save_contact_rows({ic.quoted(json.dumps(meta))}::jsonb, (SELECT jsonb_agg(CASE WHEN x->>'company_id' IN "
            f"({', '.join(repr(k) for k in ids)}) THEN jsonb_set(x, '{{company_id}}', to_jsonb(CASE x->>'company_id' {swap} END)) "
            f"ELSE x END ORDER BY n) FROM jsonb_array_elements({ic.quoted(json.dumps(rows))}::jsonb) WITH ORDINALITY t(x, n)));")


co = "SELECT 'zz-skip' FROM save_company('zz-test', '{0}', '{1}', p_domain => {2}, p_country => 'CA');"
sql = "\n".join([
    "BEGIN;", "SET LOCAL ROLE leadgen_app;",
    co.format("zz-i-1", "Zz Test A Paint", "'zz-a.example'"),
    co.format("zz-i-2", "Zz Test B Paint", "'zz-b.example'"),
    co.format("zz-i-3", "Zz Test C Paint", "'zz-c.com.example'"),
    co.format("zz-i-4", "Zz Test C Paint Ca", "'zz-c.ca.example'"),
    co.format("zz-i-5", "Zz Test E Paint", "'zz-e.example'"),
    "INSERT INTO do_not_contact (email, added_by) VALUES ('optout@zz-e.example', 'test');",
    "RESET ROLE;",
    "SELECT 'zz-skip' FROM hand_merge_company((SELECT company_id FROM companies WHERE domain = 'zz-c.ca.example'), "
    "(SELECT company_id FROM companies WHERE domain = 'zz-c.com.example'), 'zz test');",
    "SET LOCAL ROLE leadgen_app;",
    "SELECT count(*) FROM contacts;",
    call(clay_meta, clay_rows), call(apollo_meta, apollo_rows),
    "SELECT count(*) FROM contacts;",
    call(clay_meta, clay_rows), call(apollo_meta, apollo_rows),
    "SELECT count(*) FROM contacts;",
    "SELECT json_agg(json_build_object('casl', casl_basis, 'status', email_status, 'source', source, 'group', title_group,"
    " 'company', (SELECT domain FROM companies WHERE company_id = k.company_id)) ORDER BY contact_id) FROM contacts k"
    " WHERE company_id IN (SELECT company_id FROM companies WHERE name LIKE 'Zz Test %');",
    "SELECT count(*) FROM contact_imports WHERE file_name IN ('clay.csv', 'apollo.csv');",
    "ROLLBACK;"])
out = subprocess.run(["docker", "compose", "exec", "-T", "postgres", "psql", "-X", "-q", "-t", "-A", "-v",
                      "ON_ERROR_STOP=1", "-U", "postgres", "-d", "leadgen"],
                     cwd=ROOT, input=sql, capture_output=True, text=True, timeout=120)
lines = [x for x in out.stdout.splitlines() if x.strip() and x.strip() != "zz-skip"]
if not r.check("the database cases ran", out.returncode == 0 and len(lines) == 9, (out.stderr or str(lines))[:400]):
    sys.exit(r.finish())
before, clay1, apollo1, mid, clay2, apollo2, after, saved, runs = (
    int(lines[0]), json.loads(lines[1]), json.loads(lines[2]), int(lines[3]), json.loads(lines[4]),
    json.loads(lines[5]), int(lines[6]), json.loads(lines[7]), int(lines[8]))
row = {x["row"]: x for x in clay1["rows"]}
arow = {x["row"]: x for x in apollo1["rows"]}
r.check("matched by company_id and website together, when they agree: added", row[2]["outcome"] == "added")
r.check("company_id and website disagree: set aside (as a Clay row still on cpima.ca would be)",
        row[8]["outcome"] == "set_aside" and row[8]["reason"] == "company_id and domain disagree", str(row[8]))
r.check("a merged record's website with the survivor's id agrees: added on the survivor",
        row[9]["outcome"] == "added", str(row[9]))
r.check("a company_id no company has: set aside", row[10]["outcome"] == "set_aside"
        and row[10]["reason"] == "no company with this company_id", str(row[10]))
r.check("a listed email: blocked by do-not-contact", row[11]["outcome"] == "blocked", str(row[11]))
r.check("by website only (Apollo): added, and Bob's company row still matches",
        arow[2]["outcome"] == "added" and arow[2]["company_id"] == row[2]["company_id"], str(arow[2]))
r.check("a website no company has: set aside", arow[3]["outcome"] == "set_aside"
        and arow[3]["reason"] == "no company has this website", str(arow[3]))
r.check("no company_id and no website: set aside, never by name", arow[5]["outcome"] == "set_aside"
        and "never matched by name" in arow[5]["reason"], str(arow[5]))
r.check("counts by outcome are in the run log", clay1["counts"]["saved"].get("added") == 6
        and clay1["counts"]["saved"].get("set_aside") == 2 and clay1["counts"]["saved"].get("blocked") == 1,
        str(clay1["counts"]["saved"]))
r.check("saved emails carry CASL basis vendor; statuses as given; source clay or apollo",
        all(x["casl"] in ("vendor", None) for x in saved) and any(x["casl"] == "vendor" for x in saved)
        and {x["source"] for x in saved} == {"clay", "apollo"}, str(saved)[:300])
r.check("the re-run failure test: the same two files again add no contact",
        after == mid and mid - before == 7 and clay2["counts"]["saved"].get("added") is None
        and apollo2["counts"]["saved"].get("added") is None
        and clay2["counts"]["saved"].get("updated") == 6, f"before {before}, mid {mid}, after {after}, {clay2['counts']['saved']}")
r.check("one run log row per run (4)", runs == 4, str(runs))
left = subprocess.run(["docker", "compose", "exec", "-T", "postgres", "psql", "-X", "-q", "-t", "-A", "-U", "postgres",
                       "-d", "leadgen", "-c", "SELECT (SELECT count(*) FROM companies WHERE name LIKE 'Zz Test %') + "
                       "(SELECT count(*) FROM contact_imports WHERE file_name IN ('clay.csv', 'apollo.csv'))"],
                      cwd=ROOT, capture_output=True, text=True, timeout=60).stdout.strip()
r.check("nothing was kept (rolled back)", left == "0", left)

sys.exit(r.finish())
