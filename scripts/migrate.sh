#!/usr/bin/env bash
# Applies the database migrations in db/migrations, each once, in order.
#
#   scripts/migrate.sh           apply every pending migration
#   scripts/migrate.sh --check   change nothing; fail if a migration is pending,
#                                or an applied one was edited or is missing
#
# How it stays safe (STATUS.md decisions, 13 Oct 2026):
#   * psql runs inside the Postgres container (docker compose exec), over the
#     container's own socket, as postgres. No password is needed, and none is
#     passed on any command line.
#   * The whole run is one psql session holding a lock, so a second run waits
#     for the first to finish, then finds nothing left to apply.
#   * Inside the lock it refuses to apply anything if an applied file is missing
#     or its sha256 has changed, and names the file.
#   * Each pending file runs in its own transaction and stops at the first error
#     (ON_ERROR_STOP). Its row in schema_migrations is written in that same
#     transaction, so a file is either applied and recorded, or neither.
#   * A file may not end its own transaction: BEGIN, COMMIT, ROLLBACK and the
#     like are refused before anything runs (looked for outside comments, quoted
#     text and dollar-quoted function bodies, which use BEGIN and END for their
#     own blocks). A tripwire also stops the run if a file ends its transaction
#     some other way.
#   * A file may not hold psql backslash commands (\connect and the like could
#     get around the one-transaction and database-name guards), looked for the
#     same way (open item 18, 20 Oct 2026).
#   * A pending file numbered below one already applied is refused, so files
#     can't run out of order and a fresh install always matches (open item 18).
#
# For tests only (tests/db_scratch.sh):
#   MIGRATIONS_DIR  folder of migration files (default: db/migrations)
#   LEADGEN_DB      leadgen (default) or leadgen_test. Any other name is refused.
#
# Exit 0 = done (with --check: every migration applied, none edited or missing).

set -euo pipefail

repo_root="$(cd "$(dirname "$0")/.." && pwd)"
cd "$repo_root"

mode=apply
case "${1:-}" in
  "")      ;;
  --check) mode=check ;;
  *)       echo "migrate: unknown option '$1' (use --check, or nothing)" >&2; exit 1 ;;
esac

migrations_dir="${MIGRATIONS_DIR:-db/migrations}"
db="${LEADGEN_DB:-leadgen}"
case "$db" in
  leadgen|leadgen_test) ;;
  *) echo "migrate: database '$db' refused. Only leadgen, or leadgen_test for tests." >&2; exit 1 ;;
esac
[ -d "$migrations_dir" ] || { echo "migrate: folder $migrations_dir not found" >&2; exit 1; }

for tool in docker shasum perl; do
  command -v "$tool" >/dev/null 2>&1 || { echo "migrate: $tool is not installed" >&2; exit 1; }
done

# Transaction-control statements in a file, ignoring comments, quoted text and
# dollar-quoted bodies. Prints one keyword per line; prints nothing when clean.
transaction_statements () {
  perl -0777 -ne '
    s{ --[^\n]* | /\*.*?\*/ | \x27(?:[^\x27]|\x27\x27)*\x27 | (\$(?:[A-Za-z_]\w*)?\$).*?\1 }{ }gsx;
    while (/(?:\A|;)\s*(BEGIN|COMMIT|ROLLBACK|ABORT|END|START\s+TRANSACTION)\b/gi) { print uc($1), "\n"; }
  ' "$1"
}

# psql backslash commands in a file, ignoring comments, quoted text and
# dollar-quoted bodies. Prints one per line; prints nothing when clean.
backslash_commands () {
  perl -0777 -ne '
    s{ --[^\n]* | /\*.*?\*/ | \x27(?:[^\x27]|\x27\x27)*\x27 | (\$(?:[A-Za-z_]\w*)?\$).*?\1 }{ }gsx;
    while (/(\\[A-Za-z!?]\w*)/g) { print $1, "\n"; }
  ' "$1"
}

# Check every file before connecting: name, number, no transaction control.
files=()
numbers=" "
while IFS= read -r path; do
  name="$(basename "$path")"
  if ! printf '%s' "$name" | grep -Eq '^[0-9]{4}_[a-z0-9_]+\.sql$'; then
    echo "migrate: refused: '$name' isn't named NNNN_words.sql (four digits, an underscore, lowercase words)" >&2
    exit 1
  fi
  number="${name%%_*}"
  case "$numbers" in
    *" $number "*) echo "migrate: refused: two files are numbered $number" >&2; exit 1 ;;
  esac
  numbers="$numbers$number "
  found="$(transaction_statements "$path")"
  if [ -n "$found" ]; then
    echo "migrate: refused: $name has its own transaction control ($(printf '%s' "$found" | tr '\n' ' '))." >&2
    echo "migrate: each file already runs in one transaction; take those statements out." >&2
    exit 1
  fi
  found="$(backslash_commands "$path")"
  if [ -n "$found" ]; then
    echo "migrate: refused: $name has psql backslash commands ($(printf '%s' "$found" | tr '\n' ' '))." >&2
    echo "migrate: migrations are plain SQL; take those lines out." >&2
    exit 1
  fi
  files+=("$path")
