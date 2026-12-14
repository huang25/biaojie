#!/bin/sh
set -eu
cd "$(dirname "$0")"
test "$#" -eq 1 || { echo "Usage: $0 /secure/path/backup.dump" >&2; exit 2; }
umask 077
test ! -e "$1" || { echo "Refusing overwrite" >&2; exit 1; }
docker compose exec -T postgres sh -ec 'PGPASSWORD="$PG_APP_PASSWORD" exec pg_dump -h 127.0.0.1 -U "$PG_APP_USER" -d "$POSTGRES_DB" -n "$PG_APP_SCHEMA" -Fc --no-owner --no-acl' > "$1"
