"""Phase 0 step 6: read each website the way n8n's HTTP node will (plain HTTP, no browser) and measure
how many give readable text (P18). Prints counts and one line per site; never prints page text.

Usage:  .venv/bin/python scripts/phase0/site_check.py [websites.csv] [--refetch | --refetch-failed]
  websites.csv: default phase0/2026-10-15-websites.csv (columns company, start_url, name_on_site, ...).
For each site: fetch the start page (web.fetch: robots.txt, pacing, 30 s limits, redirects followed),
check the page names the company (name_on_site, compared after evening out case and spaces), pick at
most 1 about and 2 product pages (pages.pick_pages: people, contact and account pages are never picked),
fetch them, and save each page's visible text and a meta file under data/phase0/pages/<host>/
(git-ignored). A site already saved is not fetched again unless --refetch.

Readable (thresholds set here, 15 Oct 2026): a page is readable at READABLE_PAGE words of visible text
or more; a site is readable when its start page loaded, names the company, and its pages together give
READABLE_SITE words or more.
"""

import csv
import json
import re
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

import pages
import web

ROOT = Path(__file__).resolve().parents[2]
PAGES = ROOT / "data" / "phase0" / "pages"
DEFAULT = ROOT / "phase0" / "2026-10-15-websites.csv"
READABLE_PAGE = 100
READABLE_SITE = 200
JS_HINT = re.compile(r"enable javascript|javascript is (disabled|required)|please turn on javascript", re.I)


def even(text):
    """Lower case, every run of non-letters and non-digits made one space (as the quote check will)."""
    return " " + re.sub(r"[\W_]+", " ", text.lower()).strip() + " "


def folder(url):
    host = (urlsplit(url).hostname or "site").lower().removeprefix("www.")
    path = re.sub(r"[^a-z0-9]+", "-", urlsplit(url).path.lower()).strip("-")
    return PAGES / (host + (f"--{path}" if path else ""))


def read_page(url, kind):
    got = web.fetch(url)
    page = {"kind": kind, "url": url, "final_url": got.final_url, "status": got.status, "error": got.error,
            "attempts": got.attempts, "content_type": got.content_type, "bytes": len(got.body), "words": 0,
            "js_hint": False}
    html = ""
    if got.ok and "html" in got.content_type.lower():
        html = got.text()
        text = pages.visible_text(html)
        page["words"] = pages.word_count(text)
        page["js_hint"] = bool(JS_HINT.search(text)) or (len(got.body) > 20_000 and page["words"] < 50)
        page["text"] = text
    elif got.ok:
        page["error"] = f"not a web page ({got.content_type})"
    return page, html


def check_site(row, refetch, refetch_failed=False):
    out = folder(row["start_url"])
    meta_path = out / "meta.json"
    if meta_path.exists() and not refetch:
        saved = json.loads(meta_path.read_text())
        if saved["readable"] or not refetch_failed:
            return saved
    home, html = read_page(row["start_url"], "home")
    site = {"company": row["company"], "start_url": row["start_url"], "name_on_site": row["name_on_site"],
            "fetched_at": datetime.now().isoformat(timespec="seconds"), "pages": [home]}
    if html:
        for kind, url in pages.pick_pages(home["final_url"], html)[1:]:
            site["pages"].append(read_page(url, kind)[0])
    # Named on the start page or the about page: both are the company's own pages (some home pages
    # use only initials, e.g. "SPC"; found 15 Oct 2026).
    site["names_company"] = any(even(row["name_on_site"]) in even(p.get("text", ""))
                                for p in site["pages"] if p["kind"] in ("home", "about"))
    out.mkdir(parents=True, exist_ok=True)
    for i, page in enumerate(site["pages"]):
        if page.get("text"):
            (out / f"{i}-{page['kind']}.txt").write_text(page.pop("text"), encoding="utf-8")
            page["text_file"] = f"{i}-{page['kind']}.txt"
    words = sum(p["words"] for p in site["pages"])
    site["words"] = words
    site["readable"] = bool(html) and site["names_company"] and words >= READABLE_SITE
    site["why_not"] = ("" if site["readable"] else
                       home["error"] or (f"HTTP {home['status']}" if not 200 <= home["status"] < 300 else "")
                       or (("looks like a JavaScript-only page, " if any(p["js_hint"] for p in site["pages"]) else "")
                           + f"only {words} words" if words < READABLE_SITE else "")
                       or "page doesn't name the company")
    meta_path.write_text(json.dumps(site, indent=1))
    return site


def main(path, refetch, refetch_failed=False):
    if "data/" not in (ROOT / ".gitignore").read_text().splitlines():
        print("data/ isn't git-ignored: stopping.")
        return 1
    with open(path, newline="", encoding="utf-8") as f:
        rows = [r for r in csv.DictReader(f) if r["start_url"].strip()]
    print(f"{path.name}: {len(rows)} sites. Readable: a page at {READABLE_PAGE}+ words; a site at {READABLE_SITE}+ "
          f"words over its pages, start page loaded and naming the company.\n")
    sites = []
    for row in rows:
        site = check_site(row, refetch, refetch_failed)
        sites.append(site)
        kinds = Counter(p["kind"] for p in site["pages"])
        print(f"  {'READABLE' if site['readable'] else 'not     '} {site['company'][:38]:38s} "
              f"{site['words']:6d} words, pages {dict(kinds)}"
              + (f", final {site['pages'][0]['final_url']}" if site['pages'][0]['final_url'].rstrip('/') != site['start_url'].rstrip('/') else "")
              + (f"  ({site['why_not']})" if site["why_not"] else ""))

    n = len(sites)
    readable = sum(1 for s in sites if s["readable"])
    print(f"\nSites readable with plain HTTP: {readable} of {n}.")
    print("Not readable, by reason:", dict(Counter(re.sub(r"\d+ words", "N words", s["why_not"])
                                                   for s in sites if not s["readable"])))
    all_pages = [p for s in sites for p in s["pages"]]
    print(f"Pages fetched: {len(all_pages)} ({dict(Counter(p['kind'] for p in all_pages))}); "
          f"readable pages ({READABLE_PAGE}+ words): {sum(1 for p in all_pages if p['words'] >= READABLE_PAGE)}; "
          f"with an error: {sum(1 for p in all_pages if p['error'])}")
    print(f"Sites with an about page picked: {sum(1 for s in sites if any(p['kind'] == 'about' for p in s['pages']))}; "
          f"with at least one product page: {sum(1 for s in sites if any(p['kind'] == 'product' for p in s['pages']))}")
    return 0


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    sys.exit(main(Path(args[0]) if args else DEFAULT, "--refetch" in sys.argv, "--refetch-failed" in sys.argv))
