"""Which pages of a company site are read, and their visible text (Phase 0; reused in Phase 2).

Gemini sees public home, about and product page text only (Daniel, 14 Oct 2026). The picker
chooses, from links on the home page, at most one about page and two product pages on the same
site. A link is never picked if its address or its link text looks like a people page (team,
staff, leadership, contact, careers and the like): the deny rule is checked first and always wins.
"""

import re
from urllib.parse import unquote, urljoin, urlsplit, urlunsplit

from bs4 import BeautifulSoup

MAX_ABOUT = 1
MAX_PRODUCT = 2

# Checked against the link's address path and its text, lower case, with - _ / . turned into spaces.
DENY = re.compile(
    r"\b(our )?(team|teams|staff|people|leadership|leaders|management|executives?|board|directors?"
    r"|contacts?|contact us|careers?|jobs?|employment|hiring|join us|work with us|meet|bios?|profiles?"
    r"|who s who|whos who|our founders?|founders?|owners?|personnel|sales reps?|representatives?|find a rep"
    r"|login|log in|sign in|account|cart|checkout|privacy|terms|cookies?|sitemap|news|blog|events?)\b")
ABOUT = re.compile(r"\b(about|about us|company|our company|who we are|our story|history|overview)\b")
PRODUCT = re.compile(
    r"\b(products?|product range|solutions?|coatings?|inks?|paints?|pigments?|dispersions?|colou?rants?"
    r"|resins?|additives?|powders?|finishes|capabilities|services|industries|markets|applications"
    r"|manufacturing|brands?|catalogue|catalog)\b")
SKIP_FILES = re.compile(r"\.(pdf|jpe?g|png|gif|svg|webp|zip|docx?|xlsx?|pptx?|mp4|mov)$", re.I)


def _words(s):
    """Lower case, %-escapes decoded, everything but letters and digits turned into single spaces."""
    return re.sub(r"[^a-z0-9]+", " ", unquote(s).lower()).strip()


def _same_site(a, b):
    strip = lambda host: host.lower().split(":")[0].removeprefix("www.")
    return strip(urlsplit(a).netloc) == strip(urlsplit(b).netloc)


def _clean(url):
    """Lower-case host, "/" for an empty path, fragment dropped (the query stays: ?page_id=12)."""
    p = urlsplit(url)
    return urlunsplit((p.scheme, p.netloc.lower(), p.path or "/", p.query, ""))


def _where(url):
    p = urlsplit(url)
    return f"{p.path} {p.query}"


def is_denied(url, link_text=""):
    """True if the address (path and query) or the link text looks like a people, contact or account page."""
    return bool(DENY.search(_words(_where(url))) or DENY.search(_words(link_text)))


def pick_pages(home_url, html):
    """[(kind, url)] to read: ("home", home_url), then up to one "about" and two "product" pages.
    home_url is the address the home page finally loaded from (after redirects)."""
    soup = BeautifulSoup(html, "html.parser")
    home = _clean(home_url)
    picked, seen = [("home", home)], {home}
    about, product = [], []
    for a in soup.find_all("a", href=True):
        url = _clean(urljoin(home_url, a["href"]))
        text = a.get_text(" ", strip=True)
        if (url in seen or not url.startswith(("http://", "https://")) or not _same_site(url, home)
                or SKIP_FILES.search(urlsplit(url).path) or is_denied(url, text)):
            continue
        seen.add(url)
        path_words, text_words = _words(_where(url)), _words(text)
        if len(about) < MAX_ABOUT and (ABOUT.search(path_words) or ABOUT.search(text_words)):
            about.append(("about", url))
        elif len(product) < MAX_PRODUCT and (PRODUCT.search(path_words) or PRODUCT.search(text_words)):
            product.append(("product", url))
    return picked + about + product


def visible_text(html, charset=""):
    """The text a reader sees: scripts, styles and other non-text parts removed, spaces evened out."""
    soup = BeautifulSoup(html, "html.parser", from_encoding=charset or None) if isinstance(html, bytes) \
        else BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "noscript", "template", "svg", "iframe", "head"]):
        tag.decompose()
    return re.sub(r"\s+", " ", soup.get_text(" ")).strip()


def word_count(text):
    return len(text.split())
