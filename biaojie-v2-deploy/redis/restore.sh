#!/bin/sh
set -eu
cd "$(dirname "$0")"
test "$#" -eq 2 || { echo "Usage: $0 backup.rdb /absolute/EMPTY-new-data-dir" >&2; exit 2; }
test -f "$1"
case "$2" in /*) ;; *) echo "Absolute destination required" >&2; exit 1;; esac
mkdir -p "$2"
test -z "$(ls -A "$2")" || { echo "Destination must be empty" >&2; exit 1; }
test -n "${REDIS_IMAGE:-}" || { echo "Export locked REDIS_IMAGE first" >&2; exit 1; }
cp "$1" "$2/dump.rdb"
# Load the RDB first, then generate a complete AOF before normal AOF startup.
docker run --rm --network none -v "$2:/data" --entrypoint sh "$REDIS_IMAGE" -ec '
chown -R redis:redis /data
/usr/local/bin/docker-entrypoint.sh redis-server --daemonize yes --appendonly no --save "" --dir /data
redis-cli CONFIG SET appendonly yes
while redis-cli INFO persistence | tr -d "\r" | grep -q "aof_rewrite_in_progress:1"; do sleep 1; done
redis-cli INFO persistence | tr -d "\r" | grep -q "aof_last_bgrewrite_status:ok"
redis-cli SHUTDOWN NOSAVE
'
echo "Set REDIS_DATA_DIR=$2 and start the Redis package."
