"""MVP session 3 step 6: import Daniel's Clay or Apollo contact export. Prints counts and titles only.

Usage:
  .venv/bin/python scripts/import_contacts.py <file in data/imports/> --source clay|apollo [--profile sample]
                                              [--show-columns] [--map field=Header ...]

  --show-columns  reads the header row only and prints which column feeds which field; nothing is saved.
  --map           names the column for a field when the header isn't one the importer knows, or is ambiguous.

How it works (decisions of 9 and 11 Nov 2026; docs/2026-11-11-pipeda-note.md):
  - Reads only files inside data/imports/ (git-ignored). The file is never changed.
  - Columns by header name (case and punctuation ignored); a field two columns could feed stops the import.
  - Company: by company_id (Clay keeps the input file's), else by website, never by name alone. A row with both
    must agree, else it's set aside (the database decides: save_contact_rows, 0011).
  - Title group by the profile's approved variants (scripts/titles.py). A title in no group isn't saved; the
    title (never the name) goes on the unmatched list for Daniel to sort.
  - Work details only: work email and work direct phone. Mobile, home and other phones aren't read; an email on
    a free-mail domain isn't saved. No guessed emails: an email the vendor marks guessed, invalid or
    undeliverable isn't saved, nor one whose status the importer doesn't know. The person can still be saved by
    name.
  - CASL basis "vendor" on every saved email (where it came from; not consent to email: see the note).
  - Do-not-contact is checked by save_contact() for each row (0010). Re-running the same file adds nothing.
  - One run log row per run in contact_imports (counts, unmatched titles).
"""

import argparse
import csv
import hashlib
import io
import json
import re
import secrets
import subprocess
import sys
from collections import Counter
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
IMPORTS = ROOT / "data" / "imports"
PROFILES = ROOT / "profiles"
TIMEOUT_S = 120
sys.path.insert(0, str(ROOT / "scripts"))

import titles  # noqa: E402

# Header names each field is read from (evened out: lower case, single spaces). Clay's columns are named in
# Daniel's own table, so these cover the usual names; --map covers the rest. Apollo's are its export headers.
FIELDS = {
    "company_id": ["company id"],
    "domain": ["domain", "website", "company domain", "company website", "company url"],
    "full_name": ["full name", "name", "person name", "contact name"],
    "first_name": ["first name"],
    "last_name": ["last name"],
    "title": ["title", "job title", "position", "job position"],
    "email": ["email", "work email", "email address", "business email"],
    "email_status": ["email status", "email validation", "validation status", "email verification",
                     "email verification status", "validation result"],
    "direct_phone": ["work direct phone", "direct phone", "work phone", "direct dial"],
}
# The vendor's email status, evened out, to the tool's: verified, unverified, or not saved (with why).
EMAIL_STATUS = {
    "verified": "verified", "valid": "verified", "deliverable": "verified", "safe to send": "verified",
    "unverified": "unverified", "likely to engage": "unverified", "catch all": "unverified",
    "accept all": "unverified", "risky": "unverified", "unknown": "unverified", "user managed": "unverified",
    "update required": "unverified", "new data available": "unverified", "": "unverified",
    "verifying": "unverified",  # Apollo, still being checked: not marked guessed or invalid (Daniel, 13 Nov 2026)
    "extrapolated": "guessed", "guessed": "guessed", "pattern": "guessed", "inferred": "guessed",
    "invalid": "invalid", "undeliverable": "invalid", "bounced": "invalid", "spamtrap": "invalid",
    "abuse": "invalid", "do not mail": "invalid", "unavailable": "invalid", "disposable": "invalid",
}
FREE_MAIL = {"gmail.com", "googlemail.com", "outlook.com", "hotmail.com", "hotmail.ca", "live.com", "live.ca",
             "msn.com", "yahoo.com", "yahoo.ca", "ymail.com", "icloud.com", "me.com", "mac.com", "aol.com",
             "protonmail.com", "proton.me", "gmx.com", "gmx.net", "mail.com", "zoho.com"}
EMAIL = re.compile(r"[^@\s]+@([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]([a-z0-9-]{0,61}[a-z0-9])?")
DOMAIN = re.compile(r"([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]([a-z0-9-]{0,61}[a-z0-9])?")
EXTENSION = re.compile(r"\s*(?:ext\.?|extension|x|#)\s*(\d{1,6})\s*$", re.IGNORECASE)


def header_key(text):
    return re.sub(r"[\W_]+", " ", str(text or "").lower()).strip()


