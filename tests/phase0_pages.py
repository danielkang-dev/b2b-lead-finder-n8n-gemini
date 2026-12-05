"""Offline tests for the Phase 0 page picker and fetch helper (no network, no spend).

The main guard: the picker never chooses a team, contact, people, leadership or careers page,
whether the hint is in the address, the query or the link text (Daniel, 14 Oct 2026).
Run with the project venv:  .venv/bin/python tests/phase0_pages.py
"""

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts" / "phase0"))
sys.path.insert(0, str(ROOT / "tests"))

from leadgen_test_lib import Results  # noqa: E402
import pages  # noqa: E402
import web  # noqa: E402

r = Results("Phase 0 page picker and fetch helper")
HOME = "https://www.acme-coatings.example/"


def picked(links, home=HOME):
    html = "<html><body>" + "".join(f'<a href="{h}">{t}</a>' for h, t in links) + "</body></html>"
    return pages.pick_pages(home, html)


print("People pages are never picked:")
people = [
    ("/team", "Our team"), ("/about/our-team/", "About"), ("/about-us/leadership", "Company"),
    ("/company/management", "Overview"), ("/staff", "Products"), ("/people/", "Our people"),
    ("/contact", "Get in touch"), ("/contact-us.html", "Company"), ("/careers", "About"),
    ("/jobs/", "Products"), ("/?page_id=12", "Meet the team"), ("/?section=staff", "Our company"),
    ("/our%20team", "About"), ("/about/board-of-directors", "About"), ("/sales-reps", "Products"),
    ("/find-a-rep", "Coatings"), ("/who-s-who", "Company"), ("/en/founders", "Our story"),
    ("/products", "Contact our sales team"), ("/about", "Leadership"),
]
for href, text in people:
    got = [u for _, u in picked([(href, text)])[1:]]
    r.check(f"not picked: {href!r} with text {text!r}", not got, f"picked {got}")

print("Home, about and product pages are picked, within the limits:")
links = [("/about-us/", "About Us"), ("/history", "Our history"), ("/products/", "Products"),
         ("/industrial-coatings", "Industrial Coatings"), ("/printing-inks", "Inks"),
         ("/news", "News"), ("#top", "Top")]
got = picked(links)
kinds = [k for k, _ in got]
r.check("the home page comes first", got[0] == ("home", HOME), str(got))
r.check("one about page (the first)", [u for k, u in got if k == "about"] ==
        ["https://www.acme-coatings.example/about-us/"], str(got))
r.check("two product pages (the first two)", [u for k, u in got if k == "product"] ==
        ["https://www.acme-coatings.example/products/",
         "https://www.acme-coatings.example/industrial-coatings"], str(got))
r.check("never more than 4 pages", len(got) <= 1 + pages.MAX_ABOUT + pages.MAX_PRODUCT, str(kinds))

print("Other sites, files and repeats are skipped:")
got = picked([("https://other-site.example/products", "Products"), ("/catalogue.pdf", "Catalogue"),
              ("mailto:info@acme-coatings.example", "Products"), ("/products#x", "Products"),
              ("/products", "Products again"), ("https://acme-coatings.example/about", "About")])
urls = [u for _, u in got]
r.check("another site's page is skipped", not any("other-site" in u for u in urls), str(urls))
r.check("a PDF is skipped", not any(u.endswith(".pdf") for u in urls), str(urls))
r.check("a mailto link is skipped", not any(u.startswith("mailto") for u in urls), str(urls))
r.check("the same page twice is picked once", urls.count("https://www.acme-coatings.example/products") == 1,
        str(urls))
r.check("www and bare host count as the same site", "https://acme-coatings.example/about" in urls, str(urls))
got = picked([("/?page_id=7", "Products"), ("/?page_id=9", "About us")])
r.check("a query-string page keeps its query (WordPress ?page_id=)",
        sorted(got[1:]) == [("about", "https://www.acme-coatings.example/?page_id=9"),
                            ("product", "https://www.acme-coatings.example/?page_id=7")], str(got))

print("Visible text:")
html = ("<html><head><title>T</title><style>.a{}</style></head><body><script>var x=1;</script>"
        "<p>We make   industrial\n coatings.</p><noscript>enable js</noscript><svg><text>logo</text></svg>"
        "</body></html>")
