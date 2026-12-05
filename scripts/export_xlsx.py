"""MVP session 2 step 4: one .xlsx per search, plus the Clay input file. Prints counts only.

Usage:  .venv/bin/python scripts/export_xlsx.py <search_id>

Writes, never overwriting (both in the git-ignored data/exports/; a second export the same day gets -2, -3 ...):
  <date>-<profile>-search-<id>.xlsx      contract section 6's five tabs: Leads, Distributors, Screened out,
                                          Funnel (session 4, scripts/funnel.py), Run log. Opens in Google Sheets.
  <date>-search-<id>-clay-input.csv      Leads companies with a website, except call-tracker companies that
                                          already have a named contact (Daniel, 10 Nov 2026): name, domain,
                                          city, company_id, on the call tracker (yes or no).

How it works:
  - Reads the database as leadgen_read inside BEGIN READ ONLY ... ROLLBACK (the same locks as
    scripts/db_read.sh): one query for the search, its companies, their sources and current verdicts
    (Daniel's own verdicts rank above Gemini's: current_verdicts), its spend, and the do-not-contact list.
  - The do-not-contact list is re-checked right before writing (open item 17): a company whose website or
    main phone is on it now is left out of every tab and the Clay file, and counted in the Run log.
  - Routing follows the profile: verdict_routing, then for a formulator its fit segment's route (powder
    coating goes to Screened out). No verdict (no website, unreadable, the cap) goes to Screened out with
    the stage's reason, and the source's street address and postal code.
  - A formulator or distributor verdict whose evidence page isn't on one of the company's own websites (its
    own, a subdomain, or a merged duplicate's) goes to Screened out as "Needs review: evidence on another
    website", Daniel's own verdicts excepted (open item 40, 11 Nov 2026). Two companies on the same name with
    .ca and .com are flagged in the Run log for a hand check, never merged.
  - Leads are ranked by the profile's fit_score (0 to 100), ties in contract section 7's order.
  - Every tab carries the attribution lines and "Not yet gate-checked" (until v1). Missing values stay
    blank and are greyed; revenue is never estimated. Existing accounts (the profile's domains) are
    highlighted.
  - Leads hold one row per contact (Daniel's Clay and Apollo imports), picked by the slot rule (scripts/slots.py,
    the search's max_contacts_per_company); a company with none keeps one row. Each contact is re-checked against
    do-not-contact right before writing, like the company (open item 17).
"""

import csv
import json
import re
import subprocess
import sys
from collections import Counter
from datetime import date
from pathlib import Path
from urllib.parse import quote_plus, urlsplit

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
EXPORTS = DATA / "exports"
PROFILES = ROOT / "profiles"
TIMEOUT_S = 60
sys.path.insert(0, str(ROOT / "scripts"))

import funnel  # noqa: E402
import slots  # noqa: E402

OGL = "Contains information licensed under the Open Government Licence – Canada."
STATCAN = ("Adapted from Statistics Canada, Open Database of Businesses, version 1.0 (November 2023). "
           "This does not constitute an endorsement by Statistics Canada of this product.")
NOT_CHECKED = "Not yet gate-checked: the tool's verdicts haven't been reviewed (until v1)."
MISSING_NOTE = "A grey blank cell is missing: not found, never estimated."


class Missing:
    """A value that wasn't found: written blank, greyed."""

    def __repr__(self):
        return "MISSING"


MISSING = Missing()

LEADS_COLUMNS = [
    "Rank", "Fit score", "Company", "Existing account", "Ownership", "Segment", "Fit", "Likely product fit",
    "Employees", "Revenue", "City", "Province", "Country", "Website", "Main phone", "Distance (km)",
    "On call tracker", "Named contact on tracker",
    "Person", "Title", "Title group", "Email", "Email status", "Direct phone", "LinkedIn search",
    "Formulator evidence (quote)", "Evidence page", "Verdict by", "Where found", "Contact found in",
    "CASL basis", "Date found", "Fit score parts", "company_id", "contact_id"]
PERSON_COLUMNS = ["Person", "Title", "Title group", "Email", "Email status", "Direct phone", "LinkedIn search",
                  "Contact found in", "CASL basis", "contact_id"]
DISTRIBUTOR_COLUMNS = ["Company", "City", "Province", "Website", "Main phone", "Segment", "Evidence (quote)",
                       "Evidence page", "Verdict by", "Where found", "On call tracker", "company_id", "contact_id"]
SCREENED_COLUMNS = ["Company", "Reason", "Verdict", "Segment", "City", "Street address (source)",
                    "Postal code (source)", "Website", "Where found", "Evidence (quote)", "Evidence page",
                    "On call tracker", "company_id", "contact_id"]
