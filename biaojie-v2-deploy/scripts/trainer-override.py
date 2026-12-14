#!/usr/bin/env python3
"""Produce one service per explicitly allowed physical card; never discover and map all."""
import argparse
import json
import pathlib
import re


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--devices", required=True, help="Explicit comma-separated physical card IDs")
    parser.add_argument("--device-groups", required=True, help="Explicit comma-separated host NPU supplemental group IDs")
    parser.add_argument("--output", required=True, type=pathlib.Path)
    args = parser.parse_args()
    devices = args.devices.split(",")
    if not devices or any(not re.fullmatch(r"[0-9]+", d) for d in devices) or len(set(devices)) != len(devices):
        parser.error("devices must be unique numeric physical card IDs")
    groups = args.device_groups.split(",")
    if not groups or any(not re.fullmatch(r"[0-9]+", g) for g in groups) or len(set(groups)) != len(groups):
        parser.error("device-groups must be unique numeric host group IDs")
    lines = ["services:"]
    for device in devices:
        lines.extend([
            f"  trainer-{device}:",
            '    image: ${TRAINER_IMAGE:?Set a locked verified trainer image}',
            "    restart: unless-stopped",
            "    user: '10001:10001'",
            "    group_add: " + json.dumps(groups),
            "    env_file: .env",
            "    command: [python, -m, app.training_worker, --role, trainer]",
            "    depends_on:",
            "      api:",
            "        condition: service_healthy",
            "    environment:",
            "      APP_ENV: production",
            "      TASK_MODE: celery",
            "      STORAGE_BACKEND: s3",
            "      TRAINING_ENABLED: 'true'",
            "      TRAINING_ROOT: /training",
            "      STORAGE_MASTER_KEY_FILE: /run/secrets/storage-master.key",
            "      TRAINING_RUNTIME_REPORT: /runtime/report.json",
            f"      TRAIN_DEVICE_ID: '{device}'",
            f"      ASCEND_VISIBLE_DEVICES: '{device}'",
            "      ASCEND_RT_VISIBLE_DEVICES: '0'",
            "    extra_hosts: ['host.docker.internal:host-gateway']",
            "    devices:",
            f"      - /dev/davinci{device}:/dev/davinci0",
            "      - /dev/davinci_manager:/dev/davinci_manager",
            "      - /dev/devmm_svm:/dev/devmm_svm",
            "      - /dev/hisi_hdc:/dev/hisi_hdc",
            "    volumes:",
            '      - "${APP_DATA_DIR}:/data"',
            '      - "${TRAINING_DATA_DIR}:/training"',
            '      - "${STORAGE_MASTER_KEY_FILE}:/run/secrets/storage-master.key:ro"',
            '      - "${RUNTIME_REPORT_DIR}:/runtime:ro"',
            '      - "${MODEL_DIR:?Set offline model directory}:/models:ro"',
            '      - "/usr/local/Ascend/driver:/usr/local/Ascend/driver:ro"',
            "    stop_grace_period: 2m",
        ])
    args.output.write_text("\n".join(lines) + "\n")


if __name__ == "__main__":
    main()