text = pages.visible_text(html)
r.check("scripts, styles, noscript and svg removed; spaces evened out",
        text == "We make industrial coatings.", repr(text))
r.check("word count", pages.word_count(text) == 4, str(pages.word_count(text)))
r.check("bytes with a declared charset are read with it",
        pages.visible_text("<p>Peinture résistante</p>".encode("latin-1"), "iso-8859-1") ==
        "Peinture résistante")

print("Fetch helper (offline parts):")
f = web.Fetched(url="x", content_type="text/html", body="Café".encode("utf-8"))
r.check("no declared charset: read as UTF-8, not Latin-1", f.text() == "Café", repr(f.text()))
f = web.Fetched(url="x", content_type="text/html; charset=ISO-8859-1", body="Café".encode("latin-1"))
r.check("a declared charset is used", f.charset() == "iso-8859-1" and f.text() == "Café", repr(f.text()))
f = web.Fetched(url="x", content_type="text/html", body=b"\xff\xfe bad")
r.check("undecodable bytes never crash", isinstance(f.text(), str))
r.check("a non-web address is refused without a request",
        web.fetch("file:///etc/passwd").error == "not an http or https address")
with tempfile.TemporaryDirectory() as tmp:
    existing = Path(tmp) / "already.csv"
    existing.write_text("keep me")
    got = web.download("https://example.invalid/x.csv", existing)
    r.check("download refuses to overwrite an existing file (and makes no request)",
            "not overwritten" in got.error and existing.read_text() == "keep me", got.error)
r.check("one shared User-Agent, kept for Phase 2", web.USER_AGENT.startswith("Mozilla/5.0 (compatible; DKC-LeadGen/"))

print("Redirect rules (Daniel, 14 Oct 2026):")
ok = web.gov_only
r.check("download: ec.gc.ca to az.ec.gc.ca is followed",
        ok("https://data-donnees.ec.gc.ca/a.csv", "https://data-donnees.az.ec.gc.ca/a.csv"))
r.check("download: to www150.statcan.gc.ca is followed", ok("https://x.gc.ca/", "https://www150.statcan.gc.ca/f"))
r.check("download: within the same host is followed", ok("https://open.canada.ca/a", "https://open.canada.ca/b"))
for target in ("https://evil.example/a.csv", "https://notgc.ca/a.csv", "https://gc.ca.evil.example/a.csv",
               "https://open.canada.ca/a.csv", "ftp://data.ec.gc.ca/a.csv"):
    r.check(f"download: a redirect to {target} is refused", not ok("https://data.ec.gc.ca/a.csv", target))
r.check("fetch: a redirect to another domain is followed (sites move)",
        web.any_host("https://old-name.example/", "https://new-name.example/"))
r.check("fetch: a redirect to a non-web address is refused", not web.any_host("https://a.example/", "mailto:x@a.example"))

print("HTML guard for data files:")
r.check("text/html is a web page", web.looks_like_html("text/html; charset=utf-8", b"a,b\n"))
r.check("a page labelled as a file is still a web page",
        web.looks_like_html("application/octet-stream", b"\xef\xbb\xbf  <!DOCTYPE html><html lang=en>"))
r.check("a CSV is not a web page", not web.looks_like_html("text/csv", b"NPRI_ID,Company_Name\n1,x\n"))
r.check("a CSV with no declared type is not a web page", not web.looks_like_html("", b"a,b\n1,2\n"))

print("End to end against a throwaway local server (no internet):")
import http.server  # noqa: E402
import threading  # noqa: E402

