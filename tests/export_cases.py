"""Offline tests for the export and the agreement check (MVP session 2 steps 4 and 5): made-up rows, the public
sample profile, no database, no network.

Builds the four tabs and the Clay rows from a made-up search (the shape export_xlsx.fetch() returns), checks
routing, the fit score, ranking, the do-not-contact re-check, attribution and the Clay rule, writes the .xlsx
into a temp folder and reads it back, then runs the agreement check's comparison on a made-up tracker.
Run with the project venv:  .venv/bin/python tests/export_cases.py
"""

import copy
import csv
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "tests"))

from leadgen_test_lib import Results  # noqa: E402
import export_xlsx as ex  # noqa: E402
import agreement_check as ag  # noqa: E402

r = Results("Export and agreement check (offline)")
PROFILE = json.loads((ROOT / "profiles" / "sample.json").read_text(encoding="utf-8"))


def src(source, record, **extra):
    detail = {"npri": "NPRI facility Test plant, last report 2024; Open Government Licence - Canada",
              "odb": "ODB, from City of Testville (test licence)",
              "call_list": "Daniel's call list (test)"}[source]
    base = {"source": source, "record": record, "street": None, "city": "Toronto", "postal_code": None,
            "detail": detail, "employees_low": None, "employees_high": None, "named_contact": None,
            "first_found": "2026-11-10"}
    base.update(extra)
    return base


def co(cid, name, verdict=None, segment=None, sources=(), **extra):
    base = {"company_id": cid, "name": name, "stage": "discover", "state": "done", "reason": None,
            "domain": f"c{cid}.example", "main_phone": None, "city": "Toronto", "province": "ON", "country": "CA",
            "employees": None, "revenue": None, "revenue_currency": None, "ownership": None,
            "verdict": verdict, "segment": segment, "decided_how": "model" if verdict else None,
            "decided_by": "gemini-test" if verdict else None,
            "quote": "We make coatings (made up)" if verdict and verdict != "unclear" else None,
            "page_url": f"https://c{cid}.example/about" if verdict and verdict != "unclear" else None,
            "human_note": None, "distance_km": 10.0, "sources": list(sources)}
    base.update(extra)
    if "page_url" not in extra and base["page_url"] and base["domain"]:
        base["page_url"] = f"https://{base['domain']}/about"  # evidence on its own website by default
    return base


DATA = {
    "search": {"search_id": 9001, "profile": "sample", "status": "completed", "dry_run": True, "is_test": False,
               "centre": "Toronto, ON", "radius_km": 100, "province": None, "segments": ["coatings"],
               "spend_cap_usd": 1, "started_at": "2026-11-11T11:12:00", "finished_at": "2026-11-11T11:40:00",
               "failure_summary": None, "request": {"profile": "sample"}, "counts": {"discover": {"in_area": 13}}},
    "spend": {"calls": 3, "actual_usd": 0.02, "open_holds_usd": 0, "committed_usd": 0.02},
    "spend_by_service": {"brave": {"calls": 2, "actual_usd": 0.01, "open_holds_usd": 0}},
    "read_at": "2026-11-11 11:45",
    "dnc": {"domains": ["c10.example"], "phones": ["+14165550199"]},
    "companies": [
        co(1, "Band Coatings (made up)", "formulator", "coil",
           [src("odb", "o1", employees_low=20, employees_high=49), src("call_list", "band coatings made up", named_contact=False)]),
        co(2, "Imaginary Paint Works (made up)", "formulator", "architectural", [src("npri", "n2")],
           domain="imaginary-paint-works.example", employees=300, ownership="multinational", distance_km=80.0),
        co(3, "Quiet Colours (made up)", "formulator", "not_stated",
           [src("call_list", "quiet colours made up", named_contact=True)], distance_km=None),
        co(4, "Powder Only (made up)", "formulator", "powder_coating", [src("npri", "n4")]),
        co(5, "Resale Supply (made up)", "distributor", None, [src("odb", "o5")]),
        co(6, "Brush Crew (made up)", "applicator", None, [src("odb", "o6")]),
        co(7, "Hazy Example (made up)", "unclear", None, [src("odb", "o7")]),
        co(8, "Old Plant (made up)", None, None, [src("npri", "n8", street="1 Test St", postal_code="M5V 0A1")],
           domain=None, state="set_aside",
           reason="NPRI only, last report 2009 (before 2015): website not looked for"),
        co(9, "Not Yet Read (made up)", None, None, [src("odb", "o9")], domain=None),
        co(10, "Opted Out Web (made up)", "formulator", "coil", [src("odb", "o10")]),
        co(11, "Opted Out Phone (made up)", "formulator", "coil", [src("odb", "o11")], main_phone="+14165550199"),
        co(12, "Exact Forty (made up)", "formulator", "coil", [src("odb", "o12")], employees=40),
    ],
}

