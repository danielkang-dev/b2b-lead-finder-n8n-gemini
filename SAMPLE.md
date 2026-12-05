# Sample output (made-up data)

Nothing on this page came from a real search. Every company, person, quote, count and dollar figure here is made up, and no AI call or paid call was made for it. Websites and emails use the reserved `.example` ending, so none of them can point to a real business. Phone numbers are in the 555-01xx range kept for fiction.

What is real is the code. These rows were built by v1's own export code (`scripts/export_xlsx.py`, `scripts/slots.py`, `scripts/funnel.py`) from 16 made-up companies and the made-up sample profile (`profiles/sample.json`). The routing, the fit scores, the ranking, the contact picks and the funnel's shares and cost per lead are the code's work.

The real export is one `.xlsx` file with five tabs. This page shows the same rows as tables. A blank cell is a missing value: not found, never estimated. Measured results from the real build are in [RESULTS.md](RESULTS.md).

## Leads: companies

6 leads, ranked by fit score (0 to 100). "Fit score parts" shows how each score adds up.

| Rank | Fit score | Company | Existing account | Ownership | Segment | Fit | Employees | City | Distance (km) | Website | Formulator evidence (quote) | Where found | Fit score parts |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | 100 | Tallmere Coil Coatings Inc. | no | independent | Made-up industrial coatings segment | strong | 85 | Mississauga | 22.0 | tallmere-coatings.example | We formulate and manufacture coil coatings at our Mississauga plant. | NPRI (last report 2024); ODB | segment 50, headcount 20, ownership 15, distance 15 |
| 2 | 100 | Brackwater Marine Paints | no | independent | Made-up industrial coatings segment | strong | 12 | Oakville | 38.0 | brackwater-marine.example | Manufacturer of marine and protective coatings since 1990. | NPRI (last report 2024) | segment 50, headcount 20, ownership 15, distance 15 |
| 3 | 85 | Fernhold Wood Finishes Ltd. | no | ownership unknown | Made-up industrial coatings segment | strong | unknown | Vaughan | 30.0 | fernhold-finishes.example | Every stain and lacquer we sell is formulated in-house. | ODB | segment 50, headcount 10, ownership 10, distance 15 |
| 4 | 76 | Quillbrook Inks Inc. | no | independent | Made-up ink segment | in scope | 20 to 49 (ODB band) | Hamilton | 68.0 | quillbrook-inks.example | We develop and blend water-based flexo inks in our Hamilton lab. | ODB | segment 35, headcount 20, ownership 15, distance 6 |
| 5 | 60 | Elmsgrove Colour Works | no | ownership unknown | not stated | not stated | unknown | Toronto | 12.0 | elmsgrove-colour.example | We manufacture our own colour systems. | Daniel's call list | segment 25, headcount 10, ownership 10, distance 15 |
| 6 | 47 | Corvane Paint Works Ltd. | no | multinational | Made-up decorative paint segment | low priority | 300 | Toronto | 8.0 | corvane-paint.example | Our paints are made in our own Toronto factory. | NPRI (last report 2024) | segment 15, headcount 12, ownership 5, distance 15 |

## Leads: contacts

In the file, a lead has one row per contact, up to 3 a company, picked by a fixed slot rule. A company with no contact keeps one row.

| Rank | Company | Person | Title | Title group | Email | Email status | Direct phone | Contact found in | CASL basis |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | Tallmere Coil Coatings Inc. | Alex Halvorsen | Lab Manager | technical | alex.halvorsen@tallmere-coatings.example | verified | +14165550111 | Apollo | Vendor |
| 1 | Tallmere Coil Coatings Inc. | Jordan Pryce | Purchasing Manager | purchasing | jordan.pryce@tallmere-coatings.example | unverified |  | Clay | Vendor |
| 1 | Tallmere Coil Coatings Inc. | Riley Duquette | R&D Chemist | technical |  | none |  | Clay |  |
| 2 | Brackwater Marine Paints |  |  |  |  |  |  |  |  |
| 3 | Fernhold Wood Finishes Ltd. | Sam Kowalczyk | Owner | owner (size unknown) |  | none |  | Clay |  |
| 4 | Quillbrook Inks Inc. | Morgan Tessaro | Chief Chemist | technical | morgan.tessaro@quillbrook-inks.example | unverified |  | Clay | Vendor |
| 4 | Quillbrook Inks Inc. | Taylor Brekke | President | owner | taylor.brekke@quillbrook-inks.example | unverified |  | Clay | Vendor |
| 5 | Elmsgrove Colour Works |  |  |  |  |  |  |  |  |
| 6 | Corvane Paint Works Ltd. | Casey Lindqvist | Technical Director | technical | casey.lindqvist@corvane-paint.example | unverified |  | Clay | Vendor |

