#!/usr/bin/env python3
"""Aggregate only real successful per-card training and CPU ONNX parity reports."""
import argparse
import hashlib
import json
import pathlib
import re


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--devices", required=True)
    parser.add_argument("--reports", type=pathlib.Path, required=True)
    args = parser.parse_args()
    devices = args.devices.split(",")
    if not devices or len(set(devices)) != len(devices) or any(not re.fullmatch(r"[0-9]+", d) for d in devices):
        parser.error("Expected unique numeric physical IDs")
    evidence = []
    versions = {}
    for device in devices:
        path = args.reports / f"device-{device}.json"
        raw = path.read_bytes()
        report = json.loads(raw)
        if (report.get("verified") is not True or report.get("model") != "yolo26n"
                or device not in report.get("device_ids", [])
                or any(report.get("checks", {}).get(check) is not True for check in ("npu_training", "onnx"))):
            raise ValueError(f"Missing real successful training/ONNX evidence for device {device}")
        evidence.append({"device_id": device, "sha256": hashlib.sha256(raw).hexdigest()})
        versions[device] = report.get("versions", {})
    output = args.reports / "report.json"
    if output.exists():
        raise ValueError("Refusing to replace existing runtime report")
    output.write_text(json.dumps({"verified": True, "model": "yolo26n", "device_ids": devices,
        "checks": {"npu_training": True, "onnx": True}, "versions": versions, "evidence": evidence}, indent=2) + "\n")


if __name__ == "__main__":
    main()