print("Routing:")
tab = {c["company_id"]: ex.route(c, PROFILE) for c in DATA["companies"]}
r.check("a formulator in a leads segment goes to Leads", tab[1] == ("leads", ""), str(tab[1]))
r.check("a formulator in a not-a-customer segment goes to Screened out, with the fit in the reason",
        tab[4][0] == "screened_out" and "not a customer" in tab[4][1], str(tab[4]))
r.check("a distributor goes to Distributors", tab[5][0] == "distributors")
r.check("an applicator goes to Screened out, with its verdict as the reason",
        tab[6][0] == "screened_out" and tab[6][1].startswith("applicator: "), str(tab[6]))
r.check("unclear goes to Screened out as 'Needs review'", tab[7] == ("screened_out", "Needs review"))
r.check("no verdict, set aside: Screened out with the stage's reason",
        tab[8] == ("screened_out", "no verdict: NPRI only, last report 2009 (before 2015): website not looked for"))
r.check("no verdict, not set aside: Screened out, 'not classified in this search'",
        tab[9] == ("screened_out", "no verdict: not classified in this search"))
bad = co(99, "Odd Segment (made up)", "formulator", "underwater_basket_weaving")
try:
    ex.route(bad, PROFILE)
    r.check("a segment the profile doesn't map stops the export (never guessed)", False)
except ValueError:
    r.check("a segment the profile doesn't map stops the export (never guessed)", True)

print("Evidence on another website, and .ca/.com pairs (open item 40):")
far = co(13, "Elsewhere Evidence (made up)", "formulator", "coil", page_url="https://www.bigparent.example/en-US")
r.check("a formulator whose evidence page is on another website: Screened out, 'Needs review', with the host",
        ex.route(far, PROFILE) == ("screened_out", "Needs review: evidence on another website (bigparent.example)"),
        str(ex.route(far, PROFILE)))
r.check("a distributor whose evidence page is on another website: the same",
        ex.route(co(14, "Far Supply (made up)", "distributor", None, page_url="https://other.example/x"), PROFILE)[1]
        == "Needs review: evidence on another website (other.example)")
r.check("evidence on a subdomain of its own website counts as its own (Leads)",
        ex.route(co(15, "Sub Page (made up)", "formulator", "coil", page_url="https://shop.c15.example/about"),
                 PROFILE) == ("leads", ""))
r.check("evidence on the website of a company merged into it counts as its own (the .ca site of a .com pair)",
        ex.route(co(16, "Merged Pair (made up)", "formulator", "coil", domain="pair-made-up.ca",
                    own_domains=["pair-made-up.ca", "pair-made-up.com"],
                    page_url="https://www.pair-made-up.com/"), PROFILE) == ("leads", ""))
r.check("a website the company no longer has (cleared, not in its own websites) doesn't count as its own",
        ex.route(co(17, "Cleared Site (made up)", "formulator", "coil", domain="c17.example",
                    own_domains=["c17.example"], page_url="https://association.example/about.html"),
                 PROFILE)[0] == "screened_out")
r.check("Daniel's own verdict stands, wherever the model's page was",
        ex.route(co(18, "Daniel Says (made up)", "formulator", "coil", decided_how="human",
                    page_url="https://bigparent.example/"), PROFILE) == ("leads", ""))
pairs = ex.ca_com_pairs([co(21, "Twin (made up)", domain="twin-made-up.ca"),
                         co(22, "Twin (made up)", domain="www.twin-made-up.com"),
                         co(23, "Single (made up)", domain="single-made-up.ca"),
                         co(24, "Other (made up)", domain="twin-made-up.org")])
r.check("a .ca and a .com on the same name are flagged as a possible duplicate; others aren't",
        pairs == ["twin-made-up.ca (company 21) and twin-made-up.com (company 22)"], str(pairs))