Columns left out of the two tables to fit the page: Likely product fit, Revenue, Province, Country, Main phone, On call tracker, Named contact on tracker, LinkedIn search, Evidence page, Verdict by, Date found, company_id, contact_id.

## Distributors

| Company | City | Website | Evidence (quote) | Where found |
| --- | --- | --- | --- | --- |
| Norbeck Coatings Supply | Mississauga | norbeck-supply.example | Authorized distributor of paints and coatings. | ODB |

## Screened out

Every company that isn't a lead stays on the sheet with its reason.

| Company | Reason | Verdict | City | Website | Where found |
| --- | --- | --- | --- | --- | --- |
| Veltrin Industries | Needs review | unclear | Markham | veltrin.example | ODB |
| Sorrel Point Industrial Coatings | Needs review: evidence on another website (northvale-group.example) | formulator | Toronto | sorrelpoint-coatings.example | ODB |
| Lindcrest Painting Contractors | applicator: Companies that only apply the product | applicator | Toronto | lindcrest-painting.example | ODB |
| Kestwick Powder Coatings | formulator, Made-up segment that is never a customer: not a customer (Sample note) | formulator | Brampton | kestwick-powder.example | NPRI (last report 2024) |
| Ebbridge Finishes Ltd. | no verdict: NPRI only, last report 2009 (before 2015): website not looked for |  | Toronto |  | NPRI (last report 2009) |
| Graylan Inks | no verdict: not classified in this search |  | Scarborough | graylan-inks.example | ODB |
| Wexley Paints | no verdict: not classified in this search |  | Etobicoke |  | ODB |
| Marrowfield Adhesives | other: Makes something else, or outside the trade | other | Burlington | marrowfield-adhesives.example | ODB |

One more company is in none of the tabs: its website is on the do-not-contact list, so the export left it out and counted it in the run log.

## Funnel

| Stage | Count | Share of the stage before | Cost (US$) | Note |
| --- | --- | --- | --- | --- |
| Source rows read | 23 |  | 0.0 | free public lists and the call list: sample-sources.csv |
| In the search area | 19 | 83% |  | 4 outside the area |
| Companies | 16 | 84% |  | rows grouped into companies (one company on several lists counts once) |
| With a website | 14 | 88% | 0.03 | Brave searched 6, found 5 in this run; 1 old NPRI-only facilities not looked for |
| Site readable | 13 | 93% | 0.0 | 1 not readable |
| Classified | 13 | 100% | 0.047 | formulator 9, applicator 1, other 1, unclear 1, distributor 1 |
| Formulators | 9 | 69% |  |  |
| Leads (as exported now) | 6 | 67% |  | formulators in a leads segment, routed as exported now (later merges and the evidence rule included) |
| Leads with a contact listed | 4 | 67% | 0.0 | contacts from Daniel's Clay and Apollo exports (free plans, outside the tool) |
| Contacts listed | 7 |  | 0.0 | technical 4, purchasing 1, owner 2; email verified 1, unverified 4, none 2; picked by the slot rule |

- Spend, actual (US$): 0.077
- Spend, open holds (US$): 0.0
- Cost per classified company (US$): 0.005923
- Cost per lead (US$): 0.012833
- Cost per contact listed (US$): 0.011

## Run log

The fifth tab holds the request as sent, the counts at each stage, the spend by service and the export's own counts (what was left out for do-not-contact included).
