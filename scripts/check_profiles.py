#!/usr/bin/env python3
"""Check every client profile in profiles/ against the public sample's shape.

Usage:  python3 scripts/check_profiles.py [--profiles-dir PATH]

The allowed shape is learned from profiles/sample.json (the public stand-in):
every profile must have the same keys, and each value must be a type the sample
uses in that place. On top of the shape, it checks the profile's own rules
(ids unique, references point at real ids, no server settings in a profile,
all five verdicts routed, and every segment the classifier's prompt can return
mapped to a fit segment: review P19, 20 Oct 2026; the unknown-headcount rule,
title phrases and known groups: MVP session 3, 11 Nov 2026).

Prints only file names, key paths and ids, never profile values, because
real client profiles are confidential. Standard library only (Python 3.9+).
Exit code 0 = all profiles pass, 1 = at least one problem.
"""

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import slots  # noqa: E402
import titles  # noqa: E402

REFERENCE = "sample.json"
HEADCOUNT_RULES = {None, slots.KNOWN_GROUP_RULE}
DOMAIN = re.compile(r"[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+")

# Server settings (spend caps and the like) live only in the database
# settings table, never in a profile (Daniel, 12 Oct 2026).
FORBIDDEN_KEY = re.compile(r"spend|budget|usd|price|cost|setting|dry_run|(^|_)cap($|_)", re.IGNORECASE)

ALLOWED_ROUTES = {"leads", "screened_out", "distributors"}
# "other" became a fifth verdict at gate 0 (20 Oct 2026).
REQUIRED_VERDICTS = {"formulator", "applicator", "distributor", "other", "unclear"}
ALLOWED_FITS = {"strong", "good", "in_scope", "low_priority", "not_a_customer"}

# The classifier's prompt is the one list of segments it can return; each
# profile maps every one of them (classifier_segments). Read from the prompt's
# SEGMENT section, so the map can't drift from what the classifier answers.
PROMPT = Path(__file__).resolve().parent.parent / "prompts" / "classify-v1.txt"


def classifier_segments(prompt_path):
    """The segment names listed between the prompt's SEGMENT and CONFIDENCE headings."""
    text = prompt_path.read_text(encoding="utf-8")
    section = re.search(r"^SEGMENT\b.*?$(.*?)^CONFIDENCE\b", text, re.MULTILINE | re.DOTALL)
    if not section:
        raise ValueError(f"{prompt_path.name}: no SEGMENT section")
    return re.findall(r"^([a-z_]+(?: [a-z]+)?): ", section.group(1), re.MULTILINE)


def kind_of(value):
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, (int, float)):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    if isinstance(value, dict):
        return "object"
    return type(value).__name__


def infer(value, path, problems):
    """Build a shape from the reference: {kind: sub-shape}."""
    kind = kind_of(value)
    if kind == "object":
        return {"object": {k: infer(v, f"{path}.{k}", problems) for k, v in value.items()}}
    if kind == "array":
        item = None
        for i, element in enumerate(value):
            item = merge(item, infer(element, f"{path}[{i}]", problems), f"{path}[]", problems)
        return {"array": item}
    return {kind: True}


def merge(a, b, path, problems):
    """Union of two shapes. Objects inside one list must share their keys."""
    if a is None:
        return b
    if b is None:
        return a
    out = dict(a)
    for kind, sub in b.items():
        if kind not in out:
            out[kind] = sub
        elif kind == "object":
            if set(out[kind]) != set(sub):
                problems.append(f"{REFERENCE}: items at {path} don't share the same keys")
                continue
            out[kind] = {k: merge(out[kind][k], sub[k], f"{path}.{k}", problems) for k in sub}
        elif kind == "array":
            out[kind] = merge(out[kind], sub, f"{path}[]", problems)
    return out


def check_shape(value, shape, path, problems, name):
    kind = kind_of(value)
    if kind not in shape:
        allowed = " or ".join(sorted(shape))
        problems.append(f"{name}: {path} is {kind}, the sample has {allowed}")
        return
    if kind == "object":
        expected = set(shape["object"])
        actual = set(value)
        for key in sorted(expected - actual):
            problems.append(f"{name}: missing key {path}.{key}")
        for key in sorted(actual - expected):
            problems.append(f"{name}: extra key {path}.{key} (not in the sample)")
        for key in sorted(expected & actual):
            check_shape(value[key], shape["object"][key], f"{path}.{key}", problems, name)
    elif kind == "array":
        item = shape["array"]
        if item is None:
            if value:
                problems.append(f"{name}: {path} has items, but the sample's list is empty, so its shape can't be checked")
            return
        for i, element in enumerate(value):
            check_shape(element, item, f"{path}[{i}]", problems, name)


