#!/usr/bin/env bash
# Creates the database logins and the two databases (Gate S step 5).
#
# Runs ONCE: the Postgres image runs the files in /docker-entrypoint-initdb.d only
# when it starts on an empty data volume. It never runs again on an existing
# volume, so a later change to this file does nothing until the volume is rebuilt.
# If the first start fails part-way, the volume has to be removed and the stack
# started again (RUNBOOK.md).
#
# Creates:
#   leadgen_app   the data login the workflows use. Connects to the leadgen
#                 database only. Its table rights come from the migrations,
#                 never from here.
#   n8n           n8n's own login. Owns the n8n database (n8n's workflows, saved
#                 credentials and run history) and can delete there, for the
#                 14-day pruning. Can't connect to leadgen.
#   leadgen, n8n  the two databases, UTF-8 with Postgres's built-in C.UTF-8
#                 locale, so an image update can't change how text sorts.
#
# Reads two passwords from the environment (names here, values in .env):
#   LEADGEN_APP_DB_PASSWORD   the data login
#   N8N_DB_PASSWORD           n8n's own login
# (POSTGRES_PASSWORD, for the postgres superuser, is read by the image itself.)
# Passwords never appear on a command line, in this script's output or in the
# server log: psql reads them with \getenv, and statement logging is off for
# this session, including for a statement that fails.
#
# Needs Postgres 17 or later (built-in locale; \getenv needs psql 15 or later).

set -euo pipefail

for name in LEADGEN_APP_DB_PASSWORD N8N_DB_PASSWORD; do
  value="${!name:-}"
  if [ "${#value}" -lt 16 ]; then
    echo "init: $name is missing or shorter than 16 characters" >&2
    exit 1
  fi
done
unset value

psql -X -v ON_ERROR_STOP=1 --username "${POSTGRES_USER:-postgres}" --dbname postgres <<'SQL'
\set QUIET on
\set ECHO none
\set VERBOSITY terse
SET log_statement = 'none';
SET log_min_error_statement = 'panic';
SET log_min_duration_statement = -1;

\getenv leadgen_app_password LEADGEN_APP_DB_PASSWORD
\getenv n8n_password N8N_DB_PASSWORD
CREATE ROLE leadgen_app LOGIN PASSWORD :'leadgen_app_password'
  NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
CREATE ROLE n8n LOGIN PASSWORD :'n8n_password'
  NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
\unset leadgen_app_password
\unset n8n_password

-- Time limits for the data login, so a stuck step fails loudly instead of
-- holding a lock forever.
ALTER ROLE leadgen_app SET statement_timeout = '30s';
ALTER ROLE leadgen_app SET lock_timeout = '10s';
ALTER ROLE leadgen_app SET idle_in_transaction_session_timeout = '60s';

CREATE DATABASE leadgen
  TEMPLATE template0 ENCODING 'UTF8' LOCALE_PROVIDER builtin BUILTIN_LOCALE 'C.UTF-8';
CREATE DATABASE n8n OWNER n8n
  TEMPLATE template0 ENCODING 'UTF8' LOCALE_PROVIDER builtin BUILTIN_LOCALE 'C.UTF-8';

-- Lockdown, spelled out rather than left to the version's defaults:
-- PUBLIC (every login) can't connect to, or make temporary tables in, any database.
REVOKE ALL ON DATABASE leadgen FROM PUBLIC;
REVOKE ALL ON DATABASE n8n FROM PUBLIC;
REVOKE ALL ON DATABASE postgres FROM PUBLIC;
REVOKE ALL ON DATABASE template1 FROM PUBLIC;
GRANT CONNECT ON DATABASE leadgen TO leadgen_app;
-- n8n owns its database, so it keeps its rights there.

\connect leadgen
REVOKE ALL ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO leadgen_app;

\connect n8n
REVOKE ALL ON SCHEMA public FROM PUBLIC;
SQL

echo "init: created logins leadgen_app and n8n, and databases leadgen and n8n"