CLAY_COLUMNS = ["company_name", "domain", "city", "company_id", "on_call_tracker"]


# ---------------------------------------------------------------------------------------------------------
# Reading the database
# ---------------------------------------------------------------------------------------------------------

QUERY = """
WITH s AS (SELECT * FROM searches WHERE search_id = {sid}),
ctr AS (SELECT c.latitude, c.longitude FROM centres c, s WHERE c.name = s.centre),
st AS (SELECT DISTINCT ON (surviving_company(x.company_id))
              surviving_company(x.company_id) AS company_id, x.stage, x.state, x.reason
         FROM stage_status x, s
        WHERE x.search_id = s.search_id
        -- two rows for one company after a merge: the survivor's own row speaks for it (0008)
        ORDER BY surviving_company(x.company_id), (x.company_id = surviving_company(x.company_id)) DESC,
                 (x.state = 'set_aside') DESC, x.updated_at DESC),
merged AS (SELECT m.company_id, surviving_company(m.company_id) AS survivor FROM companies m WHERE m.merged_into IS NOT NULL),
co AS (
  SELECT st.company_id, st.stage, st.state, st.reason,
         c.name, c.domain, c.main_phone, c.city, c.province, c.country, c.employees, c.revenue,
         c.revenue_currency, c.ownership,
         v.verdict, v.segment, v.decided_how, v.decided_by, v.quote, v.page_url, v.human_note,
         -- the company's own websites: its own and those of companies merged into it (open item 40)
         to_jsonb(g.doms) AS own_domains,
         -- and its main phones, its own and those of companies merged into it (for the do-not-contact re-check)
         to_jsonb(g.phones) AS own_phones,
         -- its contacts, and their own records' too, best first inside a title group (verified email, then any
         -- email, then the oldest); each re-checked against do-not-contact now (open item 17), the way
         -- save_contact() checks it (0010)
         (SELECT jsonb_agg(jsonb_build_object(
                   'contact_id', k.contact_id, 'full_name', k.full_name, 'title', k.title,
                   'title_group', k.title_group, 'email', k.email, 'email_status', k.email_status,
                   'direct_phone', k.direct_phone, 'direct_phone_ext', k.direct_phone_ext, 'source', k.source,
                   'casl_basis', k.casl_basis,
                   'first_found', to_char(k.first_found_at AT TIME ZONE 'America/Toronto', 'YYYY-MM-DD'),
                   'blocked', CASE
                     WHEN EXISTS (SELECT 1 FROM do_not_contact d WHERE d.email = k.email)
                       THEN 'email on the do-not-contact list'
                     WHEN EXISTS (SELECT 1 FROM do_not_contact d WHERE d.phone = k.direct_phone
                                    AND (d.phone_ext IS NULL OR d.phone_ext = k.direct_phone_ext))
                       THEN 'direct phone on the do-not-contact list'
                     WHEN EXISTS (SELECT 1 FROM do_not_contact d WHERE d.person_name_key = k.name_key
                                    AND (company_name_core(d.company_name) = ANY (nm.names)
                                         OR d.company_domain::text = ANY (g.doms)
                                         OR d.company_domain::text = split_part(k.email, '@', 2)))
                       THEN 'person on the do-not-contact list'
                     WHEN EXISTS (SELECT 1 FROM do_not_contact d WHERE d.domain::text = split_part(k.email, '@', 2))
                       THEN 'email domain on the do-not-contact list' END)
                 ORDER BY (k.email_status = 'verified') DESC, (k.email IS NOT NULL) DESC, k.contact_id)
            FROM contacts k WHERE k.company_id = ANY (g.ids)) AS contacts,
         (SELECT round(min(distance_km(ctr.latitude, ctr.longitude, cs.latitude, cs.longitude)), 1)
            FROM company_sources cs, ctr
           WHERE surviving_company(cs.company_id) = st.company_id) AS distance_km,
         (SELECT jsonb_agg(jsonb_build_object(
                   'source', cs.source, 'record', cs.source_record_id, 'street', cs.street, 'city', cs.city,
                   'postal_code', cs.postal_code, 'detail', cs.source_detail,
                   'employees_low', cs.employees_low, 'employees_high', cs.employees_high,
                   'named_contact', cs.named_contact,
                   'first_found', to_char(cs.first_found_at AT TIME ZONE 'America/Toronto', 'YYYY-MM-DD'))
                 ORDER BY cs.source, cs.source_record_id)
            FROM company_sources cs
           WHERE surviving_company(cs.company_id) = st.company_id) AS sources
    FROM st
    JOIN companies c ON c.company_id = st.company_id
    LEFT JOIN current_verdicts v ON v.company_id = st.company_id AND v.profile = (SELECT profile FROM s)
    -- the company and every record merged into it: ids and websites, then every name it's known by
    CROSS JOIN LATERAL (
      SELECT array_agg(x.company_id) AS ids, array_agg(x.domain::text) FILTER (WHERE x.domain IS NOT NULL) AS doms,
             array_agg(x.main_phone::text) FILTER (WHERE x.main_phone IS NOT NULL) AS phones
        FROM companies x
       WHERE x.company_id = st.company_id OR x.company_id IN (SELECT m.company_id FROM merged m WHERE m.survivor = st.company_id)) g
    CROSS JOIN LATERAL (
      SELECT array_agg(DISTINCT y.n) AS names
        FROM (SELECT company_name_core(x.name) AS n FROM companies x WHERE x.company_id = ANY (g.ids)
              UNION SELECT company_name_core(cs.name_as_found) FROM company_sources cs WHERE cs.company_id = ANY (g.ids)) y) nm)
SELECT jsonb_build_object(
  'search', (SELECT to_jsonb(s) FROM s),
  'spend', (SELECT to_jsonb(sp) FROM search_spend sp, s WHERE sp.search_id = s.search_id),
  'spend_by_service', (SELECT jsonb_object_agg(q.service, jsonb_build_object('calls', q.calls,
                                 'actual_usd', q.actual_usd, 'open_holds_usd', q.open_holds_usd))
                         FROM (SELECT sp.service, count(*) AS calls, coalesce(sum(a.cost_usd), 0) AS actual_usd,
                                      coalesce(sum(sp.hold_usd) FILTER (WHERE a.spend_id IS NULL), 0) AS open_holds_usd
                                 FROM spend sp
                                 JOIN s ON s.search_id = sp.search_id
                                 LEFT JOIN spend_actual a ON a.spend_id = sp.spend_id
                                GROUP BY sp.service) q),
  'companies', coalesce((SELECT jsonb_agg(to_jsonb(co) ORDER BY co.company_id) FROM co), '[]'::jsonb),
  'dnc', jsonb_build_object(
           'domains', coalesce((SELECT jsonb_agg(d.domain) FROM do_not_contact d WHERE d.domain IS NOT NULL), '[]'::jsonb),
           'phones', coalesce((SELECT jsonb_agg(d.phone) FROM do_not_contact d
                                WHERE d.phone IS NOT NULL AND d.phone_ext IS NULL), '[]'::jsonb)),
  'read_at', to_char(now() AT TIME ZONE 'America/Toronto', 'YYYY-MM-DD HH24:MI'))
"""


