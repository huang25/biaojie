# Biaojie 2.0.0 deployment

Three independent packages: PostgreSQL 17, Redis 7.2, and HTTP application.
No container receives a Docker socket. App compose contains no database services.
Keep this directory beside `yolo-annotator` under `outputs/`.

1. Run `python3 scripts/preflight.py > host-report.json` on the target. This only
   reads host state. Optionally set libpq `PGHOST/PGPORT/PGUSER/PGDATABASE/PGPASSWORD`
   and pass `--source-postgres` for a read-only source version report. Never put
   a password in a command argument. Source PostgreSQL major must be 17 or older
   for this PG17 `pg_dump`; use a matching newer client for newer sources.
2. Select a target architecture. `locks/{arm64,amd64}/images.lock.json` records
   registry verified platform digests and multiarch index digests.
   `python3 scripts/lock-images.py --arch arm64 --output locks/arm64` explicitly
   refreshes the lock. Transfer the selected locked images while online.
   If the Docker daemon cannot reach the registry but the host can, run
   `python3 scripts/pull-locked.py --lock locks/arm64/images.lock.json
   --key PYTHON_IMAGE` (repeat for NODE_IMAGE/NGINX_IMAGE), then build with
   `LOCAL_BASES=true sh scripts/build-app.sh arm64`. This fetches only official
   locked OCI blobs, verifies every SHA256 and loads a deterministic local tag.
3. Configure and start `postgres`, then `redis`, then `app` following their READMEs.
   `.env.example` contains placeholders only. Keep actual `.env`, secrets,
   backups, runtime reports and data outside all release archives.
4. Build app images online with `sh scripts/build-app.sh arm64`, then
   save them with `scripts/offline-images.sh save /secure/app-images.tar
   biaojie-api:2.0.0 biaojie-web:2.0.0 biaojie-exporter:2.0.0`.
   Transfer archive and checksum; load using `... load archive.tar archive.tar.sha256`.
   Keep the archive and its checksum together after transfer.
5. Create a source-only deliverable using `python3 scripts/package.py
   --outputs /absolute/outputs --archive /absolute/biaojie-2.0.0-source.tar.gz`.
   Images are delivered separately. No build requires the target to access PyPI,
   npm, Docker Hub or model download servers after images and weights transfer.
   To save all completed images into three independent deployment directories:
   `python3 scripts/bundle-offline.py --arch arm64 --output /absolute/new-offline-dir`.
   Each includes its own images, image IDs, SHA256 checksums, configuration
   templates and helper scripts. The app bundle includes complete CPU package
   version inventories; no unvalidated trainer image is added.

Training remains disabled until actual Ascend runtime validation. No 910B hardware
claim is made. See `app/README.md`. Separate host reports from runtime success
reports: a host inventory never authorizes training.

Optional validation on a disposable local Docker daemon:
`python3 scripts/test-infra.py`. It generates random temporary credentials and
distinct compose project names and never connects to configured user databases.

Primary reference documents:
- PostgreSQL 17 pg_restore: https://www.postgresql.org/docs/17/app-pgrestore.html
- PostgreSQL Docker init: https://hub.docker.com/_/postgres
- Redis persistence and RDB/AOF restore: https://redis.io/docs/latest/operate/oss_and_stack/management/persistence/
- Compose explicit devices: https://docs.docker.com/reference/compose-file/services/#devices
- Ascend Extension for PyTorch compatibility: https://github.com/Ascend/pytorch

The HTTP templates use non-secure session cookies intentionally for plain HTTP.
Deploy behind a trusted TLS proxy and set secure cookies when HTTPS is available.
