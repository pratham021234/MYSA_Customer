#!/bin/sh
set -eu

# Creates the non-owner, non-superuser, NOBYPASSRLS application database role.
# Migrations run as POSTGRES_USER (table owner). The FastAPI application connects
# as MYSA_APP_DB_USER so PostgreSQL Row-Level Security policies are strictly enforced.

APP_USER="${MYSA_APP_DB_USER:-mysa_app}"
APP_PASSWORD="${MYSA_APP_DB_PASSWORD:?MYSA_APP_DB_PASSWORD must be set}"

psql -v ON_ERROR_STOP=1 \
  --username "$POSTGRES_USER" \
  --dbname "$POSTGRES_DB" \
  -v app_user="$APP_USER" \
  -v app_password="$APP_PASSWORD" <<'EOSQL'
SELECT format(
  'CREATE ROLE %I WITH LOGIN PASSWORD %L NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS',
  :'app_user',
  :'app_password'
)
WHERE NOT EXISTS (
  SELECT 1 FROM pg_roles WHERE rolname = :'app_user'
)
\gexec

SELECT format(
  'GRANT CONNECT ON DATABASE %I TO %I',
  current_database(),
  :'app_user'
)
\gexec

SELECT format(
  'GRANT USAGE ON SCHEMA public TO %I',
  :'app_user'
)
\gexec

-- Prevent future accidental grants of table ownership or CREATE to the app role.
SELECT format(
  'REVOKE CREATE ON SCHEMA public FROM %I',
  :'app_user'
)
\gexec
EOSQL
