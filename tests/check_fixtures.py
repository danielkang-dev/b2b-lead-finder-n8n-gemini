#!/usr/bin/env python3
"""Check the saved test files are sound before anything runs against them.

Usage:  python3 tests/check_fixtures.py        Exit 0 = all good.
        python3 tests/check_fixtures.py --slots X --cases Y --sample Z
                                               (fault tests only: check copies)

1. tests/slots.json: works out the contact slot rule (docs/CONTRACT.md
   section 8, with the P18 owner rule of 20 Oct 2026) from scratch for every
   case and every n from 1 to 5, and compares the answer with the saved table.
   Also checks the sample profile still has the group maximums and owner rules
   the cases assume. (tests/title_cases.py runs scripts/slots.py on the table.)
2. tests/requests/input_check_cases.json: names unique, every case complete,
   no spend-cap message with a hard-coded number, every from_setting
   placeholder names a real setting, front_end holds company_limit only.

Prints case names and paths only, never profile values. Standard library only.
"""

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SLOTS = ROOT / "tests" / "slots.json"
CASES = ROOT / "tests" / "requests" / "input_check_cases.json"
SAMPLE = ROOT / "profiles" / "sample.json"

# What the slot cases assume (sample profile): normal maximums and owner size limit.
MAX = {"technical": 3, "purchasing": 2, "owner": 1}
OWNER_BELOW = 50
KNOWN_SETTINGS = {"max_spend_per_search_usd", "dry_run_cap_usd"}
# Front-end options a saved case may send beside the request (never run: a case is always a test run).
FRONT_END = {"company_limit"}

problems = []


def allocate(n, employees, found, known_group):
    """The slot rule, written from the contract and the P18 decision, independent of the saved table and of
    scripts/slots.py."""
    t = p = o = 0
    size_unknown = False

    def owner_slot(free):
        nonlocal o, size_unknown
        if free > 0 and found["owner"] > 0:
            if employees is None:
                if not known_group:     # P18, 20 Oct 2026: last pass, not a known group, marked size unknown
                    o = 1
                    size_unknown = True
            elif employees < OWNER_BELOW:
                o = 1

    if n == 1:
        if found["technical"] > 0:
            t = 1
        elif found["purchasing"] > 0:
            p = 1
        else:
            owner_slot(1)
    else:
        # Pass 1: reserved, one of each where found
        t = min(found["technical"], 1)
        p = min(found["purchasing"], 1)
        free = n - t - p
        # Pass 2: free slots in group order, up to the normal maximums
        add = min(min(found["technical"], MAX["technical"]) - t, free)
        t += add
        free -= add
        add = min(min(found["purchasing"], MAX["purchasing"]) - p, free)
        p += add
        free -= add
        # Pass 3: owner only if a slot is still free
        owner_slot(free)

    return {"technical": t, "purchasing": p, "owner": o,
            "empty": n - t - p - o, "owner_size_unknown": size_unknown}


def check_slots():
    data = json.loads(SLOTS.read_text(encoding="utf-8"))
    for case in data["cases"]:
        name = case["name"]
        for n in range(1, 6):
            saved = case["expected"].get(str(n))
            if saved is None:
                problems.append(f"slots.json: '{name}' has no row for n = {n}")
                continue
            worked = allocate(n, case["employees"], case["found"], case.get("known_group"))
            if saved != worked:
                diff = ", ".join(f"{k} saved {saved.get(k)} vs rule {worked[k]}"
                                 for k in worked if saved.get(k) != worked[k])
                problems.append(f"slots.json: '{name}' n = {n}: {diff}")

    groups = {g["id"]: g for g in json.loads(SAMPLE.read_text(encoding="utf-8"))["contact_groups"]}
    for gid, expected_max in MAX.items():
        if gid not in groups or groups[gid]["max"] != expected_max:
            problems.append(f"slots.json: sample.json group '{gid}' max no longer matches the slot cases")
    if groups.get("owner", {}).get("only_below_employees") != OWNER_BELOW:
        problems.append("slots.json: sample.json owner size limit no longer matches the slot cases")
    if groups.get("owner", {}).get("when_headcount_unknown") != "last_pass_unless_known_group":
        problems.append("slots.json: sample.json owner rule for unknown headcount no longer matches the slot cases")
    for case in data["cases"]:
        if not isinstance(case.get("known_group"), bool):
            problems.append(f"slots.json: '{case['name']}' needs known_group true or false")


def walk(value, path):
    if isinstance(value, dict):
        if "from_setting" in value:
            yield path, value
        for k, v in value.items():
            yield from walk(v, f"{path}.{k}")
    elif isinstance(value, list):
        for i, v in enumerate(value):
            yield from walk(v, f"{path}[{i}]")


def check_cases():
    data = json.loads(CASES.read_text(encoding="utf-8"))
    names = [c.get("name") for c in data["cases"]]
    for dup in sorted({n for n in names if names.count(n) > 1}):
        problems.append(f"input_check_cases.json: duplicate case name '{dup}'")

    for case in data["cases"]:
        name = case.get("name", "?")
        if "request" not in case or "expect" not in case:
            problems.append(f"input_check_cases.json: '{name}' needs request and expect")
            continue
        expect = case["expect"]
        if set(case.get("front_end") or {}) - FRONT_END:
            problems.append(f"input_check_cases.json: '{name}' front_end may only hold {sorted(FRONT_END)}")
        if expect.get("ok") is False:
            if expect.get("status") != "rejected" or not expect.get("errors"):
                problems.append(f"input_check_cases.json: '{name}' is a bad case without status rejected and errors")
            for err in expect.get("errors", []):
                text = err.get("message_contains", "")
                if not text:
                    problems.append(f"input_check_cases.json: '{name}' has an error without message_contains")
                if re.search(r"from 0 to \d", text):
                    problems.append(f"input_check_cases.json: '{name}' hard-codes the spend limit in a message")
        elif expect.get("ok") is True:
            if expect.get("status") != "completed":
                problems.append(f"input_check_cases.json: '{name}' is a good case without status completed")
        else:
            problems.append(f"input_check_cases.json: '{name}' expect.ok must be true or false")

        for path, placeholder in walk(case, name):
            if placeholder.get("from_setting") not in KNOWN_SETTINGS:
                problems.append(f"input_check_cases.json: {path} names an unknown setting")
            if not isinstance(placeholder.get("plus"), (int, float)) or isinstance(placeholder.get("plus"), bool):
                problems.append(f"input_check_cases.json: {path} needs a number in plus")


def main():
    global SLOTS, CASES, SAMPLE
    parser = argparse.ArgumentParser(description="Check the saved test files.")
    parser.add_argument("--slots", type=Path, default=SLOTS)
    parser.add_argument("--cases", type=Path, default=CASES)
    parser.add_argument("--sample", type=Path, default=SAMPLE)
    args = parser.parse_args()
    SLOTS, CASES, SAMPLE = args.slots, args.cases, args.sample

    for label, check in (("slot cases", check_slots), ("input check cases", check_cases)):
        before = len(problems)
        try:
            check()
        except (OSError, ValueError, KeyError, TypeError) as err:
            problems.append(f"{label}: couldn't be read ({type(err).__name__})")
        print(f"{'ok  ' if len(problems) == before else 'FAIL'} {label}")
    for p in problems:
        print(f"  - {p}")
    if problems:
        print(f"Fixture check failed: {len(problems)} problem(s).")
        return 1
    print("Fixture check passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
