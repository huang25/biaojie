# Independent PostgreSQL 17

Copy `.env.example` to `.env`; set both distinct strong passwords, the locked
`POSTGRES_IMAGE` from `../locks/<architecture>/images.env`, and absolute host data
directory. Only the administrator bootstrap uses superuser privileges. Application
`appuser` has LOGIN, no superuser/create-role/create-db/replication privileges,
and owns its dedicated `annotate` schema. App uses that schema as search_path.
Initialization runs only on a new empty data directory.

`docker compose config --quiet`, then `docker compose up -d --wait`.
For containers in the independent app package to connect through the host,
set POSTGRES_BIND_IP to the host's Docker reachable private address, or 0.0.0.0
with host firewall restrictions. Default loopback is for host-local access only.
Use that reachable host address in app POSTGRES_HOST (Linux Docker host gateway
is supplied as host.docker.internal). Do not use compose service name `postgres`
across independent compose networks.

Online: export POSTGRES_IMAGE from the architecture lock, `docker pull
"$POSTGRES_IMAGE"`, then `sh offline-images.sh save /secure/pg-images.tar
"$POSTGRES_IMAGE"`. Offline: `sh offline-images.sh load /secure/pg-images.tar
/secure/pg-images.tar.sha256`.

`sh backup.sh /secure/annotator.dump` writes a custom archive as the application
role. `sh restore.sh /secure/annotator.dump` restores as the same non-superuser
into an empty application schema on an initialized new instance. It omits the
archive's CREATE SCHEMA record because bootstrap already created that schema.
Existing objects cause an atomic restore failure; it never cleans live tables.
Keep both backups and original master key backed up separately, with restrictive
permissions. Schema migration is a separate explicit app command.

For an existing source, take a fresh app-role dump with PostgreSQL 17 client and
restore into this new instance. Do not point these scripts at a live source;
do not copy a PostgreSQL data directory across major versions.
# 门户标注项目表

`20261208_portal_annotation.sql` 为门户接入增加项目归属、用户身份、存储配置绑定和试玩密钥关联表，执行前需先准备 Python 标注服务已有的项目、用户、存储和推理表，并将 PostgreSQL `search_path` 设置为标注服务使用的 schema。脚本可重复执行，已有的 Python 项目和对象存储记录会保留。

门户项目仍使用 Python 的 `projects`、`storage_configs` 等业务表。`portal_projects` 关联企业和 Python 项目，普通 Python 历史项目不会自动加入门户。旧版 Java 的 `ais_annotation_project` 表可保留，已创建的门户项目以 Python 的关联记录为准。