def walk_keys(value, path=""):
    if isinstance(value, dict):
        for k, v in value.items():
            yield f"{path}.{k}", k
            yield from walk_keys(v, f"{path}.{k}")
    elif isinstance(value, list):
        for i, v in enumerate(value):
            yield from walk_keys(v, f"{path}[{i}]")


def ids(items):
    return [item.get("id") for item in items if isinstance(item, dict)]


def whole(value):
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def check_fit_score(profile, name, problems):
    """The fit score (MVP session 2, 10 Nov 2026): parts add up to 100, no score above its part's points,
    every fit rating a leads segment uses is scored once, and the bands cover every value with no gaps."""
    fs = profile["fit_score"]
    parts = ("segment", "headcount", "ownership", "distance")
    points = [fs[p]["points"] for p in parts]
    if not all(whole(p) for p in points) or sum(points) != 100:
        problems.append(f"{name}: fit_score parts' points must be whole numbers adding up to 100")
        return

    def score_ok(part, score, where):
        if not whole(score) or score > fs[part]["points"]:
            problems.append(f"{name}: fit_score.{part} {where} must be a whole number from 0 to its points")

    used = {f["fit"] for f in profile["fit_segments"] if f["route"] == "leads"}
    scored = [b["fit"] for b in fs["segment"]["by_fit"]]
    if sorted(scored) != sorted(used):
        problems.append(f"{name}: fit_score.segment.by_fit must score each fit rating a leads segment uses, once"
                        f" (missing {sorted(used - set(scored))}, not used {sorted(set(scored) - used)},"
                        f" repeated {sorted({s for s in scored if scored.count(s) > 1})})")
    for b in fs["segment"]["by_fit"]:
        score_ok("segment", b["score"], f"score for '{b['fit']}'")
    score_ok("segment", fs["segment"]["not_stated"], "not_stated")

    bands = fs["headcount"]["bands"]
    expect_from = 0
    for i, b in enumerate(bands):
        last = i == len(bands) - 1
        if b["from"] != expect_from or (b["to"] is None) != last or (b["to"] is not None and
                                                                   (not whole(b["to"]) or b["to"] < b["from"])):
            problems.append(f"{name}: fit_score.headcount.bands must run on from 0 with no gaps or overlaps,"
                            " only the last open-ended (to null)")
            break
        score_ok("headcount", b["score"], f"band {i + 1}")
        expect_from = (b["to"] or 0) + 1
    score_ok("headcount", fs["headcount"]["unknown"], "unknown")

    for key in ("independent", "multinational", "unknown"):
        score_ok("ownership", fs["ownership"][key], key)

    bands = fs["distance"]["bands"]
    tops = [b["up_to_km"] for b in bands]
    if not tops or tops[-1] is not None or any(t is None or not whole(t) for t in tops[:-1]) \
            or tops[:-1] != sorted(set(tops[:-1])):
        problems.append(f"{name}: fit_score.distance.bands must rise in km, only the last open-ended (up_to_km null)")
    for i, b in enumerate(bands):
        score_ok("distance", b["score"], f"band {i + 1}")
    score_ok("distance", fs["distance"]["unknown"], "unknown")


