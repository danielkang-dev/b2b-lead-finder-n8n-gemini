#!/usr/bin/env python3
"""Saved unit cases against the n8n sub-workflows (Phase 2 step 5).

Each file in tests/units/ names a unit and its cases. All of a file's inputs go
through the test workflow's unit route in one request (POST
http://localhost:5690/webhook/lead-gen-test-unit, localhost only), and each
output is compared with what its case expects. Units on the route make no
outside call and spend nothing; made-up values only.

A case's input is the file's base_input (if any) with the case's own keys on
top. expect compares only the keys it names: a dict by its named keys, a list
element by element (same length), anything else exactly. problems (the fields
in normalise_problems) is checked when the output has normalise_problems.
A case can also say:
  then_save               the normalised domain is saved with save_company() as
                          the data login, inside BEGIN ... ROLLBACK (nothing
                          kept), and must be added, not set aside (gate 2)
  value_not_in_problems   this text must not appear in normalise_problems
Also checked: the route refuses a unit that isn't on its list, and an empty
list of items.

Usage:  python3 tests/unit_cases.py        Exit 0 = every case passed.
Standard library only.
"""

import json
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from leadgen_test_lib import ROOT, TIMEOUT_S, Results  # noqa: E402

UNIT_ROUTE = "http://localhost:5690/webhook/lead-gen-test-unit"
r = Results("Unit cases")


def post(body):
    """POSTs body to the unit route. Returns (http status, parsed reply or raw text)."""
    req = urllib.request.Request(UNIT_ROUTE, data=json.dumps(body).encode("utf-8"), method="POST",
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


def save_as_data_login(domain):
    """save_company() with this domain, as leadgen_app, rolled back. Returns 'outcome|reason'."""
    if "$v$" in domain:
        return "refused: the value holds the quoting marker"
    sql = ("BEGIN;\n"
           "SELECT outcome || '|' || coalesce(reason, '') FROM save_company("
           "'unit-test', 'normalise-gate-2', 'Acme Coatings (made up)', p_domain => $v$" + domain + "$v$);\n"
           "ROLLBACK;\n")
    out = subprocess.run(["docker", "compose", "exec", "-T", "postgres", "psql", "-X", "-q", "-t", "-A",
                          "-v", "ON_ERROR_STOP=1", "-U", "leadgen_app", "-d", "leadgen"],
                         input=sql, cwd=ROOT, capture_output=True, text=True, timeout=TIMEOUT_S)
    lines = [line for line in out.stdout.splitlines() if "|" in line]
    return lines[0] if out.returncode == 0 and lines else f"error: {(out.stderr or out.stdout).strip()[:200]}"


def matches(expected, actual):
    """True when actual has what expected names: dicts by their named keys, lists element by element."""
    if isinstance(expected, dict):
        return isinstance(actual, dict) and all(k in actual and matches(v, actual[k]) for k, v in expected.items())
    if isinstance(expected, list):
        return (isinstance(actual, list) and len(actual) == len(expected)
                and all(matches(e, a) for e, a in zip(expected, actual)))
    return expected == actual and type(expected) is type(actual) or (expected is None and actual is None)


def run_file(path):
    spec = json.loads(path.read_text(encoding="utf-8"))
    cases = spec["cases"]
    print(f"{path.name} (unit {spec['unit']}, {len(cases)} cases):")
    items = [{**spec.get("base_input", {}), **c["input"]} for c in cases]
    status, reply = post({"unit": spec["unit"], "items": items})
    got = len(reply.get("items", [])) if isinstance(reply, dict) else 0
    if not r.check(f"{spec['unit']}: the route answers with every item",
                   status == 200 and isinstance(reply, dict) and reply.get("ok") is True and got == len(cases),
                   f"HTTP {status}, {got} item(s) for {len(cases)} case(s): {str(reply)[:300]}"):
        return
    for case, out in zip(cases, reply["items"]):
        wrong = [f"{k}: got {str(out.get(k))[:300]}, expected {v!r}" for k, v in case.get("expect", {}).items()
                 if k not in out or not matches(v, out[k])]
        problems = out.get("normalise_problems")
        got_fields = sorted(p.get("field") for p in problems) if isinstance(problems, list) else None
        if (problems is not None or "problems" in case) and got_fields != sorted(case.get("problems", [])):
            wrong.append(f"problems: got {problems!r}, expected fields {sorted(case.get('problems', []))}")
        wrong += [f"{k} should be absent, got {out[k]!r}" for k in case.get("absent", []) if k in out]
        hidden = case.get("value_not_in_problems")
        if hidden and hidden in json.dumps(problems):
            wrong.append(f"normalise_problems shows the value: {problems!r}")
        r.check(case["name"], not wrong, "; ".join(wrong))
        if case.get("then_save") and not wrong:
            raw = save_as_data_login(case["input"]["domain"]).split("|")[0]
            saved = save_as_data_login(out["domain"])
            r.check(f"{case['name']}: saved as {out['domain']!r} (outcome added), where the value as sent "
                    f"would be set aside", saved.startswith("added|") and raw == "set_aside",
                    f"normalised: {saved}; as sent: {raw}")


def wait_for_route():
    """n8n registers webhooks a few seconds after it reports healthy (seen 21 Oct 2026, straight after
    scripts/n8n_import.sh restarts it): waits up to a minute while the route answers 404."""
    for _ in range(30):
        status, _ = post({"unit": "none", "items": []})
        if status != 404:
            return
        time.sleep(2)


def main():
    wait_for_route()
    files = sorted((ROOT / "tests" / "units").glob("*.json"))
    r.check("there are saved unit case files", bool(files), "none in tests/units/")
    for path in files:
        run_file(path)

    print("The unit route itself:")
    status, reply = post({"unit": "find_website", "items": [{"name": "Acme"}]})
    r.check("a unit that isn't on the route's list is refused (HTTP 422)",
            status == 422 and isinstance(reply, dict) and reply.get("ok") is False,
            f"HTTP {status}: {str(reply)[:200]}")
    status, reply = post({"unit": "normalise", "items": []})
    r.check("an empty list of items is refused (HTTP 422)",
            status == 422 and isinstance(reply, dict) and reply.get("ok") is False,
            f"HTTP {status}: {str(reply)[:200]}")
    return r.finish()


if __name__ == "__main__":
    sys.exit(main())
