#!/usr/bin/env bash
# One read-only query on the lead-gen database (MVP session 1, 9 Nov 2026):
#
#   scripts/db_read.sh "SELECT search_id, status FROM searches ORDER BY search_id DESC LIMIT 5"
#
# For routine checks, so they need no approval. Three locks, each enough alone:
#   * It runs as leadgen_read (0005_read_only_login.sql), which has SELECT only
#     and starts every session read-only.
#   * The query runs inside BEGIN READ ONLY ... ROLLBACK.
#   * One query a call: a second statement (any ';' except one at the end) and
#     any backslash (psql's own commands, such as \! or \copy) are refused
#     before anything runs. A ';' inside quoted text is refused too: a plain
#     rule that can't be talked around.
# Runs psql inside the Postgres container, over its own socket; no password.

set -euo pipefail

repo_root="$(cd "$(dirname "$0")/.." && pwd)"
cd "$repo_root"

refuse () { echo "db_read: refused: $1" >&2; exit 2; }

[ "$#" -eq 1 ] || refuse 'give the query as one argument, in quotes'
query="$1"
case "$query" in *\\*) refuse 'no backslashes (psql commands such as \! are never run)' ;; esac
# Drop one ';' at the end (and the spaces around it), then refuse any other.
query="$(printf '%s' "$query" | perl -0777 -pe 's/\s*;\s*\z//; s/\A\s+//; s/\s+\z//')"
[ -n "$query" ] || refuse 'the query is empty'
case "$query" in *\;*) refuse 'one statement a call (no ";" except one at the end)' ;; esac

if ! docker compose ps --status running --services 2>/dev/null | grep -qx postgres; then
  echo "db_read: the postgres container isn't running (docker compose up -d)" >&2
  exit 1
fi

docker compose exec -T postgres psql -X -q -v ON_ERROR_STOP=1 -P footer=off -U leadgen_read -d leadgen \
  -c 'BEGIN READ ONLY' -c "$query" -c 'ROLLBACK'
