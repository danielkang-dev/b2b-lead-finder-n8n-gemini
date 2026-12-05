#!/usr/bin/env python3
"""Title groups and the slot rule, offline (MVP session 3 step 4, 11 Nov 2026): no database, no network.

1. scripts/titles.py on the sample profile's approved variants (phase0/2026-10-19-title-variants-draft.md,
   gate 0): the draft's own examples land in their group; excluded words win; "Vice President" alone is no
   group; "Chemist" counts only as the whole title (seniority words aside); "Principal" alone is the owner,
   "Principal Chemist" is technical; titles the draft left out (Plant Manager, Country Manager and the like)
   are no group; group order decides a title that names two.
2. scripts/slots.py on every case in tests/slots.json (the same table tests/check_fixtures.py works out on its
   own), with the sample profile's contact groups, so the real code and the independent rule must agree.
3. in_known_group() by the company's own websites.

Usage:  python3 tests/title_cases.py        Exit 0 = every case passed. Standard library only.
"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "tests"))

from leadgen_test_lib import Results  # noqa: E402
import slots  # noqa: E402
import titles  # noqa: E402

r = Results("Title groups and the slot rule (offline)")
SAMPLE = json.loads((ROOT / "profiles" / "sample.json").read_text(encoding="utf-8"))

T, P, O = "technical", "purchasing", "owner"
CASES = [
    # The draft's "covers, for example" column, technical
    ("Technical Director", T), ("Director, Technical", T), ("Technical Director, Coatings", T),
    ("Director of Technical Services", T), ("Technical Services Manager", T), ("Manager, Technical", T),
    ("VP Technical", T), ("Vice President, Technology", T), ("CTO", T), ("R&D Director", T),
    ("Director of R&D", T), ("R & D Manager", T), ("R&D Chemist", T), ("VP Research and Development", T),
    ("Head of R&D", T), ("Director of Research", T), ("Senior Research Chemist", T), ("Lab Manager, Coatings", T),
    ("Laboratory Supervisor", T), ("Senior Formulation Chemist", T), ("Coatings Formulator", T),
    ("Product Development Chemist", T), ("Colour Chemist", T), ("QC Manager", T), ("QC Lab Manager", T),
    ("Quality Control Manager", T), ("Plant Chemist", T), ("Sr. Lab Mgr", T),
    # "Chemist" as the whole title, seniority words aside
    ("Chemist", T), ("Senior Chemist", T), ("Principal Chemist", T), ("Lead Chemist", T),
    # purchasing
    ("Purchasing Manager", P), ("Manager, Purchasing", P), ("Director of Purchasing", P), ("Senior Buyer", P),
    ("Raw Materials Buyer", P), ("Strategic Sourcing Manager", P), ("Supply Chain Manager", P),
    ("Materials Manager", P), ("Chief Procurement Officer", P), ("Procurement Specialist", P),
    # owner
    ("Owner", O), ("Co-Owner", O), ("Co-Founder", O), ("Founder and President", O), ("President & CEO", O),
    ("CEO", O), ("GM", O), ("Vice President and General Manager", O), ("Managing Director", O),
    ("Principal", O), ("Proprietor", O),
    # group order: the first group wins
    ("President and Technical Director", T),
    # no group: excluded words win, left out at gate 0, too vague, or another "... Chemist"
    ("Vice President", None), ("VP", None), ("Sales Manager", None), ("Technical Sales Manager", None),
    ("Supply Chain and Logistics Manager", None), ("Key Account Manager", None), ("Assistant to the President", None),
    ("Former Lab Manager", None), ("Co-op Student, Lab", None), ("Marketing Director", None), ("IT Manager", None),
    ("Plant Manager", None), ("Country Manager", None), ("Operations Manager", None), ("Innovation Manager", None),
    ("Technical Service Representative", None), ("Analytical Chemist", None), ("", None), (None, None),
    # Daniel's sorting of the first real import's titles (13 Nov 2026)
    ("Quality Manager", T), ("Regional Quality Manager", T), ("Quality Assurance Supervisor", T),
    ("Directeur technique", T), ("Director of Technology", T), ("Propriétaire entreprise", O),
    ("Technical Director for Sales Support", T),  # hand_sorted: the whole title, though it holds "sales"
    ("Technical Director of Sales", None),  # not on hand_sorted: "sales" still wins
    ("Category Leader", None), ("Branch Manager", None), ("Commercial Branch Manager", None),
    ("Sales Representative", None), ("Logistics Manager", None), ("Technical Support Operations Manager", None),
    ("Vice President Sales & Operations", None),
]

print("Evening out:")
forms = SAMPLE["title_matching"]["short_forms"]
r.check("'Sr. R&D Mgr' reads 'senior research and development manager'",
        titles.even_out("Sr. R&D Mgr", forms) == "senior research and development manager",
        titles.even_out("Sr. R&D Mgr", forms))
r.check("'VP, Technical' reads 'vice president technical'; 'QC' reads 'quality control'",
        titles.even_out("VP, Technical", forms) == "vice president technical"
        and titles.even_out("QC", forms) == "quality control")
r.check("a short form counts only as a whole word ('GMP Specialist' keeps 'gmp')",
        titles.even_out("GMP Specialist", forms) == "gmp specialist", titles.even_out("GMP Specialist", forms))

print("Titles to groups (sample profile, approved variants):")
wrong = []
for title, expected in CASES:
    got, why = titles.match(title, SAMPLE)
    if got != expected:
        wrong.append(f"{title!r}: expected {expected}, got {got} ({why})")
r.check(f"all {len(CASES)} titles land where the approved list says", not wrong, "; ".join(wrong))
r.check("an excluded word says which one", titles.match("Technical Sales Manager", SAMPLE)[1] == "excluded: sales")
r.check("every profile title lands in its own group",
        all(titles.match(t, p)[0] == g["id"] for p in (SAMPLE,) for g in p["contact_groups"] for t in g["titles"]))

print("The slot rule (scripts/slots.py on tests/slots.json):")
table = json.loads((ROOT / "tests" / "slots.json").read_text(encoding="utf-8"))
groups = SAMPLE["contact_groups"]
for case in table["cases"]:
    found = case["found"]
    contacts = ([{"title_group": T, "k": i} for i in range(found[T])] + [{"title_group": P, "k": i} for i in range(found[P])]
                + [{"title_group": O, "k": i} for i in range(found[O])])
    bad = []
    for n in range(1, 6):
        got = slots.pick(contacts, n, case["employees"], case["known_group"], groups)
        counts = {g: sum(1 for c in got["picked"] if c["title_group"] == g) for g in (T, P, O)}
        row = {**counts, "empty": got["empty"], "owner_size_unknown": O in got["size_unknown"]}
        if row != case["expected"][str(n)]:
            bad.append(f"n = {n}: {row}")
    r.check(f"{case['name']}", not bad, "; ".join(bad))
got = slots.pick([{"title_group": T, "k": 1}, {"title_group": T, "k": 2}, {"title_group": P, "k": 3}], 2, 30, False, groups)
r.check("inside a group, contacts keep the order they were found in; reserved slots come first",
        [c["k"] for c in got["picked"]] == [1, 3], str(got["picked"]))
no_rule = [dict(g, when_headcount_unknown=None) if g["id"] == O else g for g in groups]
got = slots.pick([{"title_group": O}], 3, None, False, no_rule)
r.check("with no rule for unknown headcount, the owner isn't listed and the rule shows as pending",
        not got["picked"] and got["rule_pending"] == {O}, str(got))
try:
    slots.pick([], 0, 30, False, groups)
    r.check("n below 1 is refused", False)
except ValueError:
    r.check("n below 1 is refused", True)

print("Known groups:")
r.check("a company is in a known group by any of its own websites (a merged record's too)",
        slots.in_known_group(["oldname.example", "bigparent.example"], SAMPLE)
        and not slots.in_known_group(["independent.example"], SAMPLE) and not slots.in_known_group([], SAMPLE))

sys.exit(r.finish())
