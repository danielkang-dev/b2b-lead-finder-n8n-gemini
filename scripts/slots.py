"""The contact slot rule (docs/CONTRACT.md section 8; MVP session 3 step 4), read from the profile's contact_groups.

n = max_contacts_per_company.
  n = 1:       the first contact of the first group (in order) that has one; a group that waits for a free
               slot (only_if_slot_free, the owner) only when no other group found anyone, and only if allowed.
  n = 2 or more, three passes:
    1. reserved: one from each group that doesn't wait for a free slot, where found;
    2. free slots to those groups in order, each up to its max;
    3. a group that waits for a free slot gets one only if a slot is still free, and only if allowed.
Allowed: a group with only_below_employees is allowed only under that headcount. When headcount is unknown,
its when_headcount_unknown decides (P18, Daniel, 20 Oct 2026): "last_pass_unless_known_group" allows it unless
the company is on the profile's known_groups list, and the pick is marked "size unknown"; null (no rule yet)
allows nothing and marks the owner rule pending. The code never assumes a size.
Empty slots stay empty: never filled with other titles. Standard library only.
"""

KNOWN_GROUP_RULE = "last_pass_unless_known_group"


def pick(contacts, n, employees, known_group, groups):
    """contacts: dicts with 'title_group', in the order found (best first). groups: the profile's contact_groups.
    Returns {"picked": [contacts in slot order], "empty": slots left empty, "size_unknown": set of group ids
    picked with headcount unknown, "rule_pending": set of group ids left out because no rule exists yet}."""
    if not isinstance(n, int) or n < 1:
        raise ValueError("max_contacts_per_company must be a whole number of 1 or more")
    ordered = sorted(groups, key=lambda g: g["order"])
    found = {g["id"]: [c for c in contacts if c.get("title_group") == g["id"]] for g in ordered}
    taken = {g["id"]: 0 for g in ordered}
    picked, size_unknown, rule_pending = [], set(), set()

    def allowed(g):
        limit = g["only_below_employees"]
        if limit is None:
            return True
        if employees is not None:
            return employees < limit
        if g["when_headcount_unknown"] == KNOWN_GROUP_RULE:
            return not known_group
        rule_pending.add(g["id"])
        return False

    def take(g, how_many):
        got = found[g["id"]][taken[g["id"]]:taken[g["id"]] + how_many]
        if got and g["only_below_employees"] is not None and employees is None:
            size_unknown.add(g["id"])
        taken[g["id"]] += len(got)
        picked.extend(got)
        return len(got)

    reserved = [g for g in ordered if not g["only_if_slot_free"]]
    waiting = [g for g in ordered if g["only_if_slot_free"]]
    if n == 1:
        for g in reserved:
            if found[g["id"]] and allowed(g):
                take(g, 1)
                break
        else:
            for g in waiting:
                if found[g["id"]] and allowed(g):
                    take(g, 1)
                    break
    else:
        free = n
        for g in reserved:                                  # pass 1
            if free and found[g["id"]] and allowed(g):
                free -= take(g, 1)
        for g in reserved:                                  # pass 2
            if free and allowed(g):
                free -= take(g, min(g["max"] - taken[g["id"]], free))
        for g in waiting:                                   # pass 3
            if free and found[g["id"]] and allowed(g):
                free -= take(g, min(g["max"], free))
    return {"picked": picked, "empty": n - len(picked), "size_unknown": size_unknown, "rule_pending": rule_pending}


def in_known_group(own_domains, profile):
    """Whether any of the company's own websites is on the profile's known_groups list."""
    listed = {d for g in profile["known_groups"] for d in g["domains"]}
    return any(d in listed for d in own_domains or [])