print("Fit score (sample profile):")
score = {c["company_id"]: ex.fit_score(c, PROFILE) for c in DATA["companies"] if tab[c["company_id"]][0] == "leads"}
r.check("strong segment 50, a 20 to 49 band (middle 34.5) 20, ownership unknown 10, 10 km 15: 95",
        score[1] == (95, "segment 50, headcount 20, ownership 10, distance 15"), str(score[1]))
r.check("low priority 15, 300 employees 12, multinational 5, 80 km 6: 38", score[2][0] == 38, str(score[2]))
r.check("not stated 25, headcount unknown 10, ownership unknown 10, distance unknown 6: 51",
        score[3][0] == 51, str(score[3]))

built = ex.build(copy.deepcopy(DATA), PROFILE)
leads = built["leads"]
print("Leads:")
r.check("ranked by fit score; a tie goes to the larger headcount (40 before a 20 to 49 band)",
        [x["company_id"] for x in leads] == [12, 1, 3, 2], str([(x["company_id"], x["Fit score"]) for x in leads]))
r.check("rank numbers run 1, 2, 3 ...", [x["Rank"] for x in leads] == [1, 2, 3, 4])
r.check("the columns are the Leads columns, with company_id and contact_id",
        all(set(x) >= set(ex.LEADS_COLUMNS) for x in leads))
by = {x["company_id"]: x for x in leads}
r.check("an existing account (the profile's domain) is marked and highlighted",
        by[2]["Existing account"] == "yes" and built["leads_highlight"] == [3])
r.check("a band shows as the band, with its source", by[1]["Employees"] == "20 to 49 (ODB band)", by[1]["Employees"])
r.check("no ownership data: 'ownership unknown'", by[1]["Ownership"] == "ownership unknown")
r.check("likely product fit from the segment's families", by[1]["Likely product fit"] == "Widget Dispersant (made up)")
r.check("missing values stay missing (no families, no revenue, no distance), never estimated",
        by[3]["Likely product fit"] is ex.MISSING and by[1]["Revenue"] is ex.MISSING and by[3]["Distance (km)"] is ex.MISSING)
r.check("on the call tracker, and whether it names a contact",
        (by[1]["On call tracker"], by[1]["Named contact on tracker"], by[3]["Named contact on tracker"],
         by[2]["On call tracker"]) == ("yes", "no", "yes", "no"))
r.check("where found lists each source", by[1]["Where found"] == "ODB (City of Testville); Daniel's call list",
        by[1]["Where found"])
r.check("no contacts yet: the person columns are blank", all(x["Person"] == "" and x["contact_id"] == "" for x in leads))

print("Do-not-contact, re-checked at export:")
everywhere = [x["company_id"] for t in ("leads", "distributors", "screened_out") for x in built[t]]
r.check("a company whose website is on the list is left out of every tab", 10 not in everywhere)
r.check("a company whose main phone is on the list is left out of every tab", 11 not in everywhere)
r.check("both counted", built["counts"]["left_out_do_not_contact"] == 2, str(built["dropped"]))
merged_dnc = {"domains": ["opted-out-made-up.ca"], "phones": ["+14165550123"]}
r.check("a website on the list that belongs to a company merged into this one blocks it too (code review, 16 Nov)",
        ex.blocked(co(31, "Merged Web (made up)", domain="kept-made-up.com",
                      own_domains=["kept-made-up.com", "www.Opted-Out-Made-Up.ca"]), merged_dnc)
        == "website on the do-not-contact list")
r.check("so does a main phone on the list from a merged company",
        ex.blocked(co(32, "Merged Phone (made up)", own_phones=["+14165550123"]), merged_dnc)
        == "main phone on the do-not-contact list")
r.check("a merge group with nothing on the list isn't blocked",
        ex.blocked(co(33, "Clean Group (made up)", own_domains=["c33.example", "c33-old.example"],
                      own_phones=["+14165550000"]), merged_dnc) is None)

print("Distributors and Screened out:")
r.check("Distributors holds the distributor", [x["company_id"] for x in built["distributors"]] == [5])
so = {x["company_id"]: x for x in built["screened_out"]}
r.check("Screened out holds the rest: powder, applicator, unclear, two with no verdict", sorted(so) == [4, 6, 7, 8, 9],
        str(sorted(so)))
r.check("a screened-out row carries the source's street address and postal code",
        so[8]["Street address (source)"] == "1 Test St" and so[8]["Postal code (source)"] == "M5V 0A1")

