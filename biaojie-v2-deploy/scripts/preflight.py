#!/usr/bin/env python3
"""Read-only host report. Never installs packages, writes devices or changes services."""
import argparse
import json
import os
import pathlib
import platform
import shutil
import subprocess


def command(args):
    try:
        result = subprocess.run(args, capture_output=True, text=True, timeout=15)
        return {"ok": result.returncode == 0, "stdout": result.stdout.strip(), "stderr": result.stderr.strip()}
    except (OSError, subprocess.TimeoutExpired) as error:
        return {"ok": False, "error": str(error)}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--source-postgres", action="store_true",
                        help="Use existing PG* environment for read-only SELECT version(); no DSN printed")
    args = parser.parse_args()
    report = {
        "host": {"system": platform.system(), "machine": platform.machine(), "kernel": platform.release(),
                 "cpu_count": os.cpu_count(), "cpu_model": platform.processor()},
        "lscpu": command(["lscpu"]),
        "docker": command(["docker", "version", "--format", "{{json .Server}}"]),
        "compose": command(["docker", "compose", "version", "--short"]),
        "npu_smi": command(["npu-smi", "info"]),
        "npu_devices": sorted(str(p) for p in pathlib.Path("/dev").glob("davinci*")),
        "driver_version": command(["sh", "-c", "test ! -f /usr/local/Ascend/driver/version.info || cat /usr/local/Ascend/driver/version.info"]),
        "disk_free_bytes": shutil.disk_usage(".").free,
    }
    if platform.system() == "Darwin":
        report["cpu_brand"] = command(["sysctl", "-n", "machdep.cpu.brand_string"])
    cann_paths = [
        "/usr/local/Ascend/ascend-toolkit/latest/version.cfg",
        "/usr/local/Ascend/ascend-toolkit/latest/version.info",
        "/usr/local/Ascend/ascend-toolkit/latest/aarch64-linux/ascend_toolkit_install.info",
        "/usr/local/Ascend/ascend-toolkit/latest/x86_64-linux/ascend_toolkit_install.info",
        "/etc/Ascend/ascend_cann_install.info",
    ]
    report["cann_metadata"] = {}
    for filename in dict.fromkeys(cann_paths):
        path = pathlib.Path(filename)
        try:
            report["cann_metadata"][filename] = {"present": path.is_file(), "content": path.read_text() if path.is_file() else ""}
        except (OSError, UnicodeError) as error:
            report["cann_metadata"][filename] = {"present": path.exists(), "error": str(error)}
    if args.source_postgres:
        # Password is inherited via libpq environment, never included in argv/output.
        report["source_postgres"] = command(["psql", "-XAt", "-c", "SELECT version(), current_database(), current_user"])
        version = command(["psql", "-XAt", "-c", "SELECT current_setting('server_version_num')"])
        report["source_postgres_version_number"] = version
        report["pg17_dump_client_compatible"] = bool(
            version["ok"] and version["stdout"].isdigit() and int(version["stdout"]) < 180000)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
