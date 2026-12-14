#!/usr/bin/env python3
import argparse
import fcntl
import json
from pathlib import Path
import subprocess


UPGRADED_API = "biaojie-api:2.1.1-serving"
UPGRADED_WEB = "biaojie-web:2.1.1-serving"
UPGRADED_TRAINER = "platform-inference-worker:2.1.1-910b"
ORIGINAL_TRAINER = "platform-trainer:2.0.1-910b"
ROOT = Path(__file__).resolve().parent
BUSY_CHECK = """
from sqlalchemy import create_engine, text
from app.config import Settings
engine = create_engine(Settings().database_url)
with engine.connect() as connection:
    busy = connection.scalar(text(
        "SELECT EXISTS (SELECT 1 FROM training_runs"
        " WHERE status IN ('queued', 'preparing', 'running', 'export_pending', 'export_queued', 'exporting'))"
        " OR EXISTS (SELECT 1 FROM training_devices WHERE id = '1' AND run_id IS NOT NULL)"
    ))
print("busy" if busy else "idle")
"""


def run(command, *, capture=False, data=None):
    result = subprocess.run(command, input=data, text=True, stderr=subprocess.PIPE,
                            stdout=subprocess.PIPE, check=False)
    if result.returncode:
        # Compose and database output can contain interpolated credentials.
        verb = next((arg for arg in command if arg in ("config", "inspect", "run", "stop", "rm", "up", "exec")),
                    "operation")
        raise ValueError(f"Docker {verb} failed (exit {result.returncode}); inspect locally")
    return result.stdout if capture else None


def config(command):
    return json.loads(run([*command, "config", "--format", "json"], capture=True))


def project_resources(project):
    # Compose may preserve template extensions in the rendered JSON.
    # Their effective settings are checked in the resolved services separately.
    return {key: value for key, value in project.items()
            if key != "services" and not key.startswith("x-")}


def verify_scope(base, overlay):
    images = {"api": UPGRADED_API, "worker": UPGRADED_API, "beat": UPGRADED_API,
              "web": UPGRADED_WEB, "trainer-0": UPGRADED_TRAINER, "exporter": UPGRADED_TRAINER}
    inference = {"inference-gateway", "inference-worker"}
    if set(overlay) != (set(base) - {"trainer-1"}) | inference:
        raise ValueError("Unexpected services or trainer-1 still enabled")
    for name in set(base) - {"trainer-1"}:
        expected = base[name].copy()
        if name in images:
            expected["image"] = images[name]
            if name == "web":
                expected["healthcheck"] = overlay[name].get("healthcheck")
            else:
                ip = base["web"]["ports"][0]["host_ip"]
                expected["environment"] = {**expected["environment"], "NPU_DEVICE_IDS": "0",
                                           "INFERENCE_GATEWAY_ORIGIN": f"http://{ip}:28081"}
        if expected != overlay[name]:
            raise ValueError("Unexpected configuration for service " + name)
    if not all(base[name]["image"] == ORIGINAL_TRAINER for name in ("trainer-0", "trainer-1", "exporter")):
        raise ValueError("Original trainer and exporter must use the verified 910B image")
    for card in (0, 1):
        device = f"/dev/davinci{card}"
        expected = {(node, node, "rwm") for node in (device, "/dev/davinci_manager", "/dev/devmm_svm", "/dev/hisi_hdc")}
        service = base[f"trainer-{card}"]
        mappings = set()
        for mapping in service["devices"]:
            if isinstance(mapping, dict):
                mappings.add((mapping["source"], mapping["target"], mapping.get("permissions", "rwm")))
            else:
                parts = mapping.split(":")
                mappings.add(tuple(parts + ["rwm"] if len(parts) == 2 else parts))
        if (mappings != expected or service.get("privileged")
                or service["user"] != "10001:10001" or service["runtime"] != "runc"
                or service["environment"].get("ASCEND_RT_VISIBLE_DEVICES") != "0"):
            raise ValueError(f"Unexpected baseline devices or runtime for card {card}")
    for name, reference in (("inference-worker", "trainer-1"), ("inference-gateway", "api")):
        service = overlay[name]
        inherited = base[reference]
        if service.get("devices", []) != inherited.get("devices", []):
            raise ValueError("Unexpected devices for " + name)
        if service.get("volumes") != inherited.get("volumes") or service.get("depends_on"):
            raise ValueError("Unexpected dependencies or volumes for " + name)
    gateway, worker = overlay["inference-gateway"], overlay["inference-worker"]
    ports = gateway["ports"]
    if (len(ports) != 1 or ports[0]["host_ip"] != base["web"]["ports"][0]["host_ip"]
            or str(ports[0]["published"]) != "28081" or ports[0]["target"] != 8000 or worker.get("ports")):
        raise ValueError("Unexpected inference port bindings")
    if (gateway["image"] != UPGRADED_API or gateway.get("privileged")
            or worker["image"] != UPGRADED_TRAINER or worker.get("privileged")
            or any(worker.get(key) != base["trainer-1"].get(key) for key in ("user", "group_add", "runtime"))
            or worker["environment"].get("ASCEND_RT_VISIBLE_DEVICES") != "0"):
        raise ValueError("Unexpected inference runtime isolation")


