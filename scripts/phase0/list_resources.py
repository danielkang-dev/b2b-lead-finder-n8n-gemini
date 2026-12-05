"""Lists the files an open.canada.ca dataset offers (name, format, language, size, address, licence).

Usage:  .venv/bin/python scripts/phase0/list_resources.py <dataset id>
Reads the public catalogue API through the shared fetch rules; prints metadata only.
"""

import json
import sys

import web

API = "https://open.canada.ca/data/api/action/package_show?id="


def main(dataset_id):
    got = web.fetch(API + dataset_id, accept="application/json")
    if not got.ok:
        print(f"Couldn't read the catalogue: {got.error or 'HTTP ' + str(got.status)}")
        return 1
    pkg = json.loads(got.text())["result"]
    print(f"Dataset: {pkg.get('title_translated', {}).get('en') or pkg.get('title')}")
    print(f"Licence: {pkg.get('license_title')} ({pkg.get('license_url', '')})")
    print(f"Modified: {pkg.get('metadata_modified')}")
    for res in pkg.get("resources", []):
        name = res.get("name_translated", {}).get("en") or res.get("name")
        langs = ",".join(res.get("language", []) or [])
        print(f"- {name} | {res.get('format')} | {langs} | {res.get('size') or '?'} bytes\n  {res.get('url')}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