def map_columns(headers, overrides=None):
    """{field: header} from the header row. Raises ValueError for a field two columns could feed, a column
    named in --map that isn't there, or a file missing what an import needs."""
    overrides = overrides or {}
    keyed = {}
    for h in headers:
        keyed.setdefault(header_key(h), []).append(h)
    found = {}
    for field, aliases in FIELDS.items():
        if field in overrides:
            if overrides[field] not in headers:
                raise ValueError(f"--map {field}: there's no column '{overrides[field]}'")
            found[field] = overrides[field]
            continue
        hits = [h for a in aliases for h in keyed.get(a, [])]
        if len(hits) > 1:
            raise ValueError(f"more than one column could be {field} ({', '.join(hits)}): name one with --map")
        if hits:
            found[field] = hits[0]
    unknown = set(overrides) - set(FIELDS)
    if unknown:
        raise ValueError(f"--map names a field the importer doesn't have: {', '.join(sorted(unknown))}")
    if "title" not in found:
        raise ValueError("no title column: every contact needs one for its title group")
    if not ({"full_name", "email"} & set(found) or {"first_name", "last_name"} <= set(found)):
        raise ValueError("no name or email column")
    if not {"company_id", "domain"} & set(found):
        raise ValueError("no company_id or website column: contacts are never matched by name alone")
    return found


def bare_domain(value):
    text = str(value or "").strip().lower()
    if not text:
        return None
    host = urlsplit(text if "//" in text else f"//{text}").hostname or ""
    host = host.rstrip(".").removeprefix("www.")
    return host if DOMAIN.fullmatch(host) else None


def clean_phone(value):
    """(+E.164 number, extension) for a North American or +country number, else (None, None)."""
    text = str(value or "").strip()
    if not text:
        return None, None
    ext = None
    m = EXTENSION.search(text)
    if m:
        ext, text = m.group(1), text[:m.start()]
    digits = re.sub(r"\D", "", text)
    if text.lstrip().startswith("+") and 8 <= len(digits) <= 15 and digits[0] != "0":
        return f"+{digits}", ext
    if len(digits) == 10 and digits[0] in "23456789":
        return f"+1{digits}", ext
    if len(digits) == 11 and digits[0] == "1" and digits[1] in "23456789":
        return f"+{digits}", ext
    return None, None


def clean(rows, cols, profile):
    """(rows for save_contact_rows, file-side counts, unmatched titles). Never returns or prints a name."""
    counts = Counter()
    unmatched = Counter()
    out = []
    for line, raw in enumerate(rows, start=2):
        counts["rows_in_file"] += 1
        get = lambda f: (raw.get(cols[f]) or "").strip() if f in cols else ""  # noqa: E731
        title = get("title")
        group, _ = titles.match(title, profile)
        if group is None:
            counts["not saved: title in no group"] += 1
            unmatched[title or "(no title)"] += 1
            continue
        name = get("full_name") or " ".join(x for x in (get("first_name"), get("last_name")) if x)
        email = get("email").lower() or None
        status = None
        if email:
            vendor_status = EMAIL_STATUS.get(header_key(get("email_status")))
            why = None
            if not EMAIL.fullmatch(email):
                why = "not an email address"
            elif email.split("@", 1)[1] in FREE_MAIL:
                why = "a free-mail address (work details only)"
            elif vendor_status is None:
                why = "an email status the importer doesn't know"
            elif vendor_status in ("guessed", "invalid"):
                why = f"marked {vendor_status} by the vendor"
            if why:
                counts[f"email not saved: {why}"] += 1
                email = None
            else:
                status = vendor_status
        phone, ext = clean_phone(get("direct_phone"))
        if get("direct_phone") and not phone:
            counts["phone not saved: not a phone number"] += 1
        if not name and not email:
            counts["not saved: no name and no usable email"] += 1
            continue
        cid = get("company_id")
        if cid and not cid.isdigit():
            counts["not saved: company_id not a whole number"] += 1
            continue
        domain = bare_domain(get("domain"))
        if get("domain") and not domain:
            counts["website not read: not a website"] += 1
        out.append({"row": line, "company_id": int(cid) if cid else None, "domain": domain,
                    "full_name": name or None, "title": title, "title_group": group, "email": email,
                    "email_status": status, "direct_phone": phone, "direct_phone_ext": ext if phone else None})
        counts[f"to save: {group}"] += 1
        if email:
            counts[f"to save: email {status}"] += 1
    return out, dict(counts), dict(unmatched)


