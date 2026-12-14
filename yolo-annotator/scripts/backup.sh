#!/usr/bin/env bash
set -euo pipefail
project_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
: "${PGHOST:?Set PGHOST for the existing PostgreSQL server}"
: "${PGUSER:?Set PGUSER}"
: "${PGDATABASE:?Set PGDATABASE}"
schema="${PGSCHEMA:-public}"
command -v pg_dump >/dev/null 2>&1 || { printf 'Install the PostgreSQL client (pg_dump).\n' >&2; exit 1; }
umask 077
backup_dir="${1:-$project_dir/backups}"
mkdir -p "$backup_dir"
archive="$backup_dir/database-$(date +%Y%m%d-%H%M%S).dump"
trap 'rm -f "$archive.partial"' EXIT
pg_dump -Fc --no-owner --schema="$schema" --file="$archive.partial"
mv "$archive.partial" "$archive"
printf 'Schema %s backup: %s\nAlso back up .env and TLS certificates securely; originals stay in the object store.\n' "$schema" "$archive"
