#!/usr/bin/env python3
"""Turns n8n workflow exports into the files kept in workflows/ (Gate S step 8).

    python3 scripts/clean_export.py <export folder> <workflows folder>

Keeps only what a re-import needs: id, name, nodes, connections, settings.
Drops what changes on every save (dates, version ids, sharing) and always
writes pinData as empty, so test data never reaches git (review M4). Each
export is written to its fixed file name; an unknown workflow id fails.
Credentials stay as n8n exports them: id and name only, never values.

Exit 0 = every export cleaned and written.
"""

import json
import sys
from pathlib import Path

INDEX = Path(__file__).resolve().parent.parent / "workflows" / "index.txt"
# id -> file name, from workflows/index.txt (the one list of workflows).
FILE_FOR_ID = dict(line.split()[:2] for line in INDEX.read_text(encoding="utf-8").splitlines()
                   if line.strip() and not line.lstrip().startswith("#"))
KEPT = ("id", "name", "nodes", "connections", "settings")


def main() -> int:
    if len(sys.argv) != 3:
        print(__doc__.strip().splitlines()[2].strip(), file=sys.stderr)
        return 1
    source, target = Path(sys.argv[1]), Path(sys.argv[2])
    exports = sorted(source.glob("*.json"))
    if not exports:
        print(f"clean_export: no exports in {source}", file=sys.stderr)
        return 1

    for path in exports:
        data = json.loads(path.read_text(encoding="utf-8"))
        workflows = data if isinstance(data, list) else [data]
        for wf in workflows:
            wf_id = wf.get("id")
            if wf_id not in FILE_FOR_ID:
                print(f"clean_export: unknown workflow id {wf_id!r} in {path.name}", file=sys.stderr)
                return 1
            missing = [k for k in KEPT if k not in wf]
            if missing:
                print(f"clean_export: {wf_id} export has no {', '.join(missing)}", file=sys.stderr)
                return 1
            pinned = wf.get("pinData") or {}
            if pinned:
                print(f"clean_export: {wf_id}: pinned data on {len(pinned)} node(s) stripped")
            for node in wf["nodes"]:
                for cred in (node.get("credentials") or {}).values():
                    if set(cred) - {"id", "name"}:
                        print(f"clean_export: {wf_id}: node {node.get('name')!r} has credential "
                              f"fields beyond id and name; not written", file=sys.stderr)
                        return 1
            clean = {k: wf[k] for k in KEPT}
            clean["active"] = False  # n8n_import.sh publishes; a file never switches anything on
            clean["pinData"] = {}
            clean["tags"] = [{"name": t["name"]} for t in wf.get("tags") or [] if "name" in t]
            out = target / FILE_FOR_ID[wf_id]
            out.write_text(json.dumps(clean, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            print(f"clean_export: {wf_id} -> {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
