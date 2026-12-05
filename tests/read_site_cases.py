#!/usr/bin/env python3
"""The n8n page reader against throwaway local sites (Phase 2 step 8): no internet, no spend.

Starts one small web server per made-up site on this Mac (127.0.0.1, a free port each), sends their
addresses through the test workflow's unit route to the read site sub-workflow (n8n reaches them as
host.docker.internal), and checks what it read against Phase 0's rules: the page picker's people-page
cases (tests/phase0_pages.py), robots.txt on every host (one retry on a connection error or a 5xx, open
item 32, 11 Nov 2026), redirects one hop at a time, 2 s between
requests to one host, retries, the name check, phone numbers, charsets, the size limit, and that a
page that isn't a web page is refused. Every request each server gets is logged, so the tests can
also check what was never asked for.

Usage:  python3 tests/read_site_cases.py        Exit 0 = every case passed. Standard library only.
"""

import http.server
import json
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from leadgen_test_lib import Results  # noqa: E402

UNIT_ROUTE = "http://localhost:5690/webhook/lead-gen-test-unit"
HOST = "host.docker.internal"
r = Results("Read site (n8n, local sites)")
FILLER = " ".join(["Industrial coatings, inks and colour work for manufacturers across Ontario."] * 25)
log = []  # (port, path, time)


def page(body, title="Page"):
    return f"<!doctype html><html><head><title>{title}</title></head><body>{body}</body></html>"


ACME_HOME = page(
    "<script>var s = '<a href=\"/hidden-script\">About</a>';</script>"
    "<!-- <a href=\"/hidden-comment\">About</a> -->"
    '<a href="/about-us/">About Us</a> <a href="/history">Our history</a> <a href="/team">Our team</a> '
    '<a href="/contact">Get in touch</a> <a href="/careers">About</a> <a href="/?page_id=12">Meet the team</a> '
    '<a href="/products">Contact our sales team</a> <a href="/catalogue.pdf">Catalogue</a> '
    '<a href="mailto:info@acme.example">Products</a> <a href="http://other-site.example/products">Products</a> '
    '<a href="/products/">Products</a> <a href="/industrial-coatings">Industrial Coatings</a> '
    '<a href="/printing-inks">Inks</a> <a href="tel:+1-416-555-0100">Call</a> <a href="tel:4165550100">Call us</a>'
    f"<p>Welcome to Acme Coatings &amp; Inks. {FILLER}</p><noscript>Please enable JavaScript</noscript>", "Acme")