def fetch(search_id):
    """Everything the export needs for one search, read-only. Raises RuntimeError on any failure."""
    if not isinstance(search_id, int) or search_id < 1:
        raise ValueError("the search id must be a whole number")
    cmd = ["docker", "compose", "exec", "-T", "postgres", "psql", "-X", "-q", "-t", "-A", "-v", "ON_ERROR_STOP=1",
           "-U", "leadgen_read", "-d", "leadgen", "-c", "BEGIN READ ONLY", "-c", QUERY.format(sid=search_id),
           "-c", "ROLLBACK"]
    out = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=TIMEOUT_S)
    if out.returncode != 0:
        raise RuntimeError(f"the database read failed: {out.stderr.strip()[:300]}")
    line = next((x for x in out.stdout.splitlines() if x.startswith("{")), None)
    if not line:
        raise RuntimeError("the database read gave nothing back")
    data = json.loads(line)
    if not data.get("search"):
        raise RuntimeError(f"there's no search {search_id}")
    return data


# ---------------------------------------------------------------------------------------------------------
# The rules (plain functions: tests/export_cases.py runs them on made-up rows)
# ---------------------------------------------------------------------------------------------------------

def headcount(c):
    """(number for scoring or None, text to show). The exact number, else the middle of a source's band."""
    if c.get("employees") is not None:
        return c["employees"], str(c["employees"])
    for s in c.get("sources") or []:
        lo, hi = s.get("employees_low"), s.get("employees_high")
        if lo is not None and hi is not None:
            return (lo + hi) / 2, (f"{lo}" if lo == hi else f"{lo} to {hi}") + f" ({s['source'].upper()} band)"
    return None, "unknown"


def fit_segment(c, profile):
    """The formulator's fit segment (a dict from fit_segments), or None when its segment is several or not
    stated. Raises ValueError for a segment the profile doesn't map (the reply check should make that
    impossible; never guessed)."""
    mapping = {m["segment"]: m["fit_segment"] for m in profile["classifier_segments"]}
    seg = c.get("segment") or "not stated"
    seg = seg.replace("_", " ") if seg.replace("_", " ") in mapping else seg
    if seg not in mapping:
        raise ValueError(f"company {c['company_id']}: segment '{seg}' isn't in the profile's classifier_segments")
    fid = mapping[seg]
    return next(f for f in profile["fit_segments"] if f["id"] == fid) if fid else None


