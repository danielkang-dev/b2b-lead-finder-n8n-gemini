"""Title to contact group (MVP session 3 step 4): the approved variants of P18 decision 3
(phase0/2026-10-19-title-variants-draft.md, approved by Daniel at gate 0, 20 Oct 2026), read from the profile.

How a title is compared (the draft's rules, in order):
  1. Evened out: lower case; "&" read as "and"; punctuation and extra spaces removed; the profile's short forms
     read in full, word for word (VP, Sr, R and D, QC and the like).
  2. A whole title on the profile's hand_sorted list (Daniel sorted it by hand) goes to its group, even when it
     holds an excluded phrase ("Technical Director of Canadian Sales", 13 Nov 2026). Whole title only.
  3. Excluded phrases win: a title with any of them is never put in a group.
  4. Then the groups in profile order: a title is in a group when it holds one of the group's title_phrases as
     whole words. A phrase on whole_title_only counts only as the whole title, seniority words aside
     ("Chemist", "Senior Chemist", "Principal Chemist"; "Principal" alone). A not_part_of rule stops a phrase
     counting inside a longer one ("President" inside "Vice President").
  5. No match: no group (the title goes on the unmatched list for Daniel to sort).

Standard library only, so scripts/check_profiles.py can use it too.
"""

import re


def even_out(title, short_forms=()):
    """Lower case, '&' as 'and', anything that isn't a letter or digit a single space, short forms in full."""
    text = re.sub(r"[\W_]+", " ", str(title or "").lower().replace("&", " and ")).strip()
    if not text:
        return ""
    words = text.split()
    forms = sorted(((f["from"].split(), f["to"].split()) for f in short_forms), key=lambda f: -len(f[0]))
    out, i = [], 0
    while i < len(words):
        for src, dst in forms:
            if words[i:i + len(src)] == src:
                out += dst
                i += len(src)
                break
        else:
            out.append(words[i])
            i += 1
    return " ".join(out)


def has_phrase(text, phrase):
    """Whether the evened-out text holds the phrase as whole words."""
    return f" {phrase} " in f" {text} "


def drop_phrase(text, phrase):
    """The text with every whole-word copy of the phrase taken out."""
    padded = f" {text} "
    while f" {phrase} " in padded:
        padded = padded.replace(f" {phrase} ", " ")
    return " ".join(padded.split())


def match(title, profile):
    """(group id or None, why). Why names the phrase that decided it, or why there is no group."""
    tm = profile["title_matching"]
    text = even_out(title, tm["short_forms"])
    if not text:
        return None, "no title"
    for item in tm["hand_sorted"]:
        if text == item["title"]:
            return item["group"], f"{item['group']}: sorted by hand (whole title)"
    for phrase in tm["excluded_phrases"]:
        if has_phrase(text, phrase):
            return None, f"excluded: {phrase}"
    bare = text
    for word in sorted(tm["seniority_words"], key=lambda w: -len(w.split())):
        bare = drop_phrase(bare, word)
    whole = set(tm["whole_title_only"])
    for group in sorted(profile["contact_groups"], key=lambda g: g["order"]):
        for phrase in group["title_phrases"]:
            if phrase in whole:
                if text == phrase or bare == phrase:
                    return group["id"], f"{group['id']}: {phrase} (whole title)"
                continue
            seen = text
            for rule in tm["not_part_of"]:
                if rule["phrase"] == phrase:
                    seen = drop_phrase(seen, rule["part_of"])
            if has_phrase(seen, phrase):
                return group["id"], f"{group['id']}: {phrase}"
    return None, "no phrase matched"
