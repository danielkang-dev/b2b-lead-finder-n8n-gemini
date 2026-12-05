"""Phase 0 step 7: candidate quotes for drafting test-set labels. For each saved site, prints the sentences
that say what the company does (makes, formulates, distributes, applies), with the page each came from.
Reads only the saved page text in data/phase0/pages/ (no fetching). Prints at most a few short sentences
per site, so the labels can quote the page exactly.

Usage:  .venv/bin/python scripts/phase0/quote_finder.py [folder name ...] [--max N] [--grep PATTERN]
  With no folder names, every saved site. --max: sentences per site (default 4).
  --grep: a regular expression (case-insensitive) used instead of the built-in cues.
"""

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PAGES = ROOT / "data" / "phase0" / "pages"
CUES = re.compile(
    r"\b(manufactur\w*|formulat\w*|we make|we produce|producer|maker of|distribut\w*|supplier of|resell\w*|"
    r"apply|applied|applicator|application services|coating services|job shop|custom coating|powder coat\w*|"
    r"finishing services|plants?\b|production)\b", re.I)


def sentences(text, cues=CUES):
    for s in re.split(r"(?<=[.!?])\s+", text):
        s = s.strip()
        if 40 <= len(s) <= 260 and cues.search(s):
            yield s


def main(names, per_site, cues=CUES):
    folders = [PAGES / n for n in names] if names else sorted(p for p in PAGES.iterdir() if p.is_dir())
    for folder in folders:
        meta = json.loads((folder / "meta.json").read_text())
        print(f"\n== {folder.name} | {meta['company']} | readable: {meta['readable']}")
        shown = 0
        for page in meta["pages"]:
            if not page.get("text_file") or shown >= per_site:
                continue
            text = (folder / page["text_file"]).read_text(encoding="utf-8")
            for s in sentences(text, cues):
                print(f"  [{page['kind']}] {page['final_url'] or page['url']}\n      {s}")
                shown += 1
                if shown >= per_site:
                    break
    return 0


if __name__ == "__main__":
    args = sys.argv[1:]
    per, cues = 4, CUES
    if "--max" in args:
        i = args.index("--max")
        per = int(args[i + 1])
        args = args[:i] + args[i + 2:]
    if "--grep" in args:
        i = args.index("--grep")
        cues = re.compile(args[i + 1], re.I)
        args = args[:i] + args[i + 2:]
    sys.exit(main(args, per, cues))
