#!/usr/bin/env bash
set -euo pipefail
project_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
archive="${1:?Usage: bash scripts/restore.sh /absolute/path/database.dump}"
[[ -f "$archive" ]] || { printf 'Backup does not exist: %s\n' "$archive"; exit 1; }
archive="$(cd "$(dirname "$archive")" && pwd)/$(basename "$archive")"
: "${PGHOST:?Set PGHOST for the existing PostgreSQL server}"
: "${PGUSER:?Set PGUSER}"
: "${PGDATABASE:?Set PGDATABASE}"
schema="${PGSCHEMA:-public}"
command -v pg_restore >/dev/null 2>&1 || { printf 'Install the PostgreSQL client (pg_restore).\n' >&2; exit 1; }
pg_restore --list "$archive" >/dev/null
cd "$project_dir"
docker compose stop web worker beat api
pg_restore --dbname="$PGDATABASE" --schema="$schema" --clean --if-exists --no-owner --exit-on-error --single-transaction "$archive"
docker compose up -d --no-build api worker beat web
printf 'Database restored. Verify login, image preview and export before reopening the service.\n'
