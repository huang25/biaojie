"""One persistent worker per allocated card; model code runs in owned child groups."""
import argparse
from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
import uuid

from sqlalchemy import select

from .models import now
from .services import Services
from .training import TrainingDataError, TrainingService, allowed_devices, runtime_status
from .training_models import TrainingDevice, TrainingRun


@contextmanager
def worker_lock(root, role, device_id):
    path = root / "locks" / (f"npu-{device_id}.lock" if role == "trainer" else "exporter.lock")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError("Another worker already owns this allocated device or exporter slot") from None
        yield handle


def terminate_group(child):
    try:
        os.killpg(child.pid, signal.SIGTERM)
        child.wait(timeout=30)
    except subprocess.TimeoutExpired:
        pass
    except ProcessLookupError:
        child.wait()
        return
    # The model may exit before its loader children. Kill surviving members
    # before the supervisor can start another task on this card.
    try:
        os.killpg(child.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    child.wait(timeout=10)


def run_child(command, directory, check, tick=lambda: None, lock_fd=None):
    with (directory / "training.log").open("ab", buffering=0) as log:
        child = subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT,
                                 start_new_session=True, close_fds=True,
                                 pass_fds=(lock_fd,) if lock_fd is not None else ())
        try:
            while child.poll() is None:
                check()
                tick()
                time.sleep(.5)
            check()
            tick()
            if child.returncode:
                raise RuntimeError(f"Model subprocess exited with code {child.returncode}")
        finally:
            terminate_group(child)


class Worker:
    def __init__(self, svc, role, device_id="", shutdown=None, lock_fd=None):
        self.svc, self.role, self.device_id = svc, role, device_id
        self.training = TrainingService(svc)
        self.shutdown = shutdown or threading.Event()
        self.lock_fd = lock_fd

    def recover(self):
        if self.role == "trainer":
            self.training.register_device(self.device_id)
            self.training.recover_device(self.device_id)
        else:
            # The global exporter flock is held, proving no previous exporter
            # supervisor remains in this single-server deployment.
            with self.svc.session() as db:
                for run in db.scalars(select(TrainingRun).where(
                        TrainingRun.status.in_(("exporting", "interrupted")),
                        ~select(TrainingDevice.id).where(TrainingDevice.run_id == TrainingRun.id).exists(),
                        TrainingRun.worker_token.is_not(None))):
                    run.status = "cancelled" if run.cancel_requested else "export_failed"
                    run.error = "CPU 导出 worker 已重启，可单独重试导出"
                    run.worker_token, run.finished_at = None, now()
                db.commit()

    def restore_export_inputs(self, run):
        directory = self.training.run_dir(run.id)
        directory.mkdir(parents=True, exist_ok=True)
        for artifact in run.artifacts:
            if artifact["name"] not in {"best.pt", "validation-sample.jpg", "parameters.json",
                                        "snapshot.json", "class-map.json", "metrics.ndjson", "runtime-versions.json",
                                        "training.log"}:
                continue
            target = directory / artifact["name"]
            if artifact["name"] == "training.log" and target.is_file():
                continue
            def valid(path):
                if not path.is_file() or path.stat().st_size != artifact["size"]:
                    return False
                with path.open("rb") as stream:
                    return hashlib.file_digest(stream, "sha256").hexdigest() == artifact["sha256"]
            if not valid(target):
                temporary = target.with_suffix(target.suffix + ".partial")
                try:
                    self.svc.storage_for(artifact["storage_id"]).download_file(
                        artifact["key"], temporary, artifact["etag"], artifact["version"])
                    if not valid(temporary):
                        raise ValueError("Downloaded artifact failed checksum validation")
                    temporary.replace(target)
                finally:
                    temporary.unlink(missing_ok=True)
        (directory / "parameters.json").write_text(json.dumps(run.params, sort_keys=True))

    def execute(self):
        token = uuid.uuid4().hex
        run = self.training.claim(self.role, self.device_id, token)
        if not run:
            return False
        directory = self.training.run_dir(run.id)
        directory.mkdir(parents=True, exist_ok=True)
        stopped = threading.Event()

        def check():
            if self.shutdown.is_set() or stopped.is_set():
                raise RuntimeError("Worker stopping, task cancelled, or heartbeat lost")

        def pulse():
            while not stopped.is_set():
                try:
                    if not self.training.heartbeat(run.id, token):
                        stopped.set()
                        return
                except Exception:
                    stopped.set()
                    return
                stopped.wait(10)

        heartbeat = threading.Thread(target=pulse, daemon=True)
        heartbeat.start()
        try:
            if self.role == "trainer":
                dataset = self.training.materialize(run.id, check)
                sample = next((dataset / "images" / "val").glob("*.jpg"))
                shutil.copyfile(sample, directory / "validation-sample.jpg")
                if not self.training.set_state(run.id, token, "running"):
                    raise RuntimeError("Execution ownership lost")
                run_child([sys.executable, "-m", "app.training_runner", "train", "--run-dir", str(directory)],
                          directory, check, lambda: self.training.ingest_metrics(run.id, token), self.lock_fd)
                check()
                self.training.publish(run.id, token, [
                    "best.pt", "last.pt", "parameters.json", "snapshot.json", "class-map.json",
                    "validation-sample.jpg", "runtime-versions.json", "effective-parameters.json", "training.log",
                ] + (["metrics.ndjson"] if (directory / "metrics.ndjson").is_file() else []))
                self.training.set_state(run.id, token, "exporting")
            else:
                self.restore_export_inputs(run)
                check()
                run_child([sys.executable, "-m", "app.training_runner", "export", "--run-dir", str(directory)],
                          directory, check, lock_fd=self.lock_fd)
                self.training.publish(run.id, token, ["best.onnx", "onnx-validation.json", "training.log"])
                self.training.set_state(run.id, token, "completed")
        except Exception as exc:
            # Avoid echoing SDK messages, URLs or connection credentials into user-visible errors.
            message = ("训练准备或执行失败" if self.role == "trainer" else "ONNX 转换或成果上传失败")
            if isinstance(exc, TrainingDataError):
                message = str(exc)
            with (directory / "training.log").open("a") as stream:
                stream.write(f"\n{message} ({type(exc).__name__})\n")
            state = ("export_failed" if self.role == "exporter" else
                     "interrupted" if self.shutdown.is_set() else "failed")
            self.training.set_state(run.id, token, state, message + "，请查看日志")
        finally:
            stopped.set()
            heartbeat.join(timeout=12)
        return True


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--role", choices=("trainer", "exporter"), required=True)
    args = parser.parse_args()
    svc = Services(initialize=False)
    device = os.getenv("TRAIN_DEVICE_ID", "")
    training = TrainingService(svc)
    shutdown = threading.Event()
    for signum in (signal.SIGINT, signal.SIGTERM):
        signal.signal(signum, lambda *_: shutdown.set())
    if args.role == "trainer":
        if device not in allowed_devices():
            raise SystemExit("TRAIN_DEVICE_ID is not in the platform NPU allowlist")
        status = runtime_status(svc)
        if not status["enabled"]:
            raise SystemExit(status["reason"])
    try:
        with worker_lock(training.root, args.role, device) as lock:
            worker = Worker(svc, args.role, device, shutdown, lock.fileno())
            worker.recover()
            last_cleanup = 0
            while not shutdown.is_set():
                training.check_heartbeats()
                if not worker.execute():
                    shutdown.wait(2)
                if time.monotonic() - last_cleanup > 3600:
                    training.cleanup()
                    last_cleanup = time.monotonic()
    finally:
        svc.engine.dispose()


if __name__ == "__main__":
    main()