def wait_idle(compose):
    result = run([*compose, "run", "--rm", "--no-deps", "--pull", "never", "-T", "api", "python", "-"],
                 data=BUSY_CHECK, capture=True)
    if result.strip() != "idle":
        raise ValueError("Training/export is not drained or card 1 still has an owner")


def verify_image_imports(worker):
    # Keep the Ascend entrypoint and the groups needed to access its Python environment.
    worker_user = ["--user", worker["user"]]
    for group in worker.get("group_add", []):
        worker_user.extend(["--group-add", str(group)])
    for image, command, imports in (
        (UPGRADED_API, ["--entrypoint", "python", UPGRADED_API],
         "import app.main, app.migrate, app.inference_gateway"),
        (UPGRADED_TRAINER, [*worker_user, UPGRADED_TRAINER, "python"],
         "import app.inference_worker, app.training_runner"),
    ):
        code = "import os\nassert os.geteuid() == 10001, 'Expected runtime UID 10001'\n" + imports
        try:
            # Do not start app lifespans or mount deployment data, secrets or devices.
            run(["docker", "run", "--rm", "--pull=never", "--runtime=runc", "--network=none",
                 *command, "-c", code])
        except ValueError as error:
            raise ValueError(f"Non-root import check failed for {image}: {error}") from None


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["check", "up", "rollback"])
    parser.add_argument("--app", default=Path("/data/biaojie/biaojie-compose"), type=Path)
    parser.add_argument("--maintenance-confirmed", action="store_true")
    args = parser.parse_args()
    if args.action != "check" and not args.maintenance_confirmed:
        parser.error("Block new traffic and drain jobs before using --maintenance-confirmed")
    app = args.app.resolve()
    base = ["docker", "compose", "--project-directory", str(app), "--env-file", str(app / ".env.training"),
            "--profile", "training", "-f", str(app / "compose.training.yaml")]
    overlay = [*base, "-f", str(ROOT / "compose.inference.yaml")]
    with (app / ".inference-deploy.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        old, new = config(base), config(overlay)
        if old["name"] != "biaojie" or new["name"] != old["name"]:
            raise ValueError("Unexpected Compose project, expected biaojie")
        if project_resources(old) != project_resources(new):
            raise ValueError("Unexpected change to Compose network, volume or resource definitions")
        verify_scope(old["services"], new["services"])

        def start(compose, *services):
            run([*compose, "up", "-d", "--no-deps", "--pull", "never", "--wait",
                 "--wait-timeout", "180", *services])

        if args.action == "rollback":
            run([*overlay, "stop", "inference-gateway", "inference-worker"])
            run([*overlay, "rm", "-f", "inference-gateway", "inference-worker"])
            start(base, "api")
            start(base, "worker", "beat", "web", "trainer-0", "trainer-1", "exporter")
            run([*base, "exec", "-T", "web", "nginx", "-s", "reload"])
            print("Original services restored; additive inference tables retained.")
            return

        for image in (UPGRADED_API, UPGRADED_WEB, UPGRADED_TRAINER):
            if run(["docker", "image", "inspect", "--format", "{{.Os}}/{{.Architecture}}", image],
                   capture=True).strip() != "linux/arm64":
                raise ValueError("Expected a local linux/arm64 image: " + image)
        verify_image_imports(new["services"]["inference-worker"])
        wait_idle(base)
        if args.action == "check":
            print("Compose scope, local images, non-root imports and drained training queue verified.")
            return

        run([*overlay, "run", "--rm", "--no-deps", "--pull", "never", "-T", "api",
             "python", "-m", "app.migrate", "--inference-only"])
        wait_idle(base)
        run([*base, "stop", "trainer-1"])
        run([*base, "rm", "-f", "trainer-1"])
        start(overlay, "api")
        start(overlay, "worker", "beat", "web", "trainer-0", "exporter", "inference-worker")
        start(overlay, "inference-gateway")
        print("Upgrade containers started. Verify real card-1 inference before opening traffic.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError) as error:
        raise SystemExit("STOPPED: " + (str(error) if type(error) is ValueError else type(error).__name__))