log = []
CSV = b"col_a,col_b\n1,2\n"


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        log.append((self.headers.get("Host", ""), self.path))
        port = self.server.server_address[1]
        routes = {
            "/robots.txt": (200, "text/plain", b"User-agent: *\nDisallow: /private\n"),
            "/data.csv": (200, "text/csv", CSV),
            "/page.csv": (200, "text/html; charset=utf-8", b"<!doctype html><html><body>app</body></html>"),
            "/sneaky.csv": (200, "application/octet-stream", b"<!DOCTYPE html><html><body>app</body></html>"),
            "/ok": (200, "text/html", b"<html><body><p>Industrial coatings maker.</p></body></html>"),
        }
        redirects = {
            "/to-same": "/data.csv",
            "/to-other": "http://other-host.example/data.csv",
            "/to-localhost-csv": f"http://localhost:{port}/data.csv",
            "/moved": f"http://localhost:{port}/ok",
            "/moved-private": f"http://localhost:{port}/private",
        }
        if self.path in redirects:
            self.send_response(301)
            self.send_header("Location", redirects[self.path])
            self.end_headers()
            return
        status, ctype, body = routes.get(self.path, (404, "text/plain", b"not found"))
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
threading.Thread(target=server.serve_forever, daemon=True).start()
base = f"http://127.0.0.1:{server.server_address[1]}"
web.MIN_GAP_S = 0
try:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        got = web.download(base + "/data.csv", tmp / "a.csv")
        r.check("download: a CSV is saved whole", not got.error and (tmp / "a.csv").read_bytes() == CSV, got.error)
        for path in ("/page.csv", "/sneaky.csv"):
            got = web.download(base + path, tmp / "b.csv")
            r.check(f"download: an HTML reply ({path}) is refused and nothing is written",
                    "web page" in got.error and not list(tmp.glob("b.csv*")), got.error)
        got = web.download(base + "/data.csv", tmp / "f.csv", check_head=lambda b: "" if b"NPRI_ID" in b else "no NPRI_ID")
        r.check("download: a file that fails the header check is refused and nothing is written",
                "header check: no NPRI_ID" in got.error and not list(tmp.glob("f.csv*")), got.error)
        got = web.download(base + "/to-same", tmp / "c.csv")
        r.check("download: a redirect within the same host is followed",
                not got.error and (tmp / "c.csv").read_bytes() == CSV, got.error)
        got = web.download(base + "/to-other", tmp / "d.csv")
        r.check("download: a redirect to a non-.gc.ca host is refused, without asking that host",
                "refused" in got.error and not list(tmp.glob("d.csv*")), got.error)
        got = web.download(base + "/to-localhost-csv", tmp / "e.csv")
        r.check("download: a redirect to another host name (localhost) is refused too",
                "refused" in got.error, got.error)

    log.clear()
    got = web.fetch(base + "/moved")
    host = f"localhost:{server.server_address[1]}"
    r.check("fetch: follows a redirect to another host and keeps the final address",
            got.ok and got.final_url == f"http://{host}/ok", f"{got.error} {got.final_url}")
    r.check("fetch: robots.txt is read on the final host before its page",
            log.index((host, "/robots.txt")) < log.index((host, "/ok")), str(log))
    got = web.fetch(base + "/moved-private")
    r.check("fetch: a redirect to a page the final host's robots.txt disallows is refused",
            "robots.txt" in got.error and (host, "/private") not in log, f"{got.error} {log}")
    r.check("fetch: a disallowed page says it was blocked (not 'couldn't be read')",
            got.error.startswith("blocked by robots.txt"), got.error)

    for code in (500, 401, 403, 429, 404):
        class OddRobots(Handler):
            """robots.txt answers with `code`: 5xx, 401, 403 and 429 leave the site alone (the message
            says why; code review, 19 Oct 2026); 404 means there's no robots.txt, so pages may be read."""
            def do_GET(self, code=code):
                log.append((self.headers.get("Host", ""), self.path))
                self.send_response(code if self.path == "/robots.txt" else 200)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                self.wfile.write(b"<html><body><p>Page text.</p></body></html>")

        odd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), OddRobots)
        threading.Thread(target=odd.serve_forever, daemon=True).start()
        try:
            log.clear()
            got = web.fetch(f"http://127.0.0.1:{odd.server_address[1]}/ok")
            if code == 404:
                r.check("fetch: no robots.txt (HTTP 404) lets the page be read", got.ok, got.error)
            else:
                r.check(f"fetch: robots.txt answering HTTP {code} stops the page, and the message says why",
                        f"couldn't be read (HTTP {code})" in got.error and not any(p == "/ok" for _, p in log),
                        f"{got.error} {log}")
        finally:
            odd.shutdown()
finally:
    server.shutdown()

sys.exit(r.finish())
