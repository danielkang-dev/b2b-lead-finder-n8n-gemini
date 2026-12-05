"""MVP session 4 step 2: the funnel for one search, with the count and cost at each stage. Prints counts only.

Usage:  .venv/bin/python scripts/funnel.py <search_id>

Also the Funnel tab of every .xlsx (scripts/export_xlsx.py).

Where the numbers come from:
  - Stages 1 to 7 are the run's own counts (its searches row: discover, find_websites, read_pages, classify)
    and its spend by service (spend and spend_actual, actual cost; open holds shown in the totals).
  - Stages 8 to 10 are the export's routing and slot rule as of now (export_xlsx.py's read and build), so a
    later merge, a fix or a contact import shows there, not in the run's counts.
  - Contacts cost the tool nothing: Daniel finds them in Clay and Apollo on free plans, outside the tool.
  - A stage the run didn't reach (a test run, a dry run's later stages, a failure) shows "not run", never 0.
"""

import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROFILES = ROOT / "profiles"

STAGES = ["Source rows read", "In the search area", "Companies", "With a website", "Site readable",
          "Classified", "Formulators", "Leads (as exported now)", "Leads with a contact listed", "Contacts listed"]
COLUMNS = ["Stage", "Count", "Share of the stage before", "Cost (US$)", "Note"]


def _service_usd(data, prefix):
    """Actual cost of the services whose name starts with prefix (brave, gemini...), or 0."""
    by = data.get("spend_by_service") or {}
    return round(sum(float(v.get("actual_usd") or 0) for k, v in by.items() if k.startswith(prefix)), 6)


def _join(parts):
    return "; ".join(p for p in parts if p)


def _contact_mix(built):
    """'technical 2, purchasing 1; email verified 1, none 2' from the Leads rows that carry a contact."""
    groups, statuses = Counter(), Counter()
    for row in built["leads"]:
        if row.get("contact_id") not in (None, ""):
            groups[str(row.get("Title group") or "").replace(" (size unknown)", "")] += 1
            statuses[row.get("Email status") or "none"] += 1
    order = ["technical", "purchasing", "owner"]
    g = ", ".join(f"{k} {groups[k]}" for k in sorted(groups, key=lambda k: (order.index(k) if k in order else 9, k)))
    s = ", ".join(f"{k} {statuses[k]}" for k in ("verified", "unverified", "none") if statuses[k])
    return _join([g, f"email {s}" if s else ""])


def stages(data, built):
    """The funnel as a list of {stage, count, of, cost_usd, note}. count is None for a stage that didn't run;
    of is the count of the stage before it (for the share), or None."""
    counts = data["search"].get("counts") or {}
    d, fw = counts.get("discover") or {}, counts.get("find_websites") or {}
    rp, cl = counts.get("read_pages") or {}, counts.get("classify") or {}
    bc = built["counts"]

    files = d.get("source_files") or ([d["source_file"]] if d.get("source_file") else [])
    # Classified and Formulators count the same set: the companies this run judged (its saved verdicts). Those
    # judged in an earlier search and bad AI replies are named in the note, not counted (code review, 16 Nov 2026).
    verdicts = cl.get("verdicts") or {}
    classified = None if not cl else sum(int(v or 0) for v in verdicts.values())
    formulators = None if not cl else int(verdicts.get("formulator") or 0)
    web_note = _join([
        f"Brave searched {fw['searched']}, found {fw.get('found', 0)} in this run" if "searched" in fw else "",
        f"{fw['looked_for_recently']} looked for in an earlier search" if fw.get("looked_for_recently") else "",
        f"{fw['set_aside_old_npri']} old NPRI-only facilities not looked for" if fw.get("set_aside_old_npri") else ""])
    out = [
        (d.get("rows_in_file"), None, 0.0 if d else None,
         "free public lists and the call list" + (f": {', '.join(files)}" if files else "")),
        (d.get("in_area"), d.get("rows_in_file"), None,
         f"{d['outside_area']} outside the area" if d.get("outside_area") else ""),
        (d.get("companies"), d.get("in_area"), None, "rows grouped into companies (one company on several lists counts once)"),
        (rp.get("companies_with_website"), d.get("companies"), _service_usd(data, "brave") if fw or rp else None, web_note),
        (rp.get("readable"), rp.get("companies_with_website"), 0.0 if rp else None,
         f"{rp['not_readable']} not readable" if rp.get("not_readable") else ""),
        (classified, rp.get("readable"), _service_usd(data, "gemini") if cl else None,
         _join([", ".join(f"{k} {v}" for k, v in sorted(verdicts.items(), key=lambda x: -x[1])),
                f"{cl['already_classified']} judged in an earlier search (not counted here)"
                if cl.get("already_classified") else "",
                f"{cl['bad_ai_reply']} bad AI replies (not counted)" if cl.get("bad_ai_reply") else ""])),
        (formulators, classified, None, ""),
        (bc["leads"], formulators, None,
         "formulators in a leads segment, routed as exported now (later merges and the evidence rule included)"),
        (bc["companies_with_contacts"], bc["leads"], 0.0,
         "contacts from Daniel's Clay and Apollo exports (free plans, outside the tool)"),
        (bc["contacts_listed"], None, 0.0, _join([_contact_mix(built), "picked by the slot rule"])),
    ]
    return [{"stage": name, "count": n, "of": of, "cost_usd": cost, "note": note}
            for name, (n, of, cost, note) in zip(STAGES, out)]


def totals(data, built):
    """(label, value) rows: spend, open holds, and the cost per classified company, lead and contact."""
    sp = data.get("spend") or {}
    usd = float(sp.get("actual_usd") or 0)
    rows = [("Spend, actual (US$)", round(usd, 6)), ("Spend, open holds (US$)", float(sp.get("open_holds_usd") or 0))]
    st = {s["stage"]: s["count"] for s in stages(data, built)}
    for label, n in (("classified company", st["Classified"]), ("lead", st["Leads (as exported now)"]),
                     ("contact listed", st["Contacts listed"])):
        rows.append((f"Cost per {label} (US$)", round(usd / n, 6) if n else None))
    return rows


def rows(data, built):
    """The table as lists, for the .xlsx tab and the printout: COLUMNS, then one row per stage."""
    out = []
    for s in stages(data, built):
        share = f"{round(100 * s['count'] / s['of'])}%" if s["count"] is not None and s["of"] else ""
        out.append([s["stage"], "not run" if s["count"] is None else s["count"], share,
                    "" if s["cost_usd"] is None else s["cost_usd"], s["note"]])
    return out


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1 or not argv[0].isdigit():
        print("Usage: .venv/bin/python scripts/funnel.py <search_id>")
        return 1
    sys.path.insert(0, str(ROOT / "scripts"))
    import export_xlsx as ex
    try:
        data = ex.fetch(int(argv[0]))
        profile = json.loads((PROFILES / f"{data['search']['profile']}.json").read_text(encoding="utf-8"))
        built = ex.build(data, profile)
    except (RuntimeError, ValueError) as e:
        print(f"Funnel stopped: {e}")
        return 1
    s = data["search"]
    print(f"Search {s['search_id']} ({s['status']}{', dry run' if s.get('dry_run') else ''}), read {data['read_at']}.")
    for stage, count, share, cost, note in rows(data, built):
        cost_text = "" if cost == "" else f"US${cost:.4f}"
        print(f"  {stage:<28} {str(count):>8} {share:>5} {cost_text:>10}  {note}")
    for label, value in totals(data, built):
        print(f"  {label}: {'none' if value is None else value}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