def check_rules(profile, name, stem, problems, segments):
    """Rules beyond shape. Assumes the shape check passed."""
    if profile.get("profile_id") != stem:
        problems.append(f"{name}: profile_id doesn't match the file name")

    for path, key in walk_keys(profile):
        if FORBIDDEN_KEY.search(key):
            problems.append(f"{name}: key {path} looks like a server setting; those live only in the settings table")

    for section in ("request_segments", "fit_segments", "product_families", "contact_groups"):
        seen = ids(profile[section])
        for dup in sorted({i for i in seen if seen.count(i) > 1}):
            problems.append(f"{name}: duplicate id '{dup}' in {section}")

    fit_ids = set(ids(profile["fit_segments"]))
    family_ids = set(ids(profile["product_families"]))

    for seg in profile["request_segments"]:
        for naics in seg["naics"]:
            if not re.fullmatch(r"\d{6}", naics):
                problems.append(f"{name}: request segment '{seg['id']}' has a NAICS code that isn't 6 digits")
        for fit_id in seg["fit_segments"]:
            if fit_id not in fit_ids:
                problems.append(f"{name}: request segment '{seg['id']}' points at unknown fit segment '{fit_id}'")

    for fit in profile["fit_segments"]:
        if fit["fit"] not in ALLOWED_FITS:
            problems.append(f"{name}: fit segment '{fit['id']}' has an unknown fit rating")
        if fit["route"] not in ALLOWED_ROUTES:
            problems.append(f"{name}: fit segment '{fit['id']}' has an unknown route")
        for fam in fit["likely_families"]:
            if fam not in family_ids:
                problems.append(f"{name}: fit segment '{fit['id']}' points at unknown product family '{fam}'")

    mapped = [m["segment"] for m in profile["classifier_segments"]]
    if sorted(mapped) != sorted(segments):
        missing = sorted(set(segments) - set(mapped))
        extra = sorted(set(mapped) - set(segments))
        repeated = sorted({s for s in mapped if mapped.count(s) > 1})
        problems.append(f"{name}: classifier_segments must list each segment the classifier returns exactly once"
                        f" (missing {missing}, not returned by the classifier {extra}, repeated {repeated})")
    for m in profile["classifier_segments"]:
        if m["fit_segment"] is not None and m["fit_segment"] not in fit_ids:
            problems.append(f"{name}: classifier segment '{m['segment']}' points at unknown fit segment '{m['fit_segment']}'")

    verdicts = [v["verdict"] for v in profile["verdict_routing"]]
    if set(verdicts) != REQUIRED_VERDICTS or len(verdicts) != len(REQUIRED_VERDICTS):
        problems.append(f"{name}: verdict_routing must list each of {sorted(REQUIRED_VERDICTS)} exactly once")
    for v in profile["verdict_routing"]:
        if v["route"] not in ALLOWED_ROUTES:
            problems.append(f"{name}: verdict '{v['verdict']}' has an unknown route")

    check_fit_score(profile, name, problems)

    orders = [g["order"] for g in profile["contact_groups"]]
    if len(set(orders)) != len(orders):
        problems.append(f"{name}: contact_groups have duplicate order numbers")
    for group in profile["contact_groups"]:
        if not isinstance(group["max"], int) or group["max"] < 1:
            problems.append(f"{name}: contact group '{group['id']}' max must be a whole number of 1 or more")
        if not group["titles"]:
            problems.append(f"{name}: contact group '{group['id']}' has no titles")
        # P18 (Daniel, 20 Oct 2026): the one rule for unknown headcount; the code never assumes a size.
        if group["when_headcount_unknown"] not in HEADCOUNT_RULES:
            problems.append(f"{name}: contact group '{group['id']}' when_headcount_unknown must be null or "
                            f"'{slots.KNOWN_GROUP_RULE}'")
        elif group["when_headcount_unknown"] is not None and group["only_below_employees"] is None:
            problems.append(f"{name}: contact group '{group['id']}' sets when_headcount_unknown, which applies only "
                            "to a group with only_below_employees")
    check_titles(profile, name, problems)
    check_known_groups(profile, name, stem, problems)

    if stem == "sample":
        if profile["confidential"] is not False:
            problems.append(f"{name}: the public sample must have confidential: false")
        for account in profile["existing_accounts"]:
            for domain in account["domains"]:
                if not domain.endswith(".example"):
                    problems.append(f"{name}: sample account domains must end in .example (made up)")