print("Clay input file:")
clay = built["clay"]
r.check("Leads with a website, minus tracker companies with a named contact (an account still goes in)",
        [x["company_id"] for x in clay] == [12, 1, 2], str(clay))
r.check("its columns", all(list(x) == ex.CLAY_COLUMNS for x in clay))
r.check("on the call tracker yes or no", [x["on_call_tracker"] for x in clay] == ["no", "yes", "no"])

print("Contacts in Leads (session 3 step 7):")


def person(cid, group, email=None, status="none", blocked=None, **extra):
    base = {"contact_id": cid, "full_name": f"Person {cid} (made up)", "title": f"{group} title", "title_group": group,
            "email": email, "email_status": status if email else "none", "direct_phone": None, "direct_phone_ext": None,
            "source": "clay", "casl_basis": "vendor" if email else None, "first_found": "2026-11-11", "blocked": blocked}
    base.update(extra)
    return base


CDATA = copy.deepcopy(DATA)
CDATA["search"]["max_contacts_per_company"] = 3
CDATA["dnc"] = {"domains": [], "phones": []}
CDATA["companies"] = [
    co(40, "Four Contacts (made up)", "formulator", "coil", [src("odb", "o40")], employees=30,
       domain="imaginary-paint-works.example", contacts=[
           person(401, "technical", "t1@imaginary-paint-works.example", "verified", direct_phone="+14165550100",
                  direct_phone_ext="12"),
           person(402, "technical"), person(403, "purchasing", "p1@imaginary-paint-works.example", "unverified"),
           person(404, "owner", "o@imaginary-paint-works.example", "verified"),
           person(405, "technical", "gone@imaginary-paint-works.example", "verified",
                  blocked="email on the do-not-contact list")]),
    co(41, "Owner Only Unknown Size (made up)", "formulator", "coil", [src("odb", "o41")],
       contacts=[person(411, "owner", "boss@c41.example", "verified", source="apollo")]),
    co(42, "Owner Only Known Group (made up)", "formulator", "coil", [src("odb", "o42")],
       own_domains=["c42.example", "bigparent.example"], contacts=[person(421, "owner")]),
    co(43, "No Contacts (made up)", "formulator", "coil", [src("odb", "o43")]),
]
cb = ex.build(copy.deepcopy(CDATA), PROFILE)
rows = cb["leads"]
by_c = {}
for x in rows:
    by_c.setdefault(x["company_id"], []).append(x)
r.check("one row per contact: 3 slots, technical and purchasing reserved, then the second technical",
        [x["contact_id"] for x in by_c[40]] == [401, 403, 402], str([x["contact_id"] for x in by_c[40]]))
r.check("a contact on the do-not-contact list now is never listed, and is counted",
        all(x["contact_id"] != 405 for x in rows) and cb["counts"]["contacts_left_out_do_not_contact"] == 1)
r.check("the owner gets no slot when none is free (30 people, 3 slots taken)", all(x["contact_id"] != 404 for x in rows))
r.check("headcount unknown, not a known group: the owner is listed, marked size unknown (P18)",
        [x["contact_id"] for x in by_c[41]] == [411] and by_c[41][0]["Title group"] == "owner (size unknown)",
        str(by_c[41][0]["Title group"]))
r.check("headcount unknown, a known group (by a merged record's website): no owner; the company keeps one row",
        [x["contact_id"] for x in by_c[42]] == [""] and by_c[42][0]["Person"] == "")
r.check("a company with no contacts keeps one row, person columns blank",
        [x["contact_id"] for x in by_c[43]] == [""])
r.check("every row of a company carries its rank and company columns",
        {x["Rank"] for x in by_c[40]} == {by_c[40][0]["Rank"]} and all(x["Company"] == "Four Contacts (made up)" for x in by_c[40]))
t1 = by_c[40][0]
r.check("person columns: email, status, phone with extension, CASL basis Vendor, found in Clay, contact_id",
        (t1["Email"], t1["Email status"], t1["Direct phone"], t1["CASL basis"], t1["Contact found in"], t1["contact_id"])
        == ("t1@imaginary-paint-works.example", "verified", "+14165550100 ext. 12", "Vendor", "Clay", 401), str(t1)[:300])
r.check("a contact with no email: status 'none', email and CASL basis missing (grey)",
        by_c[40][2]["Email status"] == "none" and by_c[40][2]["Email"] is ex.MISSING and by_c[40][2]["CASL basis"] is ex.MISSING)