done < <(find "$migrations_dir" -maxdepth 1 -type f -name '*.sql' | LC_ALL=C sort)
file_count=${#files[@]}
echo "migrate: $file_count file(s) checked: names, numbers, no transaction control, no backslash commands."

if ! docker compose ps --status running --services 2>/dev/null | grep -qx postgres; then
  echo "migrate: the postgres container isn't running. Start the stack first (docker compose up -d)." >&2
  exit 1
fi

# The files as an SQL list of (filename, sha256).
values=""
for path in ${files[@]+"${files[@]}"}; do
  sha="$(shasum -a 256 "$path" | awk '{print $1}')"
  values="$values${values:+, }('$(basename "$path")', '$sha')"
done
if [ -n "$values" ]; then
  file_list="(VALUES $values) AS f(filename, sha256)"
else
  file_list="(SELECT NULL::text, NULL::text WHERE false) AS f(filename, sha256)"
fi

verify_sql="DO \$verify\$
DECLARE
  problems text;
  late     text;
  highest  text;
BEGIN
  SELECT string_agg(m.filename || CASE WHEN f.filename IS NULL
                                       THEN ' (applied, now missing from the folder)'
                                       ELSE ' (edited since it was applied)' END,
                    '; ' ORDER BY m.filename)
    INTO problems
    FROM schema_migrations m
    LEFT JOIN $file_list ON f.filename = m.filename
   WHERE f.filename IS NULL OR f.sha256 <> m.sha256;
  IF problems IS NOT NULL THEN
    RAISE EXCEPTION 'Refused, nothing applied: %', problems;
  END IF;
  SELECT max(m.filename) INTO highest FROM schema_migrations m;
  SELECT string_agg(f.filename, ', ' ORDER BY f.filename)
    INTO late
    FROM $file_list
   WHERE f.filename < highest
     AND NOT EXISTS (SELECT 1 FROM schema_migrations m WHERE m.filename = f.filename);
  IF late IS NOT NULL THEN
    RAISE EXCEPTION 'Refused, nothing applied: % numbered below %, which is already applied, so it would run out of order',
      late, highest;
  END IF;
END
\$verify\$;"

script="$(mktemp "${TMPDIR:-/tmp}/leadgen-migrate.XXXXXX")"
trap 'rm -f "$script"' EXIT

{
  printf '%s\n' '\set ON_ERROR_STOP on' \
                'SET client_min_messages = warning;' \
                'DO $lock$ BEGIN PERFORM pg_advisory_lock(54420, 1); END $lock$;'
  if [ "$mode" = check ]; then
    printf '%s\n' "SELECT to_regclass('public.schema_migrations') IS NOT NULL AS has_record \\gset" \
                  '\if :has_record' \
                  "$verify_sql" \
                  "SELECT 'pending ' || f.filename FROM $file_list
                    WHERE NOT EXISTS (SELECT 1 FROM schema_migrations m WHERE m.filename = f.filename)
                    ORDER BY f.filename;" \
                  '\else' \
                  "SELECT 'pending ' || f.filename FROM $file_list ORDER BY f.filename;" \
                  '\endif'
  else
    printf '%s\n' "CREATE TABLE IF NOT EXISTS schema_migrations (
                     filename   text PRIMARY KEY CHECK (filename ~ '^[0-9]{4}_[a-z0-9_]+\\.sql\$'),
                     sha256     text NOT NULL CHECK (sha256 ~ '^[0-9a-f]{64}\$'),
                     applied_at timestamptz NOT NULL DEFAULT now()
                   );" \
                  'GRANT SELECT ON schema_migrations TO leadgen_app;' \
                  "$verify_sql"
    for path in ${files[@]+"${files[@]}"}; do
      name="$(basename "$path")"
      sha="$(shasum -a 256 "$path" | awk '{print $1}')"
      printf '%s\n' "SELECT NOT EXISTS (SELECT 1 FROM schema_migrations WHERE filename = '$name') AS pending \\gset" \
                    '\if :pending' \
                    "\\echo Applying $name" \
                    'BEGIN;'
      cat "$path"
      printf '\n;\n'
      # Tripwire: SAVEPOINT fails outside a transaction, so if the file ended
      # its own transaction, the run stops here and the record row isn't written.
      printf '%s\n' 'SAVEPOINT tripwire_file_kept_its_transaction;' \
                    "INSERT INTO schema_migrations (filename, sha256) VALUES ('$name', '$sha');" \
                    'COMMIT;' \
                    "\\echo Applied $name" \
                    '\endif'
    done
  fi
} > "$script"

set +e
output="$(docker compose exec -T postgres \
            psql -X -q -t -A -v ON_ERROR_STOP=1 -U postgres -d "$db" < "$script" 2>&1)"
code=$?
set -e

[ -n "$output" ] && printf '%s\n' "$output"

if [ "$mode" = check ]; then
  if [ "$code" -ne 0 ]; then
    echo "migrate --check: FAILED (see above)." >&2
    exit 1
  fi
  if printf '%s\n' "$output" | grep -q '^pending '; then
    echo "migrate --check: migrations are pending (listed above). Run scripts/migrate.sh to apply them." >&2
    exit 1
  fi
  echo "migrate --check: all $file_count migration(s) applied; none edited or missing."
  exit 0
fi

if [ "$code" -ne 0 ]; then
  echo "migrate: STOPPED (see the error above). Files applied before the error stay applied;" >&2
  echo "migrate: the file that failed left nothing behind, unless the error mentions SAVEPOINT:" >&2
  echo "migrate: then that file ended its own transaction and part of it may be applied. Stop and check." >&2
  exit 1
fi
applied="$(printf '%s\n' "$output" | grep -c '^Applied ' || true)"
if [ "$applied" -eq 0 ]; then
  echo "Nothing to apply: all $file_count migration(s) already applied, none edited or missing."
else
  echo "Done: $applied migration(s) applied."
fi
