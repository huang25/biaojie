# HTTP application and optional Ascend training

Copy `.env.example` to `.env`, configure external PG/Redis and S3 credentials.
Set absolute data/training/runtime directories; create them with ownership 10001
for API/worker/beat/exporter. Generate a cryptographic Fernet master key using
`python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`
in a secure shell and store it in STORAGE_MASTER_KEY_FILE readable by uid 10001,
mode 0400. The file is mounted read-only into backend containers only. Never
regenerate it after stored credentials exist; back it up outside the release.
RUNTIME_REPORT_DIR must exist even with disabled training and can initially be empty.

Set PUBLIC_ORIGIN to the actual `http://host:8080` address. The nginx image serves
HTTP on port 80 and proxies `/api/` to `api:8000`. No TLS certificates required.
PG POSTGRES_SCHEMA must match the separately initialized schema.

Before starting an upgraded database take a backup, then run the explicit migration:
`docker compose run --rm api python -m app.migrate`.
Run `docker compose config --quiet`, then `docker compose up -d --wait`.
Training is disabled by default. Standard api/worker/beat services require no NPU.
Offline images: `sh offline-images.sh save /secure/app.tar biaojie-api:2.0.0
biaojie-web:2.0.0 biaojie-exporter:2.0.0`, then transfer and load with checksum.

## Ascend activation requires actual runtime evidence

1. On the target read `npu-smi info`, driver/firmware versions, and the official
   CANN/PyTorch/torch_npu compatibility matrix. Select a matching official base
   image by digest. No universal base image is claimed compatible with 910B.
2. Collect matching, fully pinned wheels for that base Python/architecture into
   `runtime-wheels/`. Include all backend dependencies, torch, torch_npu,
   ultralytics (YOLO26n support), onnx, onnxruntime, numpy and dependencies.
   Supply a complete `requirements-runtime.lock` with exact versions and pip
   `--hash=sha256:...` entries for every package, plus `SHA256SUMS` for all wheels.
   The trainer build rejects missing hashes and never resolves arbitrary versions.
   Build using `sh ../scripts/build-trainer.sh linux/arm64
   official-base@sha256:digest /absolute/runtime-wheels`. It assembles an explicit
   source allowlist before sending the build context. The build uses `--no-index`.
   Keep exact versions/wheel SHA256 hashes; runtime-wheels is excluded from source
   archives, so deliver it as a separate checksum-protected offline package.
3. Provide local yolo26n.pt, smoke dataset data.yaml/images/labels in an absolute
   smoke directory. Run `sh ../scripts/runtime-smoke.sh <trainer-image>
   0,2 /absolute/smoke /absolute/new-reports /usr/local/Ascend/driver 107,108` with the
   exact physical-card allowlist approved for this deployment. Each invocation
   receives only one explicit `/dev/davinciN` card mapped as logical device 0,
   plus the required shared management devices, without privileged mode.
   Replace 107,108 with actual existing host groups that grant access to these
   devices and driver files. All trainer processes run as uid/gid 10001:10001,
   matching API/exporter data ownership. Prepare report/training directories for
   that uid; supplemental group IDs grant device access without changing device
   permissions or running the trainer as root.
   It runs actual YOLO26n training and CPU ONNX FP32 parity via the runner.
   Incompatible drivers/devices/missing weights fail; CPU training fallback is forbidden.
   For actual queued training set MODEL_DIR to the host directory containing the
   checksum-verified yolo26n.pt and YOLO26_WEIGHTS=/models/yolo26n.pt. Generated
   trainer services mount only that model directory read-only. The app offline
   bundle supplies the public checkpoint and origin/hash metadata in models/.
4. Successful per-card reports are aggregated to report.json. Mount that report
   directory as RUNTIME_REPORT_DIR. Collect image metadata, package versions and
   offline image with `sh ../scripts/collect-runtime.sh <trainer-image> /secure/runtime-bundle`.
   Validate a restore/load on a disconnected staging host before production.
5. Set TRAINING_ENABLED=true and NPU_DEVICE_IDS=0,2 to the same verified allowlist.
   Generate `python3 ../scripts/trainer-override.py --devices 0,2 --device-groups 107,108
   --output trainers.yaml`. Review exact device mounts, then start with
   `docker compose -f compose.yaml -f trainers.yaml --profile training up -d`.
   No trainer services are included before this explicit generation.

The report is operational evidence supplied by the trusted operator, not a signed
hardware attestation. Protect its write access and rerun smoke after runtime changes.
The runtime template, orchestration and card mappings have not been verified on
actual 910B hardware in this delivery.