def check_titles(profile, name, problems):
    """Title matching (approved variants, gate 0; MVP session 3 step 4): every phrase in evened-out form, the
    whole-title and not-part-of phrases belong to a group, and every profile title lands in its own group."""
    tm = profile["title_matching"]

    def evened(phrase, where):
        if not isinstance(phrase, str) or not phrase or titles.even_out(phrase) != phrase:
            problems.append(f"{name}: {where} must be in evened-out form (lower case, single spaces, no punctuation)")

    for i, form in enumerate(tm["short_forms"]):
        evened(form["from"], f"title_matching.short_forms[{i}].from")
        evened(form["to"], f"title_matching.short_forms[{i}].to")
    for key in ("excluded_phrases", "seniority_words", "whole_title_only"):
        for i, phrase in enumerate(tm[key]):
            evened(phrase, f"title_matching.{key}[{i}]")
    all_phrases = set()
    for group in profile["contact_groups"]:
        if not group["title_phrases"]:
            problems.append(f"{name}: contact group '{group['id']}' has no title_phrases")
        for i, phrase in enumerate(group["title_phrases"]):
            evened(phrase, f"contact group '{group['id']}' title_phrases[{i}]")
        all_phrases |= set(group["title_phrases"])
    for i, phrase in enumerate(tm["whole_title_only"]):
        if phrase not in all_phrases:
            problems.append(f"{name}: title_matching.whole_title_only[{i}] isn't any group's title phrase")
    group_ids = {group["id"] for group in profile["contact_groups"]}
    for i, item in enumerate(tm["hand_sorted"]):
        evened(item["title"], f"title_matching.hand_sorted[{i}].title")
        if item["group"] not in group_ids:
            problems.append(f"{name}: title_matching.hand_sorted[{i}].group isn't a contact group")
    for i, rule in enumerate(tm["not_part_of"]):
        if rule["phrase"] not in all_phrases:
            problems.append(f"{name}: title_matching.not_part_of[{i}].phrase isn't any group's title phrase")
        if not titles.has_phrase(rule["part_of"], rule["phrase"]):
            problems.append(f"{name}: title_matching.not_part_of[{i}].part_of doesn't contain its phrase")
    for group in profile["contact_groups"]:
        for i, title in enumerate(group["titles"]):
            got, _ = titles.match(title, profile)
            if got != group["id"]:
                problems.append(f"{name}: contact group '{group['id']}' titles[{i}] doesn't match its own group "
                                f"by the title rules (got {got})")


def check_known_groups(profile, name, stem, problems):
    """The known groups list (P18): each named, with websites in plain form, no website listed twice."""
    seen = []
    for i, group in enumerate(profile["known_groups"]):
        if not isinstance(group["name"], str) or not group["name"].strip():
            problems.append(f"{name}: known_groups[{i}] has no name")
        if not group["domains"]:
            problems.append(f"{name}: known_groups[{i}] has no domains")
        for domain in group["domains"]:
            if not isinstance(domain, str) or not DOMAIN.fullmatch(domain) or domain.startswith("www."):
                problems.append(f"{name}: known_groups[{i}] has a domain that isn't a plain website (lower case, no www.)")
            elif stem == "sample" and not domain.endswith(".example"):
                problems.append(f"{name}: sample known_groups domains must end in .example (made up)")
            seen.append(domain)
    if len(seen) != len(set(seen)):
        problems.append(f"{name}: a known_groups domain is listed twice")


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--profiles-dir", default=str(Path(__file__).resolve().parent.parent / "profiles"))
    args = parser.parse_args()
    folder = Path(args.profiles_dir)

    problems = []
    try:
        segments = classifier_segments(PROMPT)
    except (OSError, ValueError) as err:
        print(f"FAIL: can't read the classifier's segments from the prompt: {err}")
        return 1
    files = sorted(folder.glob("*.json"))
    if not any(f.name == REFERENCE for f in files):
        print(f"FAIL: {REFERENCE} not found in {folder}")
        return 1

    loaded = {}
    for f in files:
        try:
            loaded[f] = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError) as err:
            # Report the position only, never the line's content.
            where = f" (line {err.lineno}, column {err.colno})" if hasattr(err, "lineno") else ""
            problems.append(f"{f.name}: not readable as JSON{where}")

    reference_file = folder / REFERENCE
    if reference_file not in loaded:
        for p in problems:
            print(f"FAIL: {p}")
        return 1
    shape = infer(loaded[reference_file], "", problems)

    for f, profile in loaded.items():
        before = len(problems)
        check_shape(profile, shape, "", problems, f.name)
        if len(problems) == before:
            check_rules(profile, f.name, f.stem, problems, segments)

    for f in files:
        status = "FAIL" if any(p.startswith(f"{f.name}:") for p in problems) else "ok  "
        print(f"{status} {f.name}")
    for p in problems:
        print(f"  - {p}")
    if problems:
        print(f"Profile check failed: {len(problems)} problem(s).")
        return 1
    print(f"Profile check passed: {len(files)} profile(s) match the sample's shape and rules.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
