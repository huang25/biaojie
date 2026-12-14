# Independent Redis 7.2

Copy `.env.example` to `.env`, set a strong password, locked REDIS_IMAGE and
absolute host data directory. Start with `docker compose up -d --wait`.
Redis requires authentication, enables AOF with `appendfsync everysec`,
uses `noeviction`, and exposes only database 0 (`databases 1`).
One second of writes can be lost on an abrupt host failure with this fsync policy.

For the independent app containers to reach Redis through the host, set
REDIS_BIND_IP to a private Docker reachable host address or 0.0.0.0 with firewall
restrictions. Default loopback serves host-local clients only. App REDIS_URL must
include a URL-encoded password and end in `/0`.

Online: export REDIS_IMAGE from `../locks/<architecture>/images.env`, pull it,
then `sh offline-images.sh save /secure/redis-images.tar "$REDIS_IMAGE"`.
Offline: `sh offline-images.sh load /secure/redis-images.tar /secure/redis-images.tar.sha256`.

`sh backup.sh /secure/redis.rdb` obtains a consistent RDB through authenticated
replication while Redis runs. Backups contain queue state and must be protected.
For recovery stop application workers and the destination Redis, export locked
REDIS_IMAGE, then `sh restore.sh /secure/redis.rdb /absolute/new-empty-data-dir`.
The isolated restore container loads RDB and converts it to AOF; no ports are
published. Set REDIS_DATA_DIR to that new directory and start Redis, then app.
Never overwrite an existing directory. Restore rollback can replay queued jobs;
inspect app job states before resuming workers.