def fit_score(c, profile):
    """(score 0 to 100, parts text) for a Leads company."""
    fs = profile["fit_score"]
    fit = fit_segment(c, profile)
    by_fit = {b["fit"]: b["score"] for b in fs["segment"]["by_fit"]}
    seg = by_fit[fit["fit"]] if fit else fs["segment"]["not_stated"]
    n, _ = headcount(c)
    if n is None:
        head = fs["headcount"]["unknown"]
    else:
        head = next(b["score"] for b in fs["headcount"]["bands"]
                    if n >= b["from"] and (b["to"] is None or n <= b["to"] + 0.5))
    own = fs["ownership"].get(c.get("ownership") or "unknown", fs["ownership"]["unknown"])
    d = c.get("distance_km")
    dist = fs["distance"]["unknown"] if d is None else next(
        b["score"] for b in fs["distance"]["bands"] if b["up_to_km"] is None or d <= b["up_to_km"])
    return seg + head + own + dist, f"segment {seg}, headcount {head}, ownership {own}, distance {dist}"


def bare_host(value):
    """A web address's or domain's host, lower case, without a leading www."""
    host = urlsplit(value if "//" in value else f"//{value}").hostname or ""
    return host.lower().rstrip(".").removeprefix("www.")


def evidence_elsewhere(c):
    """The evidence page's host when it isn't on one of the company's own websites (its own, a subdomain of
    one, or a website of a company merged into it), else None. Daniel's own verdicts aren't checked: his call
    stands (open item 40, Daniel, 11 Nov 2026)."""
    if c.get("decided_how") == "human" or not c.get("page_url"):
        return None
    host = bare_host(c["page_url"])
    own = {bare_host(d) for d in (c.get("own_domains") or ([c["domain"]] if c.get("domain") else []))}
    if any(host == d or host.endswith(f".{d}") for d in own if d):
        return None
    return host or c["page_url"]


def route(c, profile):
    """(tab, reason): tab is leads, distributors or screened_out."""
    v = c.get("verdict")
    if not v:
        why = c.get("reason") if c.get("state") == "set_aside" and c.get("reason") else "not classified in this search"
        return "screened_out", f"no verdict: {why}"
    rule = next(r for r in profile["verdict_routing"] if r["verdict"] == v)
    if v == "unclear":
        return "screened_out", "Needs review"
    if v in ("formulator", "distributor"):
        elsewhere = evidence_elsewhere(c)
        if elsewhere:
            return "screened_out", f"Needs review: evidence on another website ({elsewhere})"
    if v == "formulator":
        fit = fit_segment(c, profile)
        if fit and fit["route"] != "leads":
            return fit["route"], f"formulator, {fit['label']}: {fit['fit'].replace('_', ' ')} ({fit['note']})"
        return "leads", ""
    return rule["route"], f"{v}: {rule['note']}"


def where_found(c):
    parts = []
    for s in c.get("sources") or []:
        detail = s.get("detail") or ""
        if s["source"] == "npri":
            m = re.search(r"last report (\d{4})", detail)
            parts.append(f"NPRI (last report {m.group(1)})" if m else "NPRI")
        elif s["source"] == "odb":
            m = re.match(r"ODB, from (.+?) \(", detail)
            parts.append(f"ODB ({m.group(1)})" if m else "ODB")
        elif s["source"] == "call_list":
            parts.append("Daniel's call list")
        else:
            parts.append(s["source"])
    return "; ".join(dict.fromkeys(parts)) or MISSING


def on_tracker(c):
    return any(s["source"] == "call_list" for s in c.get("sources") or [])


def named_on_tracker(c):
    return any(s["source"] == "call_list" and s.get("named_contact") for s in c.get("sources") or [])


def first_source_value(c, key):
    return next((s[key] for s in c.get("sources") or [] if s.get(key)), MISSING)


def blocked(c, dnc):
    """The reason a company is on the do-not-contact list now, or None. Every website and main phone of the
    company counts: its own and those of the companies merged into it (code review, 16 Nov 2026), the way
    save_contact() treats the merge group (0010)."""
    doms = {bare_host(d) for d in (c.get("own_domains") or []) + ([c["domain"]] if c.get("domain") else [])}
    if doms & {bare_host(d) for d in dnc.get("domains") or []}:
        return "website on the do-not-contact list"
    phones = set(c.get("own_phones") or []) | ({c["main_phone"]} if c.get("main_phone") else set())
    if phones & set(dnc.get("phones") or []):
        return "main phone on the do-not-contact list"
    return None


