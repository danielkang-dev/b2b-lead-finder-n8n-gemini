#!/usr/bin/env python3
"""The website finder's try-sites step against throwaway local sites (Phase 2 step 7): no internet, no spend.

Starts one small web server per made-up site on this Mac (127.0.0.1, a free port each) and sends made-up
Brave replies naming them through the test workflow's unit route to the try sites sub-workflow (n8n
reaches them as host.docker.internal). Brave itself is never called: the replies are written here, in
Brave's shape (a query section, web.results with url and title). Checks: the reply check (a malformed
reply is a failure, never "no results"), directory and social sites skipped, industry association and
trade magazine sites skipped (open item 40, 11 Nov 2026), one home page per site, at
most 3 sites, one read at a time and none after the first that names the company, the outcomes (found,
none, not readable), and that a saved case can never read a real site. Every request each server gets
is logged, so the tests can also check what was never asked for.

Usage:  python3 tests/try_sites_cases.py        Exit 0 = every case passed. Standard library only.
"""

import http.server
import json
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from leadgen_test_lib import Results  # noqa: E402

UNIT_ROUTE = "http://localhost:5690/webhook/lead-gen-test-unit"
HOST = "host.docker.internal"
r = Results("Try sites (n8n, local sites, made-up Brave replies)")
FILLER = " ".join(["Industrial coatings, inks and colour work for manufacturers across Ontario."] * 25)
log = []  # (site, path)
SKIPPED = "directory, social, government or marketplace site"
INDUSTRY_SKIPPED = "industry association, trade magazine or ingredient marketplace site"


def page(body):
    return f"<!doctype html><html><head><title>Home</title></head><body>{body}</body></html>".encode()


SITES = {
    "maple": {"/": (200, page(f"<p>Welcome to Maple Leaf Coatings. {FILLER}</p>"))},
    "bolt": {"/": (200, page(f"<p>Bolt Fasteners makes bolts. {FILLER}</p>"))},
    "gear": {"/": (200, page(f"<p>Gear Works makes gears. {FILLER}</p>"))},
    "pump": {"/": (200, page(f"<p>Pump House makes pumps. {FILLER}</p>"))},
    "thin": {"/": (200, page("<p>Thin Inks. Call us.</p>"))},
    "shut": {"/robots.txt": (403, b"no")},
    # A site that redirects to another one which names the company (code review, 16 Nov 2026): the case lists
    # "assoc" as a directory would be, so the finder must pass over it and try the next site.
    "parked": {"/": (301, b"moved", {"Location": "PORT:assoc/"})},
    "assoc": {"/": (200, page(f"<p>Members: Maple Leaf Coatings. {FILLER}</p>"))},
}
ports = {}


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        site = self.server.site
        log.append((site, self.path))
        status, body, *rest = SITES[site].get(self.path, (404, b"not found"))
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8" if status == 200 else "text/plain")
        self.send_header("Content-Length", str(len(body)))
        for k, v in (rest[0] if rest else {}).items():
            if v.startswith("PORT:"):
                target, path = v[5:].split("/", 1)
                v = f"http://{HOST}:{ports[target]}/{path}"
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)


def at(site, path="/"):
    return f"http://{HOST}:{ports[site]}{path}"


def reply(*urls):
    """A made-up reply in Brave's web search shape."""
    return {"type": "search", "query": {"original": "made-up query"},
            "web": {"type": "search", "results": [{"url": u, "title": "Made-up result"} for u in urls]}}