r.check("a LinkedIn search link from the name and company (built, not stored)",
        by_c[40][0]["LinkedIn search"].startswith("https://www.linkedin.com/search/results/people/?keywords=Person+401")
        and "Four+Contacts" in by_c[40][0]["LinkedIn search"], by_c[40][0]["LinkedIn search"])
r.check("Apollo shows as the place it was found", by_c[41][0]["Contact found in"] == "Apollo")
r.check("an existing account's contact rows are all highlighted",
        [i for i, x in enumerate(rows) if x["company_id"] == 40] == [i for i in cb["leads_highlight"]])
r.check("counts: 4 companies, 6 rows, 4 contacts at 2 companies",
        (cb["counts"]["leads"], cb["counts"]["lead_rows"], cb["counts"]["contacts_listed"],
         cb["counts"]["companies_with_contacts"]) == (4, 6, 4, 2), str(cb["counts"]))
r.check("the Clay file still has one row per company", sorted(x["company_id"] for x in cb["clay"]) == [40, 41, 42, 43],
        str(cb["clay"]))

print("Funnel (session 4 step 2):")
import funnel  # noqa: E402

FDATA = copy.deepcopy(CDATA)
FDATA["search"]["counts"] = {
    "discover": {"rows_in_file": 20, "in_area": 15, "outside_area": 5, "companies": 12, "source_files": ["a.csv", "b.csv"]},
    "find_websites": {"searched": 4, "found": 3, "looked_for_recently": 1, "set_aside_old_npri": 2},
    "read_pages": {"companies_with_website": 10, "readable": 8, "not_readable": 2},
    "classify": {"sent": 8, "bad_ai_reply": 1, "already_classified": 1, "verdicts": {"formulator": 5, "other": 2}}}
FDATA["spend_by_service"] = {"brave": {"calls": 4, "actual_usd": 0.02, "open_holds_usd": 0},
                             "gemini-3-8-flash": {"calls": 7, "actual_usd": 0.03, "open_holds_usd": 0}}
FDATA["spend"] = {"calls": 11, "actual_usd": 0.05, "open_holds_usd": 0, "committed_usd": 0.05}
fb = ex.build(copy.deepcopy(FDATA), PROFILE)
fs = funnel.stages(FDATA, fb)
st = {s["stage"]: s for s in fs}
r.check("ten stages, in order", [s["stage"] for s in fs] == funnel.STAGES, str([s["stage"] for s in fs]))
r.check("the run's counts: 20 rows, 15 in the area (of 20), 12 companies, 10 with a website, 8 readable",
        [(st[k]["count"], st[k]["of"]) for k in funnel.STAGES[:5]] == [(20, None), (15, 20), (12, 15), (10, 12), (8, 10)],
        str([(st[k]["count"], st[k]["of"]) for k in funnel.STAGES[:5]]))
r.check("classified counts this run's verdicts (8 sent, 1 bad reply: 7), then 5 formulators of those 7 "
        "(code review, 16 Nov 2026)",
        (st["Classified"]["count"], st["Formulators"]["count"], st["Formulators"]["of"]) == (7, 5, 7),
        str((st["Classified"]["count"], st["Formulators"]["count"], st["Formulators"]["of"])))
r.check("the earlier-judged company and the bad reply are named in the note, not counted",
        "1 judged in an earlier search (not counted here)" in st["Classified"]["note"]
        and "1 bad AI replies (not counted)" in st["Classified"]["note"], st["Classified"]["note"])
NOF = copy.deepcopy(FDATA)
NOF["search"]["counts"]["classify"] = {"sent": 0, "already_classified": 3, "verdicts": {}}
nst = {s["stage"]: s for s in funnel.stages(NOF, fb)}
r.check("classify ran but judged no formulator: Classified and Formulators are 0, never 'not run' (code review)",
        (nst["Classified"]["count"], nst["Formulators"]["count"], nst["Leads (as exported now)"]["of"]) == (0, 0, 0),
        str((nst["Classified"]["count"], nst["Formulators"]["count"], nst["Leads (as exported now)"]["of"])))
r.check("cost by stage: Brave on 'With a website', Gemini on 'Classified', the free stages 0",
        (st["With a website"]["cost_usd"], st["Classified"]["cost_usd"], st["Source rows read"]["cost_usd"],
         st["Contacts listed"]["cost_usd"]) == (0.02, 0.03, 0.0, 0.0), str(fs))