def rank_key(c):
    """Contract section 7 after the fit score: independents (and unknown) before multinationals, then
    employees largest first (unknown last), revenue largest first, country, province, city."""
    n, _ = headcount(c)
    return (-c["_score"], 1 if c.get("ownership") == "multinational" else 0,
            (0, -n) if n is not None else (1, 0), -(c.get("revenue") or -1),
            c.get("country") or "", c.get("province") or "", c.get("city") or "", c.get("name") or "",
            c["company_id"])


def ca_com_pairs(companies):
    """Possible duplicates for a hand check: two companies whose websites are the same name on .ca and .com.
    Flagged only, never merged (P12; Daniel, 11 Nov 2026)."""
    by_stem = {}
    for c in companies:
        d = bare_host(c.get("domain") or "")
        for tld in (".ca", ".com"):
            if d.endswith(tld) and len(d) > len(tld):
                by_stem.setdefault(d[: -len(tld)], {}).setdefault(tld, []).append(c)
    pairs = []
    for stem, found in sorted(by_stem.items()):
        for a in found.get(".ca", []):
            for b in found.get(".com", []):
                pairs.append(f"{stem}.ca (company {a['company_id']}) and {stem}.com (company {b['company_id']})")
    return pairs


def contacts_for(c, n, profile):
    """(contacts to list, in slot order; how many were left out for do-not-contact). A contact on the
    do-not-contact list now is never listed (open item 17). The slot rule (docs/CONTRACT.md section 8, P18)
    is scripts/slots.py; the owner at a company of unknown headcount is marked 'size unknown'."""
    found = c.get("contacts") or []
    usable = [k for k in found if not k.get("blocked")]
    own = c.get("own_domains") or ([c["domain"]] if c.get("domain") else [])
    n_head, _ = headcount(c)
    got = slots.pick(usable, n, n_head, slots.in_known_group(own, profile), profile["contact_groups"])
    picked = [dict(k, _size_unknown=k.get("title_group") in got["size_unknown"]) for k in got["picked"]]
    return picked, len(found) - len(usable)


def person_columns(k, c):
    """The person columns for one contact, or blank ones for a company row with no contact."""
    if k is None:
        return {col: "" for col in PERSON_COLUMNS}
    name = k.get("full_name")
    phone = k.get("direct_phone")
    return {"Person": m(name), "Title": m(k.get("title")),
            "Title group": m((k.get("title_group") or "") + (" (size unknown)" if k.get("_size_unknown") else "")),
            "Email": m(k.get("email")), "Email status": k.get("email_status") or "none",
            "Direct phone": m(phone and phone + (f" ext. {k['direct_phone_ext']}" if k.get("direct_phone_ext") else "")),
            "LinkedIn search": m(name and "https://www.linkedin.com/search/results/people/?keywords="
                                 + quote_plus(f"{name} {c['name']}")),
            "Contact found in": m({"clay": "Clay", "apollo": "Apollo"}.get(k.get("source"), k.get("source"))),
            "CASL basis": m((k.get("casl_basis") or "").capitalize()), "contact_id": k["contact_id"]}


def m(value):
    """A value, or MISSING when blank."""
    return MISSING if value is None or value == "" else value


