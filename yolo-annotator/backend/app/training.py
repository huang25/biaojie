from datetime import timedelta
import hashlib
import json
import math
import os
from pathlib import Path
import random
import shutil

from fastapi import HTTPException
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
import yaml

from .models import Category, DatasetImage, now
from .storage import normalize
from .task_requests import claim_task_request, task_result
from .training_models import TrainingDevice, TrainingMetric, TrainingRun, TrainingSnapshot


ACTIVE = {"preparing", "running", "exporting"}
TERMINAL = {"completed", "failed", "cancelled", "interrupted", "export_failed"}
METRICS = ("train_loss", "val_loss", "precision", "recall", "map50", "map5095")


class TrainingDataError(ValueError):
    """Safe dataset validation message that can be shown to project members."""


def allowed_devices():
    return list(dict.fromkeys(part.strip() for part in os.getenv("NPU_DEVICE_IDS", "").split(",") if part.strip().isdigit()))


def runtime_status(svc):
    TrainingService(svc).check_heartbeats()
    reason = ""
    if not svc.settings.training_enabled:
        reason = "训练未启用，请先完成昇腾环境检测和实机验证"
    elif not allowed_devices():
        reason = "未配置平台允许使用的 NPU 编号"
    else:
        try:
            report = json.loads(Path(os.environ["TRAINING_RUNTIME_REPORT"]).read_text())
            if not (report.get("verified") is True and report.get("model") == "yolo26n"
                    and report.get("checks", {}).get("npu_training") is True
                    and report.get("checks", {}).get("onnx") is True
                    and set(allowed_devices()) <= set(map(str, report["device_ids"]))):
                raise ValueError("unverified runtime")
        except (KeyError, OSError, ValueError, TypeError):
            reason = "缺少匹配的 YOLO26n NPU 训练及 ONNX 实机验证报告"
    devices = []
    with svc.session() as db:
        for device in db.scalars(select(TrainingDevice).where(TrainingDevice.id.in_(allowed_devices()))):
            devices.append({
                "id": device.id,
                "status": ("offline" if device.heartbeat_at < now() - timedelta(seconds=120)
                           else "busy" if device.run_id else "idle"),
                "heartbeat_at": device.heartbeat_at.isoformat() + "Z",
            })
    enabled = not reason
    if enabled and not any(device["status"] != "offline" for device in devices):
        reason = "训练环境已验证，等待训练 worker 连接"
    return {"enabled": enabled, "reason": reason, "devices": devices}


def run_json(run):
    keys = ("id", "project_id", "created_by", "snapshot_id", "storage_id", "source_run_id",
            "model", "status", "params", "epoch", "device_id", "created_at", "started_at",
            "finished_at", "error")
    value = {key: getattr(run, key) for key in keys}
    for key in ("created_at", "started_at", "finished_at"):
        value[key] = value[key].isoformat() + "Z" if value[key] else None
    value["artifacts"] = [{key: item[key] for key in ("name", "size", "sha256")} for item in run.artifacts]
    return value