SITES = {
    # name: (routes {path: (status, content type, body bytes, extra headers)}, what it shows)
    "acme": {
        "/robots.txt": (200, "text/plain", b"User-agent: *\nDisallow: /\n\nUser-agent: DKC-LeadGen\n"
                                           b"Disallow: /no-leadgen\n", {}),
        "/": (200, "text/html; charset=utf-8", ACME_HOME.encode(), {}),
        "/about-us/": (301, "text/plain", b"", {"Location": "/about"}),
        "/about": (200, "text/html", page(f"<p>About Acme Coatings Inc.: we have made coatings since 1970.</p>").encode(), {}),
        # About 1,900 words: past the 1,500-word cap on one page.
        "/products/": (200, "text/html", page("<p>Our products. " + " ".join([FILLER] * 7) + "</p>").encode(), {}),
        "/industrial-coatings": (200, "text/html", page("<p>Industrial coatings for steel.</p>").encode(), {}),
    },
    "robots403": {"/robots.txt": (403, "text/plain", b"no", {}),
                  "/": (200, "text/html", page(f"<p>Robots Paint. {FILLER}</p>").encode(), {})},
    "jsonly": {"/": (200, "text/html", page('<div id="app"></div><p>Please enable JavaScript to see this site.</p>').encode(), {})},
    "moved": {"/": (301, "text/plain", b"", {"Location": "PORT:movedto/home"})},
    "movedto": {"/robots.txt": (200, "text/plain", b"User-agent: *\nDisallow: /home\n", {}),
                "/home": (200, "text/html", page(f"<p>Moved Coatings. {FILLER}</p>").encode(), {})},
    "otherco": {"/": (200, "text/html", page(f"<p>Bolt Fasteners Ltd makes bolts. {FILLER}</p>").encode(), {})},
    "flaky": {"/": "FLAKY"},
    # robots.txt retry (open item 32, Daniel, 11 Nov 2026): one retry on a connection error or a 5xx.
    "robots503once": {"/robots.txt": "503 ONCE", "/": (200, "text/html", page(f"<p>Once Busy Paint. {FILLER}</p>").encode(), {})},
    "robots503": {"/robots.txt": (503, "text/plain", b"busy", {}),
                  "/": (200, "text/html", page(f"<p>Always Busy Paint. {FILLER}</p>").encode(), {})},
    "robotsdrop": {"/robots.txt": "DROP ONCE", "/": (200, "text/html", page(f"<p>Dropped Line Paint. {FILLER}</p>").encode(), {})},
    "phones": {"/": (200, "text/html", page('<a href="tel:+14165550100">Head office</a> <a href="tel:905-555-0199">Plant</a>'
                                            f"<p>Two Phone Inks. {FILLER}</p>").encode(), {})},
    "latin": {"/": (200, "text/html; charset=ISO-8859-1",
                    page(f"<p>Peinture résistante de Latin Coatings. {FILLER}</p>").encode("latin-1"), {})},
    "big": {"/": (200, "text/html", page("<p>" + "word " * 700_000 + "</p>").encode(), {})},
    "notpage": {"/": (200, "application/pdf", b"%PDF-1.4 not a web page", {})},
    "plainhttp": {"/": (200, "text/html", page(f"<p>Plain Http Paint. {FILLER}</p>").encode(), {})},
    "rules": {"/robots.txt": (200, "text/plain", b"User-agent: *\nDisallow: /\nAllow: /$\nAllow: /about\n", {}),
              "/": (200, "text/html", page('<a href="/about">About us</a> <a href="/products">Products</a>'
                                           f"<p>Rules Coatings Ltd. {FILLER}</p>").encode(), {}),
              "/about": (200, "text/html", page("<p>About Rules Coatings.</p>").encode(), {}),
              "/products": (200, "text/html", page("<p>Products.</p>").encode(), {})},
    # A group whose name is only part of ours (code review, 16 Nov 2026): it isn't our group, so '*' counts.
    "loose": {"/robots.txt": (200, "text/plain", b"User-agent: lead\nAllow: /\n\nUser-agent: *\nDisallow: /\n", {}),
              "/": (200, "text/html", page(f"<p>Loose Match Paint. {FILLER}</p>").encode(), {})},
}
ports = {}
flaky_hits = {"n": 0}


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        port = self.server.server_address[1]
        log.append((port, self.path, time.monotonic()))
        site = self.server.site
        route = SITES[site].get(self.path)
        if route == "FLAKY":
            flaky_hits["n"] += 1
            if flaky_hits["n"] <= 2:
                route = (503, "text/plain", b"busy", {})
            else:
                route = (200, "text/html", page(f"<p>Flaky Paints. {FILLER}</p>").encode(), {})
        if route in ("503 ONCE", "DROP ONCE"):
            flaky_hits[site] = flaky_hits.get(site, 0) + 1
            if flaky_hits[site] == 1 and route == "DROP ONCE":
                self.close_connection = True
                return  # no answer at all: the reader sees a dropped connection
            route = ((503, "text/plain", b"busy", {}) if flaky_hits[site] == 1
                     else (200, "text/plain", b"User-agent: *\nDisallow: /private\n", {}))
        if route is None:
            route = (404, "text/plain", b"not found", {})
        status, ctype, body, extra = route
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for k, v in extra.items():
            if v.startswith("PORT:"):
                target, path = v[5:].split("/", 1)
                v = f"http://{HOST}:{ports[target]}/{path}"
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)


def asked(site):
    return [p for port, p, _ in log if port == ports[site]]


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


servers = []
for name in SITES:
    s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    s.site = name
    ports[name] = s.server_address[1]
    threading.Thread(target=s.serve_forever, daemon=True).start()
    servers.append(s)

COMPANY = {"acme": "ACME COATINGS INC.", "robots403": "Robots Paint", "jsonly": "JS Only Coatings",
           "moved": "Moved Coatings", "otherco": "Acme Coatings Inc", "flaky": "Flaky Paints Ltd",
           "phones": "Two Phone Inks", "latin": "Latin Coatings Ltée", "big": "Big Page Inks",
           "notpage": "PDF Paints", "rules": "Rules Coatings Ltd", "plainhttp": "Plain Http Paint",
           "robots503once": "Once Busy Paint", "robots503": "Always Busy Paint", "robotsdrop": "Dropped Line Paint"}
