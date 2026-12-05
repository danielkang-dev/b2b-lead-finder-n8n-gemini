#!/usr/bin/env python3
"""The re-score's request body (MVP session 1, was Phase 2 step 10). No network.

Phase 0's 40 test-set companies, each with the pages saved at Phase 0 step 6,
built exactly as Phase 0's harness built them (scripts/phase0/gemini.py:
business_name and load_pages, each page capped at 1,500 words), so the n8n
classifier sees the same text Phase 0's Gemini runs saw. No labels go in the
body: rescore_score.py reads them from the test set.

  .venv/bin/python scripts/rescore_payload.py      writes data/rescore/<date>-payload.json

data/ is git-ignored (the page text stays on the Mac). The re-score itself is a
direct curl to the test workflow's re-score route with ?run=real (STATUS.md).
"""

import json
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts" / "phase0"))
import gemini as g  # noqa: E402
from test_set import read as read_test_set  # noqa: E402

OUT = ROOT / "data" / "rescore"
PROFILE = "sample"


def main():
    _, rows = read_test_set()
    companies = []
    for row in rows:
        pages = g.load_pages(row)
        companies.append({"ref": row["id"], "name": g.business_name(row),
                          "pages": [{"kind": kind, "url": url, "text": text} for kind, url, text in pages]})
    held_back = sum(1 for row in rows if row["split"] == "held_back")
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / f"{date.today().isoformat()}-payload.json"
    path.write_text(json.dumps({"profile": PROFILE, "companies": companies}, ensure_ascii=False), encoding="utf-8")
    pages = sum(len(c["pages"]) for c in companies)
    print(f"{path.relative_to(ROOT)}: {len(companies)} companies ({held_back} held back), {pages} pages, "
          f"{path.stat().st_size:,} bytes")


if __name__ == "__main__":
    main()