def build(data, profile):
    """The four tabs, the Clay rows and the counts, from fetch()'s data and the profile."""
    accounts = {d for a in profile["existing_accounts"] for d in a["domains"]}
    families = {f["id"]: f["name"] for f in profile["product_families"]}
    dnc = data.get("dnc") or {}
    tabs = {"leads": [], "distributors": [], "screened_out": []}
    dropped = Counter()
    for c in data["companies"]:
        why = blocked(c, dnc)
        if why:
            dropped[why] += 1
            continue
        tab, reason = route(c, profile)
        c = dict(c, _reason=reason)
        if tab == "leads":
            c["_score"], c["_parts"] = fit_score(c, profile)
        tabs[tab].append(c)

    leads = sorted(tabs["leads"], key=rank_key)
    lead_rows, highlight = [], []
    n_slots = data["search"].get("max_contacts_per_company") or 1
    contact_counts = Counter()
    for i, c in enumerate(leads, 1):
        fit = fit_segment(c, profile)
        _, employees = headcount(c)
        likely = ", ".join(families[f] for f in fit["likely_families"]) if fit else ""
        row = {"Rank": i, "Fit score": c["_score"], "Company": c["name"],
               "Existing account": "yes" if c.get("domain") in accounts else "no",
               "Ownership": c.get("ownership") or "ownership unknown",
               "Segment": fit["label"] if fit else "not stated", "Fit": fit["fit"].replace("_", " ") if fit else "not stated",
               "Likely product fit": m(likely), "Employees": employees, "Revenue": m(c.get("revenue")),
               "City": m(c.get("city")), "Province": m(c.get("province")), "Country": m(c.get("country")),
               "Website": m(c.get("domain")), "Main phone": m(c.get("main_phone")),
               "Distance (km)": m(c.get("distance_km")),
               "On call tracker": "yes" if on_tracker(c) else "no",
               "Named contact on tracker": "yes" if named_on_tracker(c) else "no",
               "Formulator evidence (quote)": m(c.get("quote")), "Evidence page": m(c.get("page_url")),
               "Verdict by": "Daniel" if c.get("decided_how") == "human" else m(c.get("decided_by")),
               "Where found": where_found(c), "Date found": m(min((s["first_found"] for s in c.get("sources") or []),
                                                                default=None)),
               "Fit score parts": c["_parts"], "company_id": c["company_id"]}
        picked, left_out = contacts_for(c, n_slots, profile)
        contact_counts["left_out_do_not_contact"] += left_out
        if picked:
            contact_counts["companies_with_contacts"] += 1
        for person in picked or [None]:
            lead_rows.append({**row, **person_columns(person, c)})
            contact_counts["listed"] += 1 if person else 0
            if row["Existing account"] == "yes":
                highlight.append(len(lead_rows) - 1)

    dist_rows = [{"Company": c["name"], "City": m(c.get("city")), "Province": m(c.get("province")),
                  "Website": m(c.get("domain")), "Main phone": m(c.get("main_phone")),
                  "Segment": m(c.get("segment")), "Evidence (quote)": m(c.get("quote")),
                  "Evidence page": m(c.get("page_url")),
                  "Verdict by": "Daniel" if c.get("decided_how") == "human" else m(c.get("decided_by")),
                  "Where found": where_found(c), "On call tracker": "yes" if on_tracker(c) else "no",
                  "company_id": c["company_id"], "contact_id": ""}
                 for c in sorted(tabs["distributors"], key=lambda c: (c["name"], c["company_id"]))]

    screened_rows = [{"Company": c["name"], "Reason": c["_reason"], "Verdict": m(c.get("verdict")),
                      "Segment": m(c.get("segment")), "City": m(c.get("city")),
                      "Street address (source)": first_source_value(c, "street"),
                      "Postal code (source)": first_source_value(c, "postal_code"),
                      "Website": m(c.get("domain")), "Where found": where_found(c),
                      "Evidence (quote)": m(c.get("quote")), "Evidence page": m(c.get("page_url")),
                      "On call tracker": "yes" if on_tracker(c) else "no",
                      "company_id": c["company_id"], "contact_id": ""}
                     for c in sorted(tabs["screened_out"], key=lambda c: (c["_reason"], c["name"], c["company_id"]))]

    clay, seen = [], set()
    for r in lead_rows:  # one row per company
        if r["Website"] is not MISSING and r["Named contact on tracker"] == "no" and r["company_id"] not in seen:
            seen.add(r["company_id"])
            clay.append({"company_name": r["Company"], "domain": r["Website"],
                         "city": "" if r["City"] is MISSING else r["City"], "company_id": r["company_id"],
                         "on_call_tracker": r["On call tracker"]})

    kept = [c for t in tabs.values() for c in t]
    counts = {"leads": len(leads), "lead_rows": len(lead_rows), "distributors": len(dist_rows),
              "screened_out": len(screened_rows), "clay_rows": len(clay), "left_out_do_not_contact": sum(dropped.values()),
              "contacts_listed": contact_counts["listed"], "companies_with_contacts": contact_counts["companies_with_contacts"],
              "contacts_left_out_do_not_contact": contact_counts["left_out_do_not_contact"],
              "possible_duplicates": ca_com_pairs(sorted(kept, key=lambda c: c["company_id"])),
              "screened_out_why": dict(Counter(r["Reason"].split(":")[0] if r["Reason"].startswith("no verdict")
                                               else r["Reason"].split(" (")[0] for r in screened_rows))}
    return {"leads": lead_rows, "leads_highlight": highlight, "distributors": dist_rows,
            "screened_out": screened_rows, "clay": clay, "counts": counts, "dropped": dict(dropped)}


def attribution(data):
    """The attribution lines for the sources this search used."""
    sources = [s for c in data["companies"] for s in c.get("sources") or []]
    lines = []
    if any(s["source"] in ("npri", "odb") for s in sources):
        lines.append(OGL)
    if any(s["source"] == "odb" for s in sources):
        lines.append(STATCAN)
        providers = sorted({re.sub(r"^ODB, from ", "", s.get("detail") or "") for s in sources
                            if s["source"] == "odb" and (s.get("detail") or "").startswith("ODB, from ")})
        lines += [f"Includes information from {p}." for p in providers]
    if any(s["source"] == "call_list" for s in sources):
        lines.append("Includes companies from Daniel's own call list (company details only).")
    return lines


