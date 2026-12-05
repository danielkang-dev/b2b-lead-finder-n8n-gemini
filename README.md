# B2B lead finder (n8n + Postgres + Gemini)

A tool that finds B2B prospects in government open data, checks each one's own website with an AI classifier, scores them against a client profile and exports a ranked lead sheet. Every AI verdict carries a quote that is checked on the page it cites. Contacts found in Clay and Apollo are imported, matched to the right company and sorted by job title.

v1's first use was a manufacturer's Ontario prospect list: paint, coatings and ink makers that formulate their own products.

**Status:** v1, 16 November 2026. Built and used on one real search (Toronto, 100 km). It runs on one Mac in Docker, and only when I start it.

This repo is a showcase copy of v1's code, without the commit history. It ships a made-up sample profile (`profiles/sample.json`). The real client profile, every company and contact record, and the build's working notes stay private. n8n credential IDs in the workflow files are placeholders. Code comments sometimes point to those private notes (the request contract, the status file, decisions by date), which aren't part of this copy.

![A sample export: the ranked Leads tab, with made-up companies and contacts](sample-export.svg)

*Selected columns from a sample export. Every company and contact in it is made up. The full sample is in [SAMPLE.md](SAMPLE.md).*

## The problem

A manufacturer that sells to paint, coatings and ink makers needs to know which companies formulate their own products. Public business lists and industry codes don't say. Applicators and distributors sit in the same lists, so someone has to read each company's website before calling. I had been doing that by hand (52 companies on my own call list).

## What it does

```mermaid
flowchart TD
    A[Public data: NPRI and the Open Database of Businesses] --> B[Discover: companies in the search area]
    B --> C[Find website: one Brave search if the lists give none]
    C --> D[Read site: home, about and product pages]
    D --> E[Classify: Gemini verdict, its quote checked on the page]
    E --> F[(Postgres: companies, verdicts, spend, run log)]
    F --> G[Export: ranked .xlsx lead sheet]
    G --> H[Contacts found in Clay and Apollo, outside the tool]
    H --> I[Contact import: matched by company id or website]
    I --> F
    S[Spend cap: a hold before every paid call] -.-> C
    S -.-> E
    X[Any failure] -.-> Y[Error workflow: error_log]
```

## Results

Measured on v1, with figures only. The details are in [RESULTS.md](RESULTS.md).

| Measure | Result |
|---|---|
| Classifier accuracy on held-back companies (formulator or not) | 15 of 15 (the bar was 12) |
| Verdict quotes found on the page they cite | 40 of 40 |
| Agreement with my own hand screen of 52 companies | 20 of 26 judged by both (77%) |
| One real search (Toronto, 100 km): source rows to leads | 155 rows, 139 companies, 35 classified, 21 leads |
| Cost of that search | US$0.177 (US$0.0084 a lead); US$0.462 with an earlier search's Brave spend |
| Whole build, from first test to v1 | US$0.87 in API calls |

How the accuracy test worked: 40 companies, each label confirmed by me against the company's own website. 25 were used to tune the prompt. 15 were held back and never used for tuning, and the split was drawn before any AI call. It's a small test: with 15 held back, one wrong answer moves the score by about 7 points.

## What it doesn't do yet

- One profile and one region so far: Ontario, three industry codes. A US source was cut from v1.
- It can't judge a company with no website it can find or read. It gave no verdict on 26 of the 52 companies I had screened by hand.
- It doesn't find contacts itself. I find them in Clay and Apollo, and the tool imports and matches them.
- Mac only, hand-run, with no alerts. A failure shows in the reply, the run log and `error_log`.
- A sleeping Mac freezes a run, and on waking it can be past its time limits.
- The MCP tool starts test runs only. Real runs through it are a later decision.
- A page's 3 MB limit is checked only after the page has arrived.
- Clay's export has no email status for each row, so its emails stay "unverified".
- Cost per lead depends on what's counted. Both figures are given in RESULTS.md.

## How each stage works

1. **Discover.** A Python helper builds a source file from two public datasets (NPRI and the Open Database of Businesses, three industry codes) and an optional call list. n8n keeps the rows inside the search area and groups them into companies, with the website as the company key.
2. **Find websites.** For a company with no website, one Brave search on its name and city. Directory, social, government, marketplace, association and trade-magazine sites are skipped, and a site only counts when its page names the company.
3. **Read and classify.** The page reader fetches the home, about and product pages, respects robots.txt and waits 2 s between requests to a site. Gemini then judges each company: formulator, applicator, distributor, other or unclear, with its market segment. The verdict's quote must be found on the page it cites, and a bad AI reply is never saved.
4. **Score and export.** A fit score from 0 to 100, set by the profile (segment, headcount, ownership, distance). One `.xlsx` per search with five tabs: Leads, Distributors, Screened out, Funnel and Run log.
5. **Contacts.** Clay and Apollo exports are imported and matched by company id or website domain, never by name alone. Titles are sorted into technical, purchasing and owner groups, and each company's contact slots are filled by a fixed rule. Do-not-contact entries are checked at every save and every export.
6. **MCP tool.** Claude Code can start a test search from a plain request and read any search's status.

