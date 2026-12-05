-- 0005_read_only_login.sql: a read-only login for routine checks (MVP session 1, 9 Nov 2026).
--
-- leadgen_read is what scripts/db_read.sh uses, so a routine look at the data
-- needs no approval and can never change anything:
--   * It can log in but has no password. Postgres accepts it only over the
--     container's own socket (local trust), never over TCP, so it's reachable
--     only from inside the container.
--   * Every session starts read-only (default_transaction_read_only), and it has
--     SELECT only, so even a query that ends its read-only transaction can't write.
--   * SELECT on every table and view, now and in later migrations (default
--     privileges for tables postgres creates).
--
-- Logins belong to the whole server, not one database, so the login is made only
-- if it isn't there yet; the scratch database (tests/db_scratch.sh) runs this file
-- again on the same server. The database rights are granted on whichever database
-- this file runs in.

DO $make_login$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'leadgen_read') THEN
    CREATE ROLE leadgen_read LOGIN
      NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
  END IF;
END
$make_login$;

ALTER ROLE leadgen_read SET default_transaction_read_only = on;
ALTER ROLE leadgen_read SET statement_timeout = '30s';
ALTER ROLE leadgen_read SET lock_timeout = '10s';
ALTER ROLE leadgen_read SET idle_in_transaction_session_timeout = '60s';

DO $connect$
BEGIN
  EXECUTE format('GRANT CONNECT ON DATABASE %I TO leadgen_read', current_database());
END
$connect$;

GRANT USAGE ON SCHEMA public TO leadgen_read;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO leadgen_read;
ALTER DEFAULT PRIVILEGES FOR ROLE postgres IN SCHEMA public GRANT SELECT ON TABLES TO leadgen_read;

-- The functions the read-only queries need (they only read).
GRANT EXECUTE ON FUNCTION surviving_company(bigint), distance_km(numeric, numeric, numeric, numeric),
                          normalise_name(text), spend_limit_usd(bigint), price_usd(text, jsonb, date)
  TO leadgen_read;
