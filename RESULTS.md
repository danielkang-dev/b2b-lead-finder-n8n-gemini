# v1: measured results

These are measured figures and counts only, each with its date. No company or contact names appear here, and the per-company rows behind the figures stay private. Money is in US dollars at list prices.

## Classifier accuracy (9 November 2026)

The same 40 saved test-set pages were run through the n8n classifier (`gemini-3.8-flash`), with no tuning after the first test. The bar was at least 12 of 15 held-back companies right, counted both ways.

| Measure | Result |
|---|---|
| Held-back companies right (formulator or not) | **15 of 15** |
| All 40 labelled companies right | 40 of 40 |
| Of those it called formulators, how many are (held back) | 8 of 8 |
| Of the real formulators, how many it found (held back) | 8 of 8 |
| The same two, with the hard rows set aside | 5 of 5 and 5 of 5 |
| Verdicts whose quote was found on the page they cite | 40 of 40 |
| Bad AI replies | 0 |
| Cost | US$0.146 for 40 companies (US$0.0037 a company) |

## Agreement with my own hand screen (11 November 2026)

The tool's verdicts were compared with 52 companies I had screened by hand on my call list.

| Measure | Result |
|---|---|
| Where both judged the company, they agree | **20 of 26 (77%)**, after that day's fixes |
| The same, earlier that day | 22 of 26 (85%). Two companies whose evidence page was on another website moved to "Needs review" under a stricter evidence rule |
| Both say target | 20 |
| The tool says not a target | 6 (2 of them "Needs review") |
| I said not a target | 0 |
| No verdict from the tool (no website found, or the site wasn't readable) | 26 |
| Targets the tool found that weren't on my list | 1 |

## One real search: Toronto, 100 km (11 November 2026, a dry run)

Three segments, with a US$1 cap. It completed in **15 min 41 s**. "Dry run" is the tool's preview mode: real, paid website searches and AI checks, capped at US$1.

| Stage | Count | Share of the stage before |
|---|---|---|
| Source rows read (public lists and the call list) | 155 | |
| In the search area | 142 | 92% |
| Companies (rows grouped) | 139 | 98% |
| With a website | 57 | 41% |
| Site readable | 36 | 63% |
| Classified in this run | 35 | 97% (1 more was judged in an earlier search) |
| Formulators | 26 | 74% |
| Leads, as exported | 21 | 81% |
| Leads with a contact listed | 9 | 43% |
| Contacts listed | 21 | |

- Verdicts: 26 formulators, 7 other, 2 applicators. 0 bad AI replies.
- Brave's find rate, over this search and an earlier one: websites found for **31 of 67** companies looked for (46%).

## Contacts (13 and 14 November 2026)

Contacts came from Clay and Apollo exports (free plans) and were imported by `scripts/import_contacts.py`.

| Measure | Result |
|---|---|
| Contacts saved | 27 (technical 20, purchasing 2, owner 5) |
| Listed in the sheet, by the slot rule | **21 at 9 of the 21 leads** (technical 17, purchasing 2, owner 2) |
| Email status of the 21 listed | verified 1, unverified 15, none 5 (Clay's export has no status for each row) |
| Re-run failure test on the real files (each imported twice) | every second run added **0** |
| Hand check of 10 listed contacts (title, email domain, person at the company) | **10 of 10** pass |
| Paid contact lookups inside the tool | none (by design in v1) |

## Cost

That search used 33 websites that Brave had found in an earlier search, so its own figures leave out the earlier search's Brave spend. Both ways of counting are shown.

| Basis | Total | A company classified (35) | A lead (21) | A contact listed (21) |
|---|---|---|---|---|
| The search alone: Brave US$0.050, Gemini US$0.127 | **US$0.177** | US$0.0051 | US$0.0084 | US$0.0084 |
| Plus the earlier search's Brave spend (US$0.285) | **US$0.462** | US$0.0132 | US$0.022 | US$0.022 |

**The whole build, from the first source tests to v1:** US$0.872 (Gemini US$0.5219, Brave US$0.350). It was paid from Gemini's prepaid credit and Brave's monthly credit, and Clay and Apollo were free.

## Checks

`scripts/check.sh` passed 29 of 29 in the build at v1 (16 November 2026). The three failure tests kept from the plan all pass:
- the spend cap reached (a no-spend pre-flight);
- a bad AI reply is never saved as a verdict;
- a re-run adds nothing new (on made-up files, and on the real files above).

A forced failure writes its `error_log` rows on every run.
