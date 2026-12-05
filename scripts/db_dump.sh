#!/usr/bin/env bash
# Dumps the leadgen and n8n databases into data/ (git-ignored), one file each,
# named by date and time (Gate S step 10; build standards, section 8).
#
#   scripts/db_dump.sh
#
# pg_dump runs inside the Postgres container as postgres, over its own socket
# (no password). Custom format, so RUNBOOK.md's restore can use pg_restore.
# Each dump is checked by listing its contents back; an unreadable dump, or one
# with no table data, fails and is not kept. The n8n dump holds n8n's saved credentials, encrypted with
# N8N_ENCRYPTION_KEY: it's only usable with that key (Daniel's password manager).
# data/ holds the only copy on this Mac: copy dumps off the Mac for a real backup.
#
# Exit 0 = both dumps written and readable.

set -euo pipefail

repo_root="$(cd "$(dirname "$0")/.." && pwd)"
cd "$repo_root"

if ! docker compose ps --status running --services 2>/dev/null | grep -qx postgres; then
  echo "db_dump: the postgres container isn't running (docker compose up -d)" >&2
  exit 1
fi
git check-ignore -q data/ || { echo "db_dump: data/ isn't git-ignored; refusing to write dumps there" >&2; exit 1; }
mkdir -p data

# Each dump is written to a .partial file and renamed only once it's complete
# and readable, so a failed dump never leaves a file that looks like a backup.
partial=""
trap '[ -n "$partial" ] && rm -f "$partial"' EXIT

stamp="$(date +%Y-%m-%d-%H%M)"
for db in leadgen n8n; do
  out="data/$stamp-$db.dump"
  [ -e "$out" ] && { echo "db_dump: $out already exists; not overwritten" >&2; exit 1; }
  partial="$out.partial"
  docker compose exec -T postgres pg_dump -U postgres -d "$db" --format=custom > "$partial"
  # Readable, and holds real table data (not just the header entries an empty
  # or wrong database would still have).
  tables="$(docker compose exec -T postgres pg_restore --list < "$partial" | grep -c ' TABLE DATA ' || true)"
  if [ "${tables:-0}" -lt 1 ]; then
    echo "db_dump: $db dump can't be read back or holds no table data; nothing kept" >&2
    exit 1
  fi
  mv "$partial" "$out"
  partial=""
  echo "db_dump: $out ($(du -h "$out" | cut -f1), $tables tables with data)"
done