class TrainingService:
    def __init__(self, svc):
        self.svc = svc
        self.root = svc.settings.training_root

    def run_dir(self, run_id):
        return self.root / "runs" / str(int(run_id))

    def submit(self, project_id, user_id, parameters, storage_id=None, request=None):
        # A separate repeatable-read transaction freezes classes and annotations together.
        options = {"isolation_level": "REPEATABLE READ"} if self.svc.engine.dialect.name == "postgresql" else {}
        with self.svc.engine.connect().execution_options(**options) as connection, Session(
                bind=connection, expire_on_commit=False) as db:
            receipt, fresh = claim_task_request(db, request)
            if not fresh:
                return task_result(db, receipt, TrainingRun, run_json)
            target = self.svc.resolve_storage(db, project_id, storage_id)
            images = list(db.scalars(select(DatasetImage).where(
                DatasetImage.project_id == project_id, DatasetImage.status == "completed").order_by(DatasetImage.id)))
            if len(images) < 2 or not any(image.boxes for image in images):
                raise HTTPException(422, "训练至少需要两张已完成图片，且训练集须包含有效目标")
            classes = list(db.scalars(select(Category).where(
                Category.project_id == project_id).order_by(Category.class_id)))
            referenced = {box["class_id"] for image in images for box in image.boxes}
            classes = [category for category in classes if not category.archived or category.class_id in referenced]
            mapping = {category.class_id: index for index, category in enumerate(classes)}
            if not referenced <= mapping.keys():
                raise HTTPException(422, "标注引用了不存在的类别")
            payload = {
                "images": [{key: getattr(image, key) for key in (
                    "id", "storage_id", "storage_key", "etag", "object_version", "width",
                    "height", "version", "boxes", "source", "empty_confirmed")} for image in images],
                "classes": [{"class_id": category.class_id, "train_id": mapping[category.class_id],
                             "name": category.name} for category in classes],
                "splits": [],
                "artifact_storage": {"id": target.id, "prefix": target.allowed_prefix},
            }
            for params in parameters:
                if any(split["seed"] == params["seed"] and split["train_ratio"] == params["train_ratio"]
                       for split in payload["splits"]):
                    continue
                shuffled = list(images)
                random.Random(params["seed"]).shuffle(shuffled)
                cut = min(len(images) - 1, max(1, round(len(images) * params["train_ratio"])))
                train_ids = {image.id for image in shuffled[:cut]}
                if not any(image.boxes for image in shuffled[:cut]):
                    train_ids.remove(shuffled[0].id)
                    train_ids.add(next(image.id for image in shuffled[cut:] if image.boxes))
                payload["splits"].append({
                    "seed": params["seed"], "train_ratio": params["train_ratio"],
                    "train": sorted(train_ids), "val": sorted(image.id for image in images if image.id not in train_ids),
                })
            snapshot = TrainingSnapshot(project_id=project_id, payload=payload)
            db.add(snapshot)
            db.flush()
            runs = []
            for params in parameters:
                run = TrainingRun(project_id=project_id, created_by=user_id, snapshot_id=snapshot.id,
                                  storage_id=target.id, params=params)
                db.add(run)
                runs.append(run)
            if receipt is not None:
                db.flush()
                receipt.result_ids = [run.id for run in runs]
            db.commit()
            return [run_json(run) for run in runs]

    def register_device(self, device_id):
        if device_id not in allowed_devices():
            raise ValueError("Device is not allocated to the platform")
        with self.svc.session() as db:
            device = db.get(TrainingDevice, device_id)
            if not device:
                db.add(TrainingDevice(id=device_id))
                try:
                    db.commit()
                except IntegrityError:
                    db.rollback()
            else:
                if not device.run_id:
                    device.heartbeat_at = now()
                db.commit()

    def claim(self, role, device_id, token):
        if role == "trainer":
            if device_id not in allowed_devices():
                return None
            self.register_device(device_id)
        with self.svc.session() as db:
            if role == "trainer":
                if db.execute(update(TrainingDevice).where(
                    TrainingDevice.id == device_id, TrainingDevice.run_id.is_(None),
                ).values(worker_token=token, heartbeat_at=now())).rowcount != 1:
                    db.rollback()
                    return None
            state = "queued" if role == "trainer" else "exporting"
            candidate = db.scalar(select(TrainingRun).where(
                TrainingRun.status == state, TrainingRun.worker_token.is_(None),
                TrainingRun.cancel_requested.is_(False),
            ).order_by(TrainingRun.created_at, TrainingRun.id).with_for_update(skip_locked=True).limit(1))
            if not candidate:
                db.commit()
                return None
            values = dict(worker_token=token, heartbeat_at=now())
            if role == "trainer":
                values.update(status="preparing", device_id=device_id, started_at=now())
            result = db.execute(update(TrainingRun).where(
                TrainingRun.id == candidate.id, TrainingRun.status == state,
                TrainingRun.worker_token.is_(None), TrainingRun.cancel_requested.is_(False),
            ).values(**values))
            if result.rowcount != 1:
                db.rollback()
                return None
            if role == "trainer":
                db.execute(update(TrainingDevice).where(
                    TrainingDevice.id == device_id, TrainingDevice.worker_token == token,
                ).values(run_id=candidate.id))
            db.commit()
            db.expire_all()
            return db.get(TrainingRun, candidate.id)

    def heartbeat(self, run_id, token):
        with self.svc.session() as db:
            run = db.get(TrainingRun, run_id)
            if not run or run.worker_token != token or run.cancel_requested or run.status not in ACTIVE:
                return False
            run.heartbeat_at = now()
            if run.device_id:
                db.execute(update(TrainingDevice).where(
                    TrainingDevice.id == run.device_id, TrainingDevice.worker_token == token,
                ).values(heartbeat_at=now()))
            db.commit()
            return True

    def check_heartbeats(self):
        # Quarantine stale executions without freeing their device: only an
        # owned child exit or a newly acquired host flock confirms it is stopped.
        with self.svc.session() as db:
            db.execute(update(TrainingRun).where(
                TrainingRun.status.in_(ACTIVE), TrainingRun.worker_token.is_not(None),
                TrainingRun.heartbeat_at < now() - timedelta(seconds=120),
            ).values(status="interrupted", error="执行心跳已失联，等待确认进程结束后释放设备"))
            db.commit()

    def set_state(self, run_id, token, status, error=""):
        requested = status
        with self.svc.session() as db:
            run = db.scalar(select(TrainingRun).where(
                TrainingRun.id == run_id, TrainingRun.worker_token == token,
                TrainingRun.status.in_(ACTIVE | {"interrupted"}),
            ).with_for_update())
            if not run:
                return False
            if run.cancel_requested:
                status = "cancelled"
            elif run.status == "interrupted" and status != "export_failed":
                status = "interrupted"
            run.status, run.error, run.heartbeat_at = status, error, now()
            if status in TERMINAL:
                run.finished_at = now()
            if status in {"exporting", "completed"}:
                from .inference import register_version
                register_version(db, run)
            if status != "running":
                db.execute(update(TrainingDevice).where(
                    TrainingDevice.run_id == run.id, TrainingDevice.worker_token == token,
                ).values(run_id=None, worker_token=None, heartbeat_at=now()))
                run.worker_token = None
            db.commit()
            return status == requested

    def recover_device(self, device_id):
        # Called only while holding the host's per-device flock; the previous
        # container has exited, so its child process cannot keep using this card.
        with self.svc.session() as db:
            device = db.get(TrainingDevice, device_id)
            if device and device.run_id:
                run = db.get(TrainingRun, device.run_id)
                if run and run.status in {"preparing", "running", "interrupted"}:
                    run.status = "cancelled" if run.cancel_requested else "interrupted"
                    run.error = "训练 worker 已重启，任务中断，可手动重试"
                    run.finished_at, run.worker_token = now(), None
                device.run_id, device.worker_token = None, None
            if device:
                device.heartbeat_at = now()
            db.commit()

    def materialize(self, run_id, check=lambda: None):
        with self.svc.session() as db:
            run = db.get(TrainingRun, run_id)
            payload = db.get(TrainingSnapshot, run.snapshot_id).payload
            params = run.params
        directory = self.run_dir(run_id) / "dataset"
        directory.mkdir(parents=True, exist_ok=True)
        images = payload["images"]
        split = next(split for split in payload["splits"]
                     if split["seed"] == params["seed"] and split["train_ratio"] == params["train_ratio"])
        train_ids = set(split["train"])
        mapping = {item["class_id"]: item["train_id"] for item in payload["classes"]}
        for image in images:
            check()
            store = self.svc.storage_for(image["storage_id"])
            try:
                head = store.head(image["storage_key"])
            except Exception:
                raise TrainingDataError(f"图片 {image['id']} 的源对象缺失或不可读取") from None
            if head["etag"] != image["etag"] or head["version"] != image["object_version"]:
                raise TrainingDataError(f"图片 {image['id']} 的源对象发生变化")
            try:
                normalized, dimensions = normalize(store.read(image["storage_key"], image["etag"], image["object_version"]))
            except Exception:
                raise TrainingDataError(f"图片 {image['id']} 读取或解码失败") from None
            if dimensions != (image["width"], image["height"]):
                raise TrainingDataError(f"图片 {image['id']} 尺寸与快照不一致")
            split = "train" if image["id"] in train_ids else "val"
            image_dir, label_dir = directory / "images" / split, directory / "labels" / split
            image_dir.mkdir(parents=True, exist_ok=True)
            label_dir.mkdir(parents=True, exist_ok=True)
            name = f"image_{image['id']:08d}"
            (image_dir / f"{name}.jpg").write_bytes(normalized)
            lines = []
            for box in image["boxes"]:
                x, y = box["x"], box["y"]
                width, height = box["width"], box["height"]
                lines.append(f"{mapping[box['class_id']]} "
                             f"{(x + width / 2) / image['width']:.8f} "
                             f"{(y + height / 2) / image['height']:.8f} "
                             f"{width / image['width']:.8f} {height / image['height']:.8f}")
            (label_dir / f"{name}.txt").write_text("\n".join(lines) + ("\n" if lines else ""))
        config = {"path": str(directory.resolve()), "train": "images/train", "val": "images/val",
                  "nc": len(mapping), "names": {item["train_id"]: item["name"] for item in payload["classes"]}}
        (directory / "data.yaml").write_text(yaml.safe_dump(config, allow_unicode=True, sort_keys=False))
        parent = directory.parent
        (parent / "snapshot.json").write_text(json.dumps(payload, ensure_ascii=False, sort_keys=True))
        (parent / "class-map.json").write_text(json.dumps(payload["classes"], ensure_ascii=False))
        (parent / "parameters.json").write_text(json.dumps(params, sort_keys=True))
        return directory

    def ingest_metrics(self, run_id, token):
        path = self.run_dir(run_id) / "metrics.ndjson"
        if not path.exists():
            return
        # A small row per epoch bounds report size even for long training runs.
        with self.svc.session() as db:
            run = db.get(TrainingRun, run_id)
            if not run or run.worker_token != token:
                return
            existing = {metric.epoch: metric for metric in db.scalars(
                select(TrainingMetric).where(TrainingMetric.run_id == run_id))}
            for line in path.read_text().splitlines():
                try:
                    entry = json.loads(line)
                    epoch = int(entry["epoch"])
                    if epoch < 1 or epoch > run.params["epochs"]:
                        continue
                    metric = existing.get(epoch)
                    if not metric:
                        metric = TrainingMetric(run_id=run_id, epoch=epoch)
                        db.add(metric)
                        existing[epoch] = metric
                    for key in METRICS:
                        number = entry.get(key)
                        setattr(metric, key, float(number) if number is not None and math.isfinite(float(number)) else None)
                    run.epoch = max(run.epoch, epoch)
                except (ValueError, TypeError, KeyError):
                    continue
            db.commit()

    def publish(self, run_id, token, names):
        directory = self.run_dir(run_id)
        with self.svc.session() as db:
            run = db.get(TrainingRun, run_id)
            if not run or run.worker_token != token or run.cancel_requested:
                raise RuntimeError("任务已取消或执行权已失效")
            store = self.svc.storage_for(run.storage_id)
            prefix = db.get(TrainingSnapshot, run.snapshot_id).payload["artifact_storage"]["prefix"]
        for name in names:
            path = directory / name
            if not path.is_file():
                raise FileNotFoundError(f"缺少训练成果 {name}")
            digest = hashlib.sha256()
            with path.open("rb") as stream:
                for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                    digest.update(chunk)
            key = f"platform-artifacts/projects/{run.project_id}/training/{run_id}/{name}"
            if prefix:
                key = prefix.rstrip("/") + "/" + key
            head = store.put_file(key, path)
            if head["size"] != path.stat().st_size:
                raise ValueError("成果上传长度不一致")
            remote = hashlib.sha256()
            for chunk in store.iter_bytes(key, head["etag"], head["version"]):
                remote.update(chunk)
            if remote.hexdigest() != digest.hexdigest():
                raise ValueError("成果上传校验失败")
            artifact = dict(name=name, size=path.stat().st_size, sha256=digest.hexdigest(),
                            key=key, etag=head["etag"], version=head["version"], storage_id=run.storage_id)
            with self.svc.session() as db:
                current = db.scalar(select(TrainingRun).where(
                    TrainingRun.id == run_id, TrainingRun.worker_token == token,
                    TrainingRun.cancel_requested.is_(False),
                ).with_for_update())
                if not current:
                    raise RuntimeError("任务已取消或执行权已失效")
                current.artifacts = [item for item in current.artifacts if item["name"] != name] + [artifact]
                db.commit()

    def cleanup(self):
        cutoff = now() - timedelta(days=7)
        with self.svc.session() as db:
            runs = db.scalars(select(TrainingRun).where(
                TrainingRun.status.in_(TERMINAL), TrainingRun.finished_at < cutoff,
                TrainingRun.worker_token.is_(None),
            ).with_for_update(skip_locked=True))
            for run in runs:
                shutil.rmtree(self.run_dir(run.id), ignore_errors=True)
            db.commit()