r.check("the export's own counts: 4 Leads (of 5 formulators), 2 with a contact, 4 contacts listed",
        (st["Leads (as exported now)"]["count"], st["Leads (as exported now)"]["of"],
         st["Leads with a contact listed"]["count"], st["Contacts listed"]["count"]) == (4, 5, 2, 4))
r.check("contacts by group and email status ('size unknown' counted with its group)",
        st["Contacts listed"]["note"].startswith("technical 2, purchasing 1, owner 1; email verified 2, unverified 1, none 1"),
        st["Contacts listed"]["note"])
r.check("the website note names Brave's searches, earlier searches and old NPRI facilities",
        st["With a website"]["note"] == "Brave searched 4, found 3 in this run; 1 looked for in an earlier search; "
        "2 old NPRI-only facilities not looked for", st["With a website"]["note"])
tot = dict(funnel.totals(FDATA, fb))
r.check("totals: spend 0.05; per classified company 0.007143, per lead and per contact 0.0125",
        (tot["Spend, actual (US$)"], tot["Cost per classified company (US$)"], tot["Cost per lead (US$)"],
         tot["Cost per contact listed (US$)"]) == (0.05, 0.007143, 0.0125, 0.0125), str(tot))
tr = funnel.rows(FDATA, fb)
r.check("table rows: count, share of the stage before, cost", tr[1][:4] == ["In the search area", 15, "75%", ""], str(tr[1]))
TDATA = copy.deepcopy(DATA)
TDATA["search"]["counts"], TDATA["spend"], TDATA["spend_by_service"] = {}, None, None
TDATA["companies"] = []
tb = ex.build(copy.deepcopy(TDATA), PROFILE)
tst = {s["stage"]: s for s in funnel.stages(TDATA, tb)}
r.check("a run with no stage counts (a test run): the run's stages are 'not run', never 0",
        all(tst[k]["count"] is None for k in funnel.STAGES[:7])
        and [x[1] for x in funnel.rows(TDATA, tb)][:7] == ["not run"] * 7)
r.check("no lead or contact: cost per lead and per contact are none, not a division by zero",
        dict(funnel.totals(TDATA, tb))["Cost per lead (US$)"] is None
        and dict(funnel.totals(TDATA, tb))["Cost per contact listed (US$)"] is None)

print("Attribution:")
lines = ex.attribution(DATA)
r.check("the Open Government Licence line, the Statistics Canada line and each ODB provider",
        lines[0] == ex.OGL and lines[1] == ex.STATCAN
        and "Includes information from City of Testville (test licence)." in lines, str(lines))
r.check("a line for Daniel's call list", any("call list" in x for x in lines))