## Reliability decisions

- **Spend cap.** Every Brave and Gemini call writes a hold against a hard cap per search (US$10, kept in the database) before it's made. A dry run is capped at US$1.
- **Re-runs add nothing.** Companies, verdicts and contacts have stable ids, and duplicates merge into one record without renumbering. Running an import twice adds nothing the second time (tested on the real files).
- **Evidence for every verdict.** No quote found on the cited page, no verdict. 40 of 40 quotes checked out in the accuracy test.
- **Failures are recorded.** An error workflow writes every failure to `error_log`, every request gets a run-log row with counts and cost, and a 45-minute limit sits on every workflow that starts the pipeline.
- **Local only.** n8n and Postgres listen on 127.0.0.1. Secrets live in n8n's credential store and an `.env` file outside the repo. gitleaks runs before every commit.
- **Privacy (PIPEDA and CASL).** Only business contact details are kept, used solely to reach the person about their job. No mobile or home phones, no free-mail addresses, and people are never scored. Each email records where it came from, which isn't a basis for emailing the person under CASL. This is general information, not legal advice.

## Tests

`scripts/check.sh` runs 28 checks: secrets, profile rules, the database's logins and guards, each n8n sub-workflow on saved inputs, the page reader and website finder against throwaway local sites, the classifier on saved replies (including a bad one), the importer on made-up files, the time limit and the MCP tool. 12 of them run offline and pass in this copy, and a secret scan of its history is clean. The other 15 need the stack running. All of them passed in the build at v1 (16 November 2026), alongside a 29th that checks its private proof folder.

The three failure tests the plan kept all pass: the spend cap reached, a bad AI reply never saved, and a re-run adding nothing.

## My role

I set the requirements and made the decisions: the sources, the classifier's rules and accuracy bar, the spend cap, the privacy rules and what counted as done. Claude Code wrote the workflows and Python under my direction, and I reviewed each session's plan before approving it. I checked and confirmed every label in the 40-company test set, screened my own call list by hand for the agreement check, found the contacts in Clay and Apollo, and checked 10 of them by hand.

## Files

- `workflows/`: the n8n workflows (main pipeline, sub-workflows, the test webhook, the MCP tool, the error workflow)
- `db/migrations/`: the schema, the only source for it
- `scripts/`: migrate, import, export, the source builders, the contact importer, the funnel, the check script, and `phase0/`, the source and accuracy tests
- `tests/`: the saved tests that `scripts/check.sh` runs
- `profiles/sample.json`: the made-up sample profile
- `prompts/classify-v1.txt`: the classifier's prompt, pinned by its hash
- `RESULTS.md`: measured results
- `SAMPLE.md`: sample output from made-up data

## To run it yourself

You need Docker, Python 3.13 and your own Brave Search and Gemini API keys.

1. Copy `.env.example` to `~/.config/lead-gen/.env` and fill in the passwords and the n8n encryption key.
2. Start the stack: `docker compose up -d` (Postgres on `127.0.0.1:5442`, n8n on `http://localhost:5690`).
3. Set up the database and workflows: `scripts/migrate.sh`, then `scripts/n8n_import.sh`.
4. In n8n, create three credentials: the database login, `Gemini (lead gen)` and `Brave Search (lead gen)` (Header Auth). Then pick your own credential in each node that uses one.
5. Python: `python3 -m venv .venv && .venv/bin/pip install -r scripts/requirements.txt`. Fetch the public data with `scripts/phase0/npri_pull.py` and `scripts/phase0/odb_pull.py`, then build the source file with `scripts/sources/build_source_file.py`.
6. A test run checks the request and spends nothing:

       curl -s -X POST http://localhost:5690/webhook/lead-gen-test \
         -H 'Content-Type: application/json' \
         -d '{"profile":"sample","country":"CA","centre":"Toronto, ON","radius_km":100,"segments":["coatings","inks"],"spend_cap_usd":1,"dry_run":true}'

   Adding `?run=real` to the address makes it a real, paid run.
7. Export a search: `.venv/bin/python scripts/export_xlsx.py <search_id>`. Funnel: `scripts/funnel.py <search_id>`.