def post(body, timeout=300):
    req = urllib.request.Request(UNIT_ROUTE, data=json.dumps(body).encode("utf-8"), method="POST",
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        raw = err.read().decode("utf-8")
        try:
            return err.code, json.loads(raw)
        except ValueError:
            return err.code, raw


def run(company, brave_reply, **extra):
    """One company through try sites. Returns (http status, the result or the reply, paths asked per site)."""
    before = len(log)
    status, got = post({"unit": "try_sites", "items": [{"company_id": 1, "company_name": company,
                                                        "brave_reply": brave_reply, **extra}]})
    asked = {}
    for site, path in log[before:]:
        asked.setdefault(site, []).append(path)
    if status == 200 and isinstance(got, dict) and len(got.get("items", [])) == 1:
        return status, got["items"][0], asked
    return status, got, asked


servers = []
for name in SITES:
    s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    s.site = name
    ports[name] = s.server_address[1]
    threading.Thread(target=s.serve_forever, daemon=True).start()
    servers.append(s)

try:
    print("The route:")
    status, got = post({"unit": "try_sites", "items": [
        {"company_id": 1, "company_name": "A", "brave_reply": reply()},
        {"company_id": 2, "company_name": "B", "brave_reply": reply()}]})
    r.check("try_sites takes one company per request (HTTP 422)",
            status == 422 and "one item per request" in json.dumps(got), f"HTTP {status}: {str(got)[:200]}")
    status, got, asked = run("Example Coatings", reply("https://example.com/about"), read_only_host=None)
    r.check("a real site in a saved reply is never read, even when the case asks (not readable, nothing fetched)",
            status == 200 and got.get("outcome") == "not_readable"
            and "a test may read only host.docker.internal" in got.get("note", ""), f"HTTP {status}: {str(got)[:300]}")

    print("Picking the sites to try:")
    status, got, asked = run("Maple Leaf Coatings Ltd.", reply(
        "https://www.linkedin.com/company/maple-leaf-coatings", "https://www.yellowpages.ca/bus/Ontario/maple",
        "https://maps.google.com/?cid=1", at("maple", "/products/industrial")))
    r.check("directory and social results are skipped; the company's site is found",
            got.get("outcome") == "found" and got.get("domain") == HOST
            and got.get("summary", {}).get("skipped") == {SKIPPED: 3}, str(got)[:400])
    r.check("its home page is read, not the page Brave found",
            asked.get("maple") == ["/robots.txt", "/"], str(asked))
    r.check("the note says how it was found, with no address in it",
            got.get("note") == "found with Brave (name and city): site 1 of 1 names the company"
            and "http" not in got.get("note", ""), got.get("note", ""))

    status, got, asked = run("Zz Example Inks Limited", reply(
        "https://cpima.ca/about.html", "https://www.paint.org/members", "https://www.pcimag.com/articles/1",
        at("maple", "/")))
    r.check("industry association and trade magazine results are skipped, cpima.ca among them (open item 40)",
            got.get("summary", {}).get("skipped") == {INDUSTRY_SKIPPED: 3}
            and got.get("summary", {}).get("candidates") == 1 and "maple" in asked, str(got)[:400])

    status, got, asked = run("Maple Leaf Coatings", reply(at("maple", "/a"), at("maple", "/b"), at("maple", "/c")))
    r.check("three results on one site: one site to try",
            got.get("summary", {}).get("candidates") == 1
            and got.get("summary", {}).get("skipped") == {"same site as an earlier result": 2}, str(got)[:400])

    status, got, asked = run("Maple Leaf Coatings", reply(at("bolt"), at("maple", "/about"), at("gear")))
    r.check("the first site doesn't name the company, the second does: found on the second",
            got.get("outcome") == "found" and "site 2 of 3" in got.get("note", "")
            and got.get("summary", {}).get("passed_over_why") == ["page doesn't name the company"], str(got)[:400])
    r.check("one site at a time: nothing is read after the site that names the company",
            "gear" not in asked and "bolt" in asked, str(asked))

    status, got, asked = run("Maple Leaf Coatings", reply(at("bolt"), at("gear"), at("pump"), at("maple")))
    r.check("at most 3 sites: none of them names the company (none), the fourth is never read",
            got.get("outcome") == "none" and got.get("note") == "none of the 3 sites tried names the company"
            and "maple" not in asked and got.get("summary", {}).get("skipped") == {"past the first 3 sites": 1},
            f"{str(got)[:400]} {asked}")

    print("A redirect to a listed site (code review, 16 Nov 2026):")
    listed = [f"{HOST}:{ports['assoc']}"]
    status, got, asked = run("Maple Leaf Coatings", reply(at("parked"), at("maple")), test_listed=listed)
    r.check("a site that redirects to a listed site naming the company is passed over; the next site is found",
            got.get("outcome") == "found" and "site 2 of 2" in got.get("note", "")
            and got.get("summary", {}).get("passed_over_why") == ["redirected to a listed site (test)"]
            and "/" in asked.get("assoc", []) and "maple" in asked, f"{str(got)[:400]} {asked}")
    status, got, asked = run("Maple Leaf Coatings", reply(at("parked")), test_listed=listed)
    r.check("only that site: none (never found on the listed site)",
            got.get("outcome") == "none" and got.get("domain") is None, str(got)[:400])
    status, got, asked = run("Maple Leaf Coatings", reply(at("parked"), at("maple")))
    r.check("the same redirect to a site that isn't listed is still found, on the first site",
            got.get("outcome") == "found" and "site 1 of 2" in got.get("note", "") and "maple" not in asked,
            f"{str(got)[:400]} {asked}")

    print("Outcomes:")
    status, got, asked = run("Maple Leaf Coatings", {"type": "search", "query": {"original": "made-up query"}})
    r.check("a reply with no web section is no results: none, nothing read",
            got.get("outcome") == "none" and got.get("note") == "Brave gave no results" and not asked, str(got)[:300])
    status, got, asked = run("Maple Leaf Coatings", reply("https://www.facebook.com/maple", "https://ca.indeed.com/x"))
    r.check("only directory and social results: none, nothing read",
            got.get("outcome") == "none" and got.get("note", "").startswith("no Brave result was a site to try")
            and not asked, str(got)[:300])
    status, got, asked = run("Maple Leaf Coatings", reply(at("shut"), at("bolt")))
    r.check("a site that can't be read and one that doesn't name the company: not readable, with the reason",
            got.get("outcome") == "not_readable" and "1 couldn't be read" in got.get("note", "")
            and "robots.txt" in got.get("note", ""), str(got)[:400])
    status, got, asked = run("Thin Inks Inc.", reply(at("thin")))
    r.check("a thin page that names the company is still its website (found; the reader judges it later)",
            got.get("outcome") == "found", str(got)[:300])
    r.check("nothing from the page or the reply comes back (no page text, no reply, no addresses)",
            not {"pages", "brave_reply", "finder", "url"} & set(got) and "http" not in json.dumps(got.get("summary")),
            str(sorted(got)))

    print("A reply that isn't usable is a failure, never \"no results\":")
    for label, bad, why in (("an empty object", {}, "no query section"),
                            ("web.results not a list", {"query": {}, "web": {"results": "x"}}, "web.results is not a list"),
                            ("a result without a url", {"query": {}, "web": {"results": [{"title": "t"}]}}, "has no url"),
                            ("a list, not an object", [reply()], "not a JSON object")):
        status, got, asked = run("Maple Leaf Coatings", bad)
        r.check(f"{label}: the unit fails (HTTP 500) and says why, nothing read",
                status == 500 and why in json.dumps(got) and not asked, f"HTTP {status}: {str(got)[:300]}")
finally:
    for s in servers:
        s.shutdown()

sys.exit(r.finish())