order = [n for n in COMPANY]
SCHEME = {"plainhttp": "https"}  # a plain-http server asked over https first
try:
    print("The route refuses a real site:")
    status, reply = post({"unit": "read_site", "items": [{"url": "https://example.com/", "company_name": "x"}]})
    r.check("read_site may only read the test's own local server (HTTP 422, nothing fetched)",
            status == 422 and "local server" in json.dumps(reply), f"HTTP {status}: {str(reply)[:200]}")

    started = time.monotonic()
    status, reply = post({"unit": "read_site",
                          "items": [{"url": f"{SCHEME.get(n, 'http')}://{HOST}:{ports[n]}/", "company_name": COMPANY[n]}
                                    for n in order]})
    took = time.monotonic() - started
    ok = r.check("the route reads every site", status == 200 and isinstance(reply, dict)
                 and len(reply.get("items", [])) == len(order), f"HTTP {status}: {str(reply)[:400]}")
    got = dict(zip(order, reply["items"])) if ok else {}
    print(f"  ({len(order)} sites in {took:.0f} s)")

    if got:
        a = got["acme"]
        print("Acme: the picker, robots.txt, redirects and pacing:")
        r.check("readable, and names the company (ACME COATINGS INC. found as 'Acme Coatings')",
                a["readable"] and a["names_company"] is True, f"{a['why_not']} {a['names_company']}")
        kinds = [(p["kind"], p["url"].split(str(ports['acme']), 1)[-1]) for p in a["pages"]]
        r.check("home, one about page (after its redirect) and the first two product pages, in that order",
                kinds == [("home", "/"), ("about", "/about"), ("product", "/products/"), ("product", "/industrial-coatings")],
                str(kinds))
        never = ["/team", "/contact", "/careers", "/?page_id=12", "/products", "/catalogue.pdf", "/hidden-script",
                 "/hidden-comment", "/history", "/printing-inks"]
        r.check("people, contact and careers pages are never asked for, by address or by link text; nor files, "
                "links inside scripts or comments, or pages past the limits",
                not set(never) & set(asked("acme")), str(asked("acme")))
        r.check("robots.txt is the first thing asked of the site", asked("acme")[:1] == ["/robots.txt"], str(asked("acme")))
        r.check("our own robots.txt group is the one that counts (the * group's Disallow: / doesn't apply)",
                "/" in asked("acme"))
        times = [t for port, _, t in log if port == ports["acme"]]
        gaps = [b - a2 for a2, b in zip(times, times[1:])]
        r.check("at least 2 s between requests to one host", gaps and min(gaps) >= 1.9, f"gaps {[round(g, 2) for g in gaps]}")
        r.check("one phone number from two tel: links to the same number (+1 or not)",
                a["phones"] == ["+1-416-555-0100"], str(a["phones"]))
        r.check("script, style and head text never reach the page text; entities read",
                "var s" not in a["pages"][0]["text"] and "Acme Coatings & Inks" in a["pages"][0]["text"]
                and "enable JavaScript" not in a["pages"][0]["text"], a["pages"][0]["text"][:160])
        r.check("no JavaScript-only hint from a <noscript> note on a page with real text", a["js_hint"] is False)
        products = a["pages"][2]
        r.check("a page's text is capped at 1,500 words; the site's words are counted in full",
                len(products["text"].split()) == 1500 and products["words"] > 1500
                and a["words"] >= products["words"], f"page {products['words']}, site {a['words']}")

        print("robots.txt answers and redirects:")
        b = got["robots403"]
        r.check("robots.txt answering HTTP 403 leaves the site alone, and says why",
                "couldn't be read (HTTP 403)" in b["why_not"] and "/" not in asked("robots403"), f"{b['why_not']} {asked('robots403')}")
        m = got["moved"]
        r.check("a redirect to another host is checked against that host's robots.txt first",
                m["why_not"].startswith("blocked by robots.txt") and "/home" not in asked("movedto")
                and asked("movedto") == ["/robots.txt"], f"{m['why_not']} {asked('movedto')}")
        r.check("the redirect is noted", any("redirect 301" in n for n in m["notes"]), str(m["notes"]))
        u = got["rules"]
        r.check("Allow and Disallow, longest match wins: / and /about read, /products never asked for",
                [p["kind"] for p in u["pages"] if p["text"]] == ["home", "about"] and "/products" not in asked("rules")
                and any("blocked by robots.txt" in (p.get("error") or "") for p in u["pages"]), str(u["pages"])[:300])
        r.check("no robots.txt (HTTP 404) lets the page be read", got["jsonly"]["status"] == 200)
        print("robots.txt retry (open item 32):")
        r.check("robots.txt answering HTTP 403 isn't tried again", asked("robots403").count("/robots.txt") == 1,
                str(asked("robots403")))
        o1 = got["robots503once"]
        r.check("robots.txt answering 503 once, then 200: one retry, and the site is read",
                o1["readable"] and asked("robots503once")[:3] == ["/robots.txt", "/robots.txt", "/"],
                f"{o1['why_not']} {asked('robots503once')}")
        o2 = got["robots503"]
        r.check("robots.txt answering 503 twice: left alone after one retry, and says why",
                "couldn't be read (HTTP 503)" in o2["why_not"] and asked("robots503") == ["/robots.txt", "/robots.txt"],
                f"{o2['why_not']} {asked('robots503')}")
        o3 = got["robotsdrop"]
        r.check("robots.txt dropping the connection once: one retry, and the site is read",
                o3["readable"] and asked("robotsdrop")[:3] == ["/robots.txt", "/robots.txt", "/"],
                f"{o3['why_not']} {asked('robotsdrop')}")
        times = [t for port, p, t in log if port == ports["robots503once"] and p == "/robots.txt"]
        r.check("the retry waits about 2 s", len(times) == 2 and times[1] - times[0] >= 1.9,
                str([round(b - a2, 2) for a2, b in zip(times, times[1:])]))

        print("What makes a site readable or not:")
        j = got["jsonly"]
        r.check("too little text: not readable, with the JavaScript hint",
                not j["readable"] and j["js_hint"] and j["why_not"].startswith("looks like a JavaScript-only page, only"),
                j["why_not"])
        o = got["otherco"]
        r.check("a site that doesn't name the company isn't readable",
                not o["readable"] and o["names_company"] is False and o["why_not"] == "page doesn't name the company",
                o["why_not"])
        f = got["flaky"]
        r.check("503 twice, then read: retried (3 attempts), readable", f["readable"] and f["attempts"] == 3,
                f"{f['why_not']} attempts {f['attempts']}")
        p2 = got["phones"]
        r.check("two different numbers on the home page: both listed (the caller keeps none)",
                len(p2["phones"]) == 2, str(p2["phones"]))
        lt = got["latin"]
        r.check("a page in its declared charset (ISO-8859-1) reads right; Ltée dropped from the name check",
                "Peinture résistante" in lt["pages"][0]["text"] and lt["readable"], f"{lt['why_not']} {lt['pages'][0]['text'][:60]}")
        r.check("a page over 3 MB is refused", got["big"]["why_not"] == "larger than 3145728 bytes", got["big"]["why_not"])
        h = got["plainhttp"]
        r.check("a site that won't connect over https is read once over plain http, and that's noted",
                h["readable"] and h["final_url"].startswith("http://")
                and any("read over http" in n for n in h["notes"]), f"{h['why_not']} {h['final_url']} {h['notes']}")
        r.check("a PDF at the home address isn't a web page",
                got["notpage"]["why_not"] == "not a web page (application/pdf)", got["notpage"]["why_not"])

    print("Our robots.txt group is matched by our whole name (code review, 16 Nov 2026):")
    status, reply = post({"unit": "read_site", "items": [{"url": f"http://{HOST}:{ports['loose']}/",
                                                          "company_name": "Loose Match Paint"}]})
    lo = reply["items"][0] if status == 200 and isinstance(reply, dict) and reply.get("items") else {}
    r.check("'User-agent: lead' (part of our name) isn't our group: the '*' Disallow applies, / never asked",
            str(lo.get("why_not", "")).startswith("blocked by robots.txt") and "/" not in asked("loose"),
            f"HTTP {status}: {lo.get('why_not')} {asked('loose')}")
finally:
    for s in servers:
        s.shutdown()

sys.exit(r.finish())
