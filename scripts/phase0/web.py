"""Polite fetching of public web pages and open-data files for Phase 0 (review P24).

Every request goes through fetch() or download(), which apply the same rules:
- never more than 30 seconds waiting for data; a page's body must also arrive within 30 seconds,
  under a size limit (bulk open-data files stream to disk with a longer overall limit, download());
- at least 2 seconds between requests to the same host, robots.txt fetches included;
- redirects are followed one hop at a time, at most 5, so each hop can be checked:
  fetch() (company websites) follows a redirect to any host, because sites often move to a new
  domain, and checks robots.txt on each host before asking it for the page; the final address is
  kept. download() (government files) follows a redirect only within the same host or to a host
  ending in .gc.ca (Daniel, 14 Oct 2026);
- robots.txt respected for pages (open-data downloads are asked for by their publisher's own link);
- fetch() retries up to 2 times, only on timeouts, connection errors, 429 and 5xx, with growing
  waits (a Retry-After the site sends is honoured, up to 30 seconds);
- download() refuses an HTML reply (a page, not the data file) and writes nothing;
- no browser: plain HTTP, the way n8n's HTTP node reads a page, so the Phase 0 readable-text
  count matches what Phase 2 will see.

Nothing here prints page content; callers decide what to keep (raw in data/phase0/).
"""

import time
import urllib.robotparser
from dataclasses import dataclass, field
from urllib.parse import urljoin, urlsplit

import requests

# Reused by the Phase 2 HTTP nodes so both read the same pages (STATUS.md, Phase 0 step 1).
USER_AGENT = "Mozilla/5.0 (compatible; DKC-LeadGen/0.1; public company pages only)"
ROBOTS_AGENT = "DKC-LeadGen"

TIMEOUT_S = 30
PAGE_MAX_BYTES = 3 * 1024 * 1024
MIN_GAP_S = 2.0
MAX_RETRIES = 2
RETRY_WAITS_S = (2, 4)
RETRY_AFTER_CAP_S = 30
MAX_REDIRECTS = 5
DOWNLOAD_MAX_BYTES = 2 * 1024 ** 3
DOWNLOAD_DEADLINE_S = 15 * 60
PAGE_ACCEPT = "text/html,application/xhtml+xml;q=0.9,*/*;q=0.5"

_session = requests.Session()
_session.headers.update({"User-Agent": USER_AGENT, "Accept-Language": "en-CA,en;q=0.8"})
_last_hit = {}   # host -> time of the last request to it
_robots = {}     # scheme://host -> RobotFileParser, or None when robots.txt couldn't be read (5xx, timeout)
_robots_why = {}  # scheme://host -> why its robots.txt couldn't be read, for the error message


@dataclass
class Fetched:
    url: str
    final_url: str = ""
    status: int = 0
    content_type: str = ""
    body: bytes = b""
    error: str = ""          # set when nothing usable came back: the reason, for the set-aside count
    attempts: int = 0
    notes: list = field(default_factory=list)   # redirect hops, download size
    retry_after: str = ""

    @property
    def ok(self):
        return not self.error and 200 <= self.status < 300

    def charset(self):
        """The charset the server declared, or "" (HTML parsers then read the page's own meta tag)."""
        for part in self.content_type.split(";")[1:]:
            key, _, value = part.strip().partition("=")
            if key.lower() == "charset" and value:
                return value.strip("\"' ").lower()
        return ""

    def text(self):
        """The body as text: the declared charset, else UTF-8, else Windows-1252 (never fails)."""
        for enc in (self.charset(), "utf-8"):
            if enc:
                try:
                    return self.body.decode(enc)
                except (LookupError, UnicodeDecodeError):
                    pass
        return self.body.decode("cp1252", errors="replace")


def _host(url):
    return (urlsplit(url).hostname or "").lower()


def any_host(_from_url, to_url):
    """fetch()'s redirect rule: any http or https address."""
    return urlsplit(to_url).scheme in ("http", "https")


