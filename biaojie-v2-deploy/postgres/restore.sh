#!/bin/sh
set -eu
cd "$(dirname "$0")"
test "$#" -eq 1 || { echo "Usage: $0 /secure/path/backup.dump (empty application schema only)" >&2; exit 2; }
# No --clean: restoring over existing objects fails instead of deleting live data.
docker compose exec -T postgres sh -ec '
umask 077
tmp=$(mktemp -d)
trap '"'"'rm -rf "$tmp"'"'"' EXIT
cat > "$tmp/archive"
pg_restore --list "$tmp/archive" | awk '"'"'$4 != "SCHEMA"'"'"' > "$tmp/list"
PGPASSWORD="$PG_APP_PASSWORD" pg_restore --exit-on-error --single-transaction --no-owner --no-acl --use-list="$tmp/list" -h 127.0.0.1 -U "$PG_APP_USER" -d "$POSTGRES_DB" "$tmp/archive"
' < "$1"
