#!/bin/sh
set -eu
cd "$(dirname "$0")"
test "$#" -eq 1 || { echo "Usage: $0 /secure/path/backup.rdb" >&2; exit 2; }
test ! -e "$1" || { echo "Refusing overwrite" >&2; exit 1; }
umask 077
id=$(docker compose ps -q redis)
test -n "$id"
docker compose exec -T redis redis-cli --rdb /tmp/biaojie-backup.rdb
docker cp "$id:/tmp/biaojie-backup.rdb" "$1"
docker compose exec -T redis rm /tmp/biaojie-backup.rdb