def gov_only(from_url, to_url):
    """download()'s redirect rule: the same host, or a host ending in .gc.ca, over http or https."""
    host = _host(to_url)
    return (urlsplit(to_url).scheme in ("http", "https")
            and (host == _host(from_url) or host == "gc.ca" or host.endswith(".gc.ca")))


def looks_like_html(content_type, first_bytes):
    """True when a reply is a web page: by its declared type, or by how its first bytes start."""
    if content_type.split(";")[0].strip().lower() in ("text/html", "application/xhtml+xml"):
        return True
    head = first_bytes.lstrip(b"\xef\xbb\xbf \t\r\n")[:64].lower()
    return head.startswith((b"<!doctype html", b"<html", b"<head", b"<?xml version")) and b"html" in head


def _pace(url):
    host = _host(url)
    wait = _last_hit.get(host, 0) + MIN_GAP_S - time.monotonic()
    if wait > 0:
        time.sleep(wait)
    _last_hit[host] = time.monotonic()


def _open(url, accept, *, redirect_ok, check_robots, got):
    """GETs url, following redirects by hand under redirect_ok. Returns the open response, or None
    with got.error set. Network exceptions are left to the caller."""
    current = url
    for _ in range(MAX_REDIRECTS + 1):
        if check_robots and not allowed_by_robots(current):
            parts = urlsplit(current)
            why = _robots_why.get(f"{parts.scheme}://{parts.netloc.lower()}")
            got.error = (f"robots.txt on {_host(current)} couldn't be read ({why}), so the page wasn't fetched"
                         if why else f"blocked by robots.txt on {_host(current)}")
            return None
        _pace(current)
        resp = _session.get(current, timeout=(10, TIMEOUT_S), stream=True, allow_redirects=False,
                            headers={"Accept": accept})
        if not resp.is_redirect:
            got.status, got.final_url = resp.status_code, current
            got.content_type = resp.headers.get("Content-Type", "")
            got.retry_after = resp.headers.get("Retry-After", "")
            return resp
        nxt = urljoin(current, resp.headers["Location"])
        got.notes.append(f"redirect {resp.status_code} to {nxt}")
        resp.close()
        if not redirect_ok(current, nxt):
            got.error = f"redirect from {_host(current)} to {_host(nxt) or nxt} refused"
            return None
        current = nxt
    got.error = f"more than {MAX_REDIRECTS} redirects"
    return None


def _get_once(url, max_bytes, accept, *, redirect_ok=any_host, check_robots=True):
    """One GET (redirects included). The body must arrive within TIMEOUT_S. Returns Fetched."""
    got = Fetched(url=url)
    try:
        resp = _open(url, accept, redirect_ok=redirect_ok, check_robots=check_robots, got=got)
        if resp is None:
            return got
        with resp:
            started, chunks, size = time.monotonic(), [], 0
            for chunk in resp.iter_content(64 * 1024):
                size += len(chunk)
                if size > max_bytes:
                    got.error = f"larger than {max_bytes} bytes"
                    return got
                if time.monotonic() - started > TIMEOUT_S:
                    got.error = f"timed out after {TIMEOUT_S} s"
                    return got
                chunks.append(chunk)
            got.body = b"".join(chunks)
    except requests.exceptions.Timeout:
        got.error = f"timed out after {TIMEOUT_S} s"
    except requests.exceptions.SSLError as err:
        got.error = f"SSL error: {type(err).__name__}"
    except requests.exceptions.ConnectionError as err:
        got.error = f"connection error: {type(err).__name__}"
    except requests.exceptions.RequestException as err:
        got.error = f"request error: {type(err).__name__}"
    return got


def _retryable(got):
    if got.error.startswith(("timed out", "connection error")):
        return True
    return not got.error and (got.status == 429 or got.status >= 500)


def _retry_wait(got, attempt):
    if got.retry_after.strip().isdigit():
        return min(int(got.retry_after.strip()), RETRY_AFTER_CAP_S)
    return RETRY_WAITS_S[min(attempt, len(RETRY_WAITS_S) - 1)]


