"""Helpers shared by the saved tests that run against the local stack (Gate S step 9).

Standard library only. Requests go to the test workflow on localhost; database
reads run as postgres inside the container, over its own socket (no password).
"""

import json
import subprocess
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WEBHOOK = "http://localhost:5690/webhook/lead-gen-test"
TIMEOUT_S = 30


def send(body, front_end=None):
    """POSTs body as JSON to the test workflow, with any front-end options (beside the request, such as
    company_limit) in the address. Never run=real: a saved case is always a test run.
    Returns (http status, parsed reply or raw text)."""
    front_end = front_end or {}
    if "run" in front_end:
        raise ValueError("a saved case can't choose a real run")
    url = WEBHOOK + ("?" + urllib.parse.urlencode(front_end) if front_end else "")
    data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST",
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_S) as resp:
            status, raw = resp.status, resp.read().decode("utf-8")
    except urllib.error.HTTPError as err:
        status, raw = err.code, err.read().decode("utf-8")
    try:
        return status, json.loads(raw)
    except ValueError:
        return status, raw


def sql(query):
    """Runs one read-only query on leadgen as postgres. Returns the rows as lists of text."""
    out = subprocess.run(
        ["docker", "compose", "exec", "-T", "postgres",
         "psql", "-X", "-q", "-t", "-A", "-F", "\t", "-v", "ON_ERROR_STOP=1",
         "-U", "postgres", "-d", "leadgen", "-c", query],
        cwd=ROOT, capture_output=True, text=True, timeout=TIMEOUT_S, check=True)
    return [line.split("\t") for line in out.stdout.splitlines() if line]


def one(query):
    """One value from a query."""
    rows = sql(query)
    return rows[0][0] if rows else None


class Results:
    """pass/FAIL lines in the same style as the shell tests, and the exit code."""

    def __init__(self, title):
        self.title, self.passed, self.failed = title, 0, 0

    def check(self, label, ok, detail=""):
        if ok:
            print(f"pass  {label}")
            self.passed += 1
        else:
            print(f"FAIL  {label}" + (f"\n      {detail}" if detail else ""))
            self.failed += 1
        return ok

    def finish(self):
        print(f"{self.title}: {self.passed} passed, {self.failed} failed.")
        return 0 if self.failed == 0 else 1
