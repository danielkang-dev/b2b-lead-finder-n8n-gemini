#!/usr/bin/env bash
# Exports this build's workflows from the local n8n into workflows/, cleaned by
# scripts/clean_export.py (pinned data stripped, save dates dropped).
#
#   scripts/n8n_export.sh            write into workflows/
#   scripts/n8n_export.sh <folder>   write into another folder (tests/n8n_reimport.sh)
#
# Run after changing a workflow in the editor, then review the diff and commit.
# Exit 0 = every workflow exported and written.

set -euo pipefail

repo_root="$(cd "$(dirname "$0")/.." && pwd)"
cd "$repo_root"

# Every workflow in workflows/index.txt.
ids=()
while read -r id _; do ids+=("$id"); done < <(grep -v -E '^[[:space:]]*(#|$)' workflows/index.txt)
[ "${#ids[@]}" -gt 0 ] || { echo "n8n_export: no workflows listed in workflows/index.txt" >&2; exit 1; }
tmp_in_container=/tmp/lead-gen-export
out_dir="${1:-workflows}"
[ -d "$out_dir" ] || { echo "n8n_export: folder $out_dir not found" >&2; exit 1; }

if ! docker compose ps --status running --services 2>/dev/null | grep -qx n8n; then
  echo "n8n_export: the n8n container isn't running (docker compose up -d)" >&2
  exit 1
fi

local_tmp="$(mktemp -d "${TMPDIR:-/tmp}/leadgen-export.XXXXXX")"
trap 'rm -rf "$local_tmp"' EXIT

docker compose exec -T n8n sh -c "rm -rf $tmp_in_container && mkdir -p $tmp_in_container"
for id in "${ids[@]}"; do
  set +e
  docker compose exec -T n8n n8n export:workflow --id="$id" --output="$tmp_in_container/$id.json" 2>&1 \
    | grep -v -E '^\s*$|deprecat|N8N_|Failed to load Custom API options|Python 3 is missing|Error tracking'
  export_code=${PIPESTATUS[0]}
  set -e
  [ "$export_code" -eq 0 ] || { echo "n8n_export: exporting $id failed (see above)" >&2; exit 1; }
  docker compose cp "n8n:$tmp_in_container/$id.json" "$local_tmp/$id.json" >/dev/null
done
docker compose exec -T n8n rm -rf "$tmp_in_container"

python3 scripts/clean_export.py "$local_tmp" "$out_dir"