def allowed_by_robots(url):
    """True if robots.txt lets ROBOTS_AGENT fetch url. Missing robots.txt (other 4xx) allows;
    an unreadable one (5xx, timeout, connection error) disallows, to stay on the safe side, and so
    do 401, 403 (the site refuses us) and 429 (the site is asking us to slow down): code review,
    19 Oct 2026; until then those three were read as "no robots.txt".
    robots.txt itself may redirect (to another host too); the file it lands on is the one read."""
    parts = urlsplit(url)
    base = f"{parts.scheme}://{parts.netloc.lower()}"
    if base not in _robots:
        got = _get_once(base + "/robots.txt", 512 * 1024, "text/plain,*/*;q=0.5",
                        redirect_ok=any_host, check_robots=False)
        if got.error or got.status >= 500 or got.status in (401, 403, 429):
            _robots[base] = None
            _robots_why[base] = got.error or f"HTTP {got.status}"
        else:
            parser = urllib.robotparser.RobotFileParser()
            if 400 <= got.status < 500:
                parser.allow_all = True
            else:
                parser.parse(got.text().splitlines())
            _robots[base] = parser
    parser = _robots[base]
    return parser is not None and parser.can_fetch(ROBOTS_AGENT, url)


def fetch(url, *, max_bytes=PAGE_MAX_BYTES, check_robots=True, accept=PAGE_ACCEPT):
    """GET url under the rules above. Never raises for network or HTTP problems: the reason
    is in .error (or a non-2xx .status), so one bad site is set aside and the run carries on.
    .final_url is the address the page finally came from (after any redirects)."""
    if urlsplit(url).scheme not in ("http", "https"):
        return Fetched(url=url, error="not an http or https address")
    got = None
    for attempt in range(MAX_RETRIES + 1):
        if attempt:
            time.sleep(_retry_wait(got, attempt - 1))
        got = _get_once(url, max_bytes, accept, redirect_ok=any_host, check_robots=check_robots)
        got.attempts = attempt + 1
        if not _retryable(got):
            break
    return got


def download(url, dest, *, max_bytes=DOWNLOAD_MAX_BYTES, deadline_s=DOWNLOAD_DEADLINE_S, check_head=None):
    """Streams a bulk open-data file to dest (a Path), via dest.partial, renamed only when complete.
    Same pacing and 30-second wait-for-data limit as fetch(); redirects only within the same host
    or to .gc.ca hosts; an HTML reply is refused before anything is written; no retries (re-run the
    step instead). check_head, if given, gets the first bytes and returns "" or a reason to refuse,
    again before anything is written. Refuses to overwrite an existing file.
    Returns Fetched (.body empty; size in .notes)."""
    if dest.exists():
        return Fetched(url=url, error=f"{dest.name} already exists: not overwritten")
    if urlsplit(url).scheme not in ("http", "https"):
        return Fetched(url=url, error="not an http or https address")
    partial = dest.with_name(dest.name + ".partial")
    got, size = Fetched(url=url, attempts=1), 0
    try:
        resp = _open(url, "*/*", redirect_ok=gov_only, check_robots=False, got=got)
        if resp is None:
            return got
        with resp:
            if not 200 <= resp.status_code < 300:
                got.error = f"HTTP {resp.status_code}"
                return got
            started = time.monotonic()
            chunks = resp.iter_content(1024 * 1024)
            first = next(chunks, b"")
            if looks_like_html(got.content_type, first):
                got.error = f"the reply is a web page ({got.content_type or 'HTML'}), not a data file"
                return got
            reason = check_head(first) if check_head else ""
            if reason:
                got.error = f"refused by the header check: {reason}"
                return got
            with open(partial, "wb") as out:
                out.write(first)
                size = len(first)
                for chunk in chunks:
                    size += len(chunk)
                    if size > max_bytes:
                        got.error = f"larger than {max_bytes} bytes"
                        break
                    if time.monotonic() - started > deadline_s:
                        got.error = f"not finished after {deadline_s} s"
                        break
                    out.write(chunk)
    except requests.exceptions.RequestException as err:
        got.error = f"download error: {type(err).__name__}"
    if got.error:
        partial.unlink(missing_ok=True)
        return got
    partial.rename(dest)
    got.notes.append(f"bytes={size}")
    return got