print("The .xlsx file:")
from openpyxl import load_workbook  # noqa: E402
with tempfile.TemporaryDirectory() as tmp:
    tmp = Path(tmp)
    xlsx, clay_path, _ = ex.export(copy.deepcopy(DATA), PROFILE, tmp, "2026-11-11")
    r.check("named <date>-<profile>-search-<id>.xlsx and <date>-search-<id>-clay-input.csv",
            xlsx.name == "2026-11-11-sample-search-9001.xlsx" and clay_path.name == "2026-11-11-search-9001-clay-input.csv")
    wb = load_workbook(xlsx)
    r.check("five tabs, in order (Funnel added, session 4)",
            wb.sheetnames == ["Leads", "Distributors", "Screened out", "Funnel", "Run log"], str(wb.sheetnames))
    fun = [[c.value for c in row] for row in wb["Funnel"].iter_rows()]
    fhead = next(i for i, row in enumerate(fun) if row[0] == "Stage")
    r.check("Funnel tab: the header, then the ten stages ('In the area' 13 from the made-up run log)",
            fun[fhead] == funnel.COLUMNS and [row[0] for row in fun[fhead + 1:fhead + 11]] == funnel.STAGES
            and fun[fhead + 2][1] == 13, str(fun[fhead:fhead + 3]))
    for ws in wb.worksheets:
        top = [ws.cell(row=i, column=1).value for i in range(1, 8)]
        r.check(f"{ws.title}: 'Not yet gate-checked' and the attribution lines at the top",
                ex.NOT_CHECKED in top and ex.OGL in top and ex.STATCAN in top)
    ws = wb["Leads"]
    head = next(i for i in range(1, 20) if ws.cell(row=i, column=1).value == "Rank")
    r.check("Leads: the header row is the Leads columns", [c.value for c in ws[head]] == ex.LEADS_COLUMNS)
    r.check("Leads: first data row is rank 1, company 12",
            ws.cell(row=head + 1, column=1).value == 1 and ws.cell(row=head + 1, column=34).value == 12)
    col = {name: i + 1 for i, name in enumerate(ex.LEADS_COLUMNS)}
    revenue = ws.cell(row=head + 1, column=col["Revenue"])
    r.check("a missing value is a blank grey cell", revenue.value is None and revenue.fill.fgColor.rgb.endswith("E7E6E6"))
    account = ws.cell(row=head + 4, column=col["Company"])
    r.check("the existing account's row is highlighted", account.value == "Imaginary Paint Works (made up)"
            and account.fill.fgColor.rgb.endswith("FFF2CC"))
    log = {row[0].value: row[1].value for row in wb["Run log"].iter_rows() if len(row) > 1 and row[0].value}
    r.check("Run log: the search id, the spend and the do-not-contact count",
            log.get("search_id") == 9001 and log.get("Spend, actual (US$)") == 0.02
            and log.get("Export: left out, now on the do-not-contact list") == 2, str(log)[:300])
    r.check("Run log: the possible-duplicates line ('none' here)",
            log.get("Export: possible duplicates (same name on .ca and .com), for a hand check") == "none")
    with open(clay_path, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    r.check("the Clay file has a header row and the three rows", [x["company_id"] for x in rows] == ["12", "1", "2"])
    first = xlsx.read_bytes()
    xlsx2, clay2, _ = ex.export(copy.deepcopy(DATA), PROFILE, tmp, "2026-11-11")
    r.check("a second export on the same date never overwrites: it gets -2 on both files",
            xlsx2.name == "2026-11-11-sample-search-9001-2.xlsx" and clay2.name == "2026-11-11-search-9001-2-clay-input.csv"
            and xlsx.read_bytes() == first, f"{xlsx2.name} {clay2.name}")
    r.check("no partial file left behind", not list(tmp.glob("*.partial")))

print("Agreement check:")
tracker = [{"key": "band coatings made up", "company": "Band Coatings (made up)", "stage": "New"},
           {"key": "quiet colours made up", "company": "Quiet Colours (made up)", "stage": "Customer"},
           {"key": "missing from search made up", "company": "Missing (made up)", "stage": "New"}]
data = copy.deepcopy(DATA)
data["companies"][4]["sources"].append(src("call_list", "resale supply made up"))   # a distributor on the tracker
data["companies"][8]["sources"].append(src("call_list", "not yet read made up"))    # no verdict, on the tracker
tracker += [{"key": "resale supply made up", "company": "Resale Supply (made up)", "stage": "New"},
            {"key": "not yet read made up", "company": "Not Yet Read (made up)", "stage": "New"}]
rows, counts = ag.compare(tracker, data, PROFILE)
cat = {x["company"]: x["category"] for x in rows}
r.check("on the tracker and a tool target: both_target", cat["Band Coatings (made up)"] == "both_target")
r.check("every Stage counts as a target (Daniel, 10 Nov 2026): a Customer too",
        cat["Quiet Colours (made up)"] == "both_target")
r.check("the tool routes it elsewhere: tool_says_not", cat["Resale Supply (made up)"] == "tool_says_not")
r.check("no verdict: tool_no_verdict", cat["Not Yet Read (made up)"] == "tool_no_verdict")
r.check("not among the search's companies: not_in_search", cat["Missing (made up)"] == "not_in_search")
r.check("a Stage named as not a target: daniel_says_not",
        {x["company"]: x["category"] for x in ag.compare(tracker, data, PROFILE, {"Customer"})[0]}
        ["Quiet Colours (made up)"] == "daniel_says_not")
r.check("tool targets not on the tracker are new finds (companies 2 and 12; the do-not-contact ones count too)",
        counts["new_finds"] == 4 and {x["company_id"] for x in rows if x["category"] == "new_find"} == {2, 10, 11, 12},
        str(counts))
r.check("whether the public sources found it too", {x["company"]: x["public_sources_found_it"] for x in rows}
        ["Band Coatings (made up)"] == "yes" and {x["company"]: x["public_sources_found_it"] for x in rows}
        ["Quiet Colours (made up)"] == "no")
r.check("judged counts only companies with a verdict on both sides", counts["judged"] == 3, str(counts))

sys.exit(r.finish())
