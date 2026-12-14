#!/bin/sh
set -eu
exec /usr/local/bin/docker-entrypoint.sh redis-server --bind 0.0.0.0 --protected-mode yes \
  --requirepass "$REDIS_PASSWORD" --appendonly yes --appendfsync everysec \
  --maxmemory-policy noeviction --databases 1 --dir /data