def run_log_rows(data, built, export_name):
    s = data["search"]
    sp = data.get("spend") or {}
    rows = [("search_id", s["search_id"]), ("Profile", s.get("profile")), ("Status", s.get("status")),
            ("Dry run", "yes" if s.get("dry_run") else "no"), ("Test run", "yes" if s.get("is_test") else "no"),
            ("Centre", s.get("centre") or ""), ("Radius (km)", s.get("radius_km") or ""),
            ("Province", s.get("province") or ""), ("Segments", ", ".join(s.get("segments") or [])),
            ("Spend cap asked (US$)", s.get("spend_cap_usd")), ("Started", s.get("started_at")),
            ("Finished", s.get("finished_at") or ""), ("Failure", s.get("failure_summary") or ""),
            ("Spend, actual (US$)", sp.get("actual_usd", 0)), ("Spend, open holds (US$)", sp.get("open_holds_usd", 0)),
            ("Paid calls", sp.get("calls", 0))]
    for service, v in sorted((data.get("spend_by_service") or {}).items()):
        rows.append((f"{service}: calls, actual US$, open holds US$",
                     f"{v['calls']}, {v['actual_usd']}, {v['open_holds_usd']}"))
    rows.append(("Request (as sent)", json.dumps(s.get("request"), ensure_ascii=False)))
    for stage, counts in (s.get("counts") or {}).items():
        rows.append((f"Counts: {stage}", json.dumps(counts, ensure_ascii=False)))
    rows += [("Export: file", export_name), ("Export: read from the database at", data.get("read_at")),
             ("Export: Leads, Distributors, Screened out", f"{built['counts']['leads']}, "
              f"{built['counts']['distributors']}, {built['counts']['screened_out']}"),
             ("Export: left out, now on the do-not-contact list", built["counts"]["left_out_do_not_contact"]),
             ("Export: Clay input rows", built["counts"]["clay_rows"]),
             ("Export: contacts listed, companies with a contact", f"{built['counts']['contacts_listed']}, "
              f"{built['counts']['companies_with_contacts']}"),
             ("Export: contacts left out, now on the do-not-contact list",
              built["counts"]["contacts_left_out_do_not_contact"]),
             ("Export: possible duplicates (same name on .ca and .com), for a hand check",
              "; ".join(built["counts"]["possible_duplicates"]) or "none")]
    return rows


# ---------------------------------------------------------------------------------------------------------
# Writing
# ---------------------------------------------------------------------------------------------------------

def write_xlsx(path, data, built, profile):
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter

    grey = PatternFill("solid", fgColor="E7E6E6")
    yellow = PatternFill("solid", fgColor="FFF2CC")
    s = data["search"]
    where = (f"{s['centre']}, {s['radius_km']} km" if s.get("centre") else s.get("province") or "")
    title = (f"{profile['display_name']}: search {s['search_id']}, {where}, {', '.join(s.get('segments') or [])}"
             + (" (dry run)" if s.get("dry_run") else ""))
    top = [NOT_CHECKED] + attribution(data)

    wb = Workbook()
    wb.remove(wb.active)
    sheets = [("Leads", LEADS_COLUMNS, built["leads"], set(built["leads_highlight"]),
               ["Ranked by fit score (0 to 100). One row per contact, picked by the slot rule (up to "
                f"{s.get('max_contacts_per_company') or 1} a company); a company with no contact keeps one row.",
                "CASL basis 'Vendor' says where an email came from (Clay or Apollo); it isn't consent to email: "
                "see docs/2026-11-11-pipeda-note.md.", MISSING_NOTE, "Highlighted: an existing account."]),
              ("Distributors", DISTRIBUTOR_COLUMNS, built["distributors"], set(), [MISSING_NOTE]),
              ("Screened out", SCREENED_COLUMNS, built["screened_out"], set(), [MISSING_NOTE])]
    for name, columns, rows, marked, notes in sheets:
        ws = wb.create_sheet(name)
        ws.append([f"{title}: {name}"])
        ws["A1"].font = Font(bold=True, size=12)
        for line in top + notes:
            ws.append([line])
        ws.append([])
        ws.append(columns)
        head = ws.max_row
        for cell in ws[head]:
            cell.font = Font(bold=True)
        for i, row in enumerate(rows):
            ws.append(["" if row.get(col) is MISSING else row.get(col, "") for col in columns])
            for k, col in enumerate(columns, 1):
                cell = ws.cell(row=ws.max_row, column=k)
                if row.get(col) is MISSING:
                    cell.fill = grey
                elif i in marked:
                    cell.fill = yellow
        ws.freeze_panes = ws.cell(row=head + 1, column=1)
        for k, col in enumerate(columns, 1):
            ws.column_dimensions[get_column_letter(k)].width = min(48, max(10, len(col) + 2))
    ws = wb.create_sheet("Funnel")  # session 4 step 2: count and cost at each stage (scripts/funnel.py)
    ws.append([f"{title}: Funnel"])
    ws["A1"].font = Font(bold=True, size=12)
    for line in top + ["Stages 1 to 7: this run's own counts and spend. Stages 8 to 10: as exported now "
                       "(later merges, fixes and contact imports included). Contacts cost the tool nothing (Clay "
                       "and Apollo free plans, outside the tool). 'not run': the run didn't reach that stage."]:
        ws.append([line])
    ws.append([])
    ws.append(funnel.COLUMNS)
    for cell in ws[ws.max_row]:
        cell.font = Font(bold=True)
    for row in funnel.rows(data, built):
        ws.append(row)
    ws.append([])
    for label, value in funnel.totals(data, built):
        ws.append([label, "none" if value is None else value])
    for col, width in zip("ABCDE", (30, 10, 12, 12, 100)):
        ws.column_dimensions[col].width = width
    ws = wb.create_sheet("Run log")
    ws.append([f"{title}: Run log"])
    ws["A1"].font = Font(bold=True, size=12)
    for line in top:
        ws.append([line])
    ws.append([])
    ws.append(["Field", "Value"])
    for cell in ws[ws.max_row]:
        cell.font = Font(bold=True)
    for k, v in run_log_rows(data, built, path.name):
        ws.append([k, v])
    ws.column_dimensions["A"].width = 44
    ws.column_dimensions["B"].width = 100
    tmp = path.with_name(path.name + ".partial")
    wb.save(tmp)
    tmp.rename(path)


