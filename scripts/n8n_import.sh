#!/usr/bin/env bash
# Loads the workflows in workflows/ into the local n8n, publishes the ones that
# start runs, and restarts n8n so it picks them up (Gate S step 8).
#
#   scripts/n8n_import.sh
#
# Safe to run again: every workflow has a fixed id, so a second import updates
# it instead of adding a copy (checked in step 9). The files go into the
# container through a temp folder that is removed afterwards. Workflow files
# hold no secrets: credentials are referenced by id and name only.
#
# Exit 0 = imported, published, and n8n answering again.

set -euo pipefail

repo_root="$(cd "$(dirname "$0")/.." && pwd)"
cd "$repo_root"

# Every workflow in workflows/index.txt is published, so its trigger runs
# outside the editor. The error workflow too: on n8n 2.35.4 an unpublished error
# workflow is never started (step 9, 14 Oct 2026: two failed runs, no
# error-mode run at all). Sub-workflows too, so callers run the version in git.
publish_ids=()
while read -r id _; do publish_ids+=("$id"); done < <(grep -v -E '^[[:space:]]*(#|$)' workflows/index.txt)
[ "${#publish_ids[@]}" -gt 0 ] || { echo "n8n_import: no workflows listed in workflows/index.txt" >&2; exit 1; }
tmp_in_container=/tmp/lead-gen-workflows

if ! docker compose ps --status running --services 2>/dev/null | grep -qx n8n; then
  echo "n8n_import: the n8n container isn't running (docker compose up -d)" >&2
  exit 1
fi

shopt -s nullglob
files=(workflows/*.json)
[ "${#files[@]}" -gt 0 ] || { echo "n8n_import: no workflow files in workflows/" >&2; exit 1; }

docker compose exec -T n8n sh -c "rm -rf $tmp_in_container && mkdir -p $tmp_in_container"
for f in "${files[@]}"; do
  docker compose cp "$f" "n8n:$tmp_in_container/$(basename "$f")" >/dev/null
done

set +e
docker compose exec -T n8n n8n import:workflow --separate --input="$tmp_in_container" 2>&1 \
  | grep -v -E '^\s*$|deprecat|N8N_|Failed to load Custom API options|Python 3 is missing'
import_code=${PIPESTATUS[0]}
set -e
docker compose exec -T n8n rm -rf "$tmp_in_container"
[ "$import_code" -eq 0 ] || { echo "n8n_import: import failed (see above)" >&2; exit 1; }

for id in "${publish_ids[@]}"; do
  set +e
  docker compose exec -T n8n n8n publish:workflow --id="$id" 2>&1 \
    | grep -v -E '^\s*$|deprecat|N8N_|Failed to load Custom API options|Python 3 is missing'
  publish_code=${PIPESTATUS[0]}
  set -e
  [ "$publish_code" -eq 0 ] || { echo "n8n_import: publishing $id failed (see above)" >&2; exit 1; }
done

# The running n8n reads published workflows and webhooks at start-up.
docker compose restart n8n >/dev/null
for _ in $(seq 1 60); do
  if docker compose exec -T n8n wget -q -O /dev/null http://localhost:5678/healthz 2>/dev/null; then
    echo "n8n_import: ${#files[@]} workflow(s) imported, ${#publish_ids[@]} published, n8n restarted and answering."
    exit 0
  fi
  sleep 2
done
echo "n8n_import: n8n didn't answer within 2 minutes of the restart (docker compose logs n8n)" >&2
exit 1