def read_file(path, source, profile, overrides=None):
    """Everything the database call needs, from one file. Raises ValueError for a file it can't use."""
    data = path.read_bytes()
    text = data.decode("utf-8-sig")
    reader = csv.DictReader(io.StringIO(text, newline=""))
    if not reader.fieldnames:
        raise ValueError("the file has no header row")
    cols = map_columns(reader.fieldnames, overrides)
    rows, counts, unmatched = clean(list(reader), cols, profile)
    meta = {"source": source, "profile": profile["profile_id"], "file_name": path.name,
            "file_sha256": hashlib.sha256(data).hexdigest(), "counts": counts, "unmatched_titles": unmatched}
    return meta, rows, cols


def quoted(value):
    """A dollar-quoted SQL literal whose tag can't appear in the value."""
    while True:
        tag = f"$i{secrets.token_hex(6)}$"
        if tag not in value:
            return f"{tag}{value}{tag}"


def save_sql(meta, rows):
    return (f"SELECT save_contact_rows({quoted(json.dumps(meta, ensure_ascii=False))}::jsonb, "
            f"{quoted(json.dumps(rows, ensure_ascii=False))}::jsonb);")


def run_sql(sql):
    """Runs SQL as the data login over the container's socket; the SQL (with the contacts) goes in on stdin,
    never on a command line. Returns psql's output lines."""
    cmd = ["docker", "compose", "exec", "-T", "postgres", "psql", "-X", "-q", "-t", "-A", "-v", "ON_ERROR_STOP=1",
           "-U", "leadgen_app", "-d", "leadgen"]
    out = subprocess.run(cmd, cwd=ROOT, input=sql, capture_output=True, text=True, timeout=TIMEOUT_S)
    if out.returncode != 0:
        raise RuntimeError(f"the database call failed: {out.stderr.strip()[:300]}")
    return [x for x in out.stdout.splitlines() if x.strip()]


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("file", type=Path)
    ap.add_argument("--source", required=True, choices=["clay", "apollo"])
    ap.add_argument("--profile", default="sample")
    ap.add_argument("--show-columns", action="store_true")
    ap.add_argument("--map", action="append", default=[], metavar="field=Header")
    a = ap.parse_args(argv)
    if "data/" not in (ROOT / ".gitignore").read_text().splitlines():
        print("data/ isn't git-ignored: stopping.")
        return 1
    path = a.file.resolve()
    if path.parent != IMPORTS.resolve() or not path.is_file():
        print(f"Import stopped: the file must be in {IMPORTS.relative_to(ROOT)}/")
        return 1
    overrides = dict(x.split("=", 1) for x in a.map if "=" in x)
    if len(overrides) != len(a.map):
        print("Import stopped: --map takes field=Header")
        return 1
    if a.show_columns:
        with open(path, newline="", encoding="utf-8-sig") as f:
            headers = next(csv.reader(f), [])
        print(f"{path.name}: {len(headers)} columns.")
        try:
            cols = map_columns(headers, overrides)
        except ValueError as e:
            print(f"  Can't import as is: {e}")
            cols = None
        for field in FIELDS:
            print(f"  {field:<13} <- {(cols or {}).get(field, '(none)')}")
        used = set((cols or {}).values())
        print(f"  Not read: {', '.join(h for h in headers if h not in used) or 'none'}")
        return 0 if cols else 1
    profile = json.loads((PROFILES / f"{a.profile}.json").read_text(encoding="utf-8"))
    try:
        meta, rows, _ = read_file(path, a.source, profile, overrides)
        lines = run_sql(save_sql(meta, rows))
    except (ValueError, RuntimeError, subprocess.TimeoutExpired, UnicodeDecodeError) as e:
        print(f"Import stopped: {e}")
        return 1
    result = json.loads(next(x for x in lines if x.startswith("{")))
    c = result["counts"]
    print(f"{path.name} ({a.source}), sha256 {meta['file_sha256'][:12]}: import {result['contact_import_id']}.")
    for k, v in c.items():
        if k != "saved":
            print(f"  {k}: {v}")
    for k, v in sorted(c["saved"].items()):
        print(f"  saved, {k}: {v}")
    if meta["unmatched_titles"]:
        print("  Titles in no group (not saved), for Daniel to sort:")
        for t, n in sorted(meta["unmatched_titles"].items(), key=lambda x: (-x[1], x[0])):
            print(f"    {n} x {t}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