def write_clay(path, rows):
    tmp = path.with_name(path.name + ".partial")
    with open(tmp, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=CLAY_COLUMNS, lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
    tmp.rename(path)


def next_free(make):
    """make(tag) gives the paths for one export; returns those for the first tag ('', '-2', '-3' ...) where
    none of them exists yet, so nothing is ever overwritten."""
    for n in range(1, 100):
        paths = make("" if n == 1 else f"-{n}")
        if not any(p.exists() for p in paths):
            return paths
    raise FileExistsError(f"99 files already named like {paths[0].name}: nothing written")


def export(data, profile, out_dir, when):
    """Writes both files into out_dir; returns (xlsx path, clay path, built). Never overwrites: a second export
    of the same search on the same date gets the next free number (-2, -3 ...) on both files."""
    s = data["search"]
    xlsx, clay = next_free(lambda tag: (out_dir / f"{when}-{s['profile']}-search-{s['search_id']}{tag}.xlsx",
                                        out_dir / f"{when}-search-{s['search_id']}{tag}-clay-input.csv"))
    built = build(data, profile)
    out_dir.mkdir(parents=True, exist_ok=True)
    write_xlsx(xlsx, data, built, profile)
    write_clay(clay, built["clay"])
    return xlsx, clay, built


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1 or not argv[0].isdigit():
        print("Usage: .venv/bin/python scripts/export_xlsx.py <search_id>")
        return 1
    if "data/" not in (ROOT / ".gitignore").read_text().splitlines():
        print("data/ isn't git-ignored: stopping.")
        return 1
    try:
        data = fetch(int(argv[0]))
    except (RuntimeError, ValueError, subprocess.TimeoutExpired) as e:
        print(f"Export stopped: {e}")
        return 1
    profile = json.loads((PROFILES / f"{data['search']['profile']}.json").read_text(encoding="utf-8"))
    try:
        xlsx, clay, built = export(data, profile, EXPORTS, date.today().isoformat())
    except (FileExistsError, ValueError) as e:
        print(f"Export stopped: {e}")
        return 1
    c = built["counts"]
    print(f"Search {data['search']['search_id']} ({data['search']['status']}), read {data['read_at']}.")
    print(f"  Leads {c['leads']} ({c['lead_rows']} rows: {c['contacts_listed']} contacts at "
          f"{c['companies_with_contacts']} companies; {c['contacts_left_out_do_not_contact']} left out, do-not-contact)")
    print(f"  Distributors {c['distributors']}, Screened out {c['screened_out']}; "
          f"left out (do-not-contact) {c['left_out_do_not_contact']}; Clay rows {c['clay_rows']}")
    for why, n in sorted(c["screened_out_why"].items(), key=lambda x: -x[1]):
        print(f"    screened out, {why}: {n}")
    for pair in c["possible_duplicates"]:
        print(f"  Possible duplicate, for a hand check: {pair}")
    print(f"Written: {xlsx.relative_to(ROOT)} and {clay.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
