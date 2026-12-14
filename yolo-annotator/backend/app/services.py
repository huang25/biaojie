from datetime import timedelta
from collections import OrderedDict
from itertools import islice
import logging
import os
from pathlib import Path
import random
import tempfile
import threading
import time
from types import SimpleNamespace
import zipfile

from fastapi import HTTPException
from sqlalchemy import create_engine, event, select, update, delete, func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker
import yaml
from botocore.exceptions import ClientError

from .config import Settings
from .models import Category, DatasetImage, ImportItem, Job, LoginAttempt, LoginSession, Project, StorageConfig, StorageGrant, User, now
from .security import hash_password
from .storage import LocalStorage, S3Storage, normalize
from .storage_registry import CredentialCipher, adapter_for, ensure_current_schema, legacy_config


logger = logging.getLogger(__name__)
ERROR_PREVIEW_LIMIT = 100


class LostAttempt(Exception):
    pass


class Services:
    def __init__(self, settings=None, initialize=True):
        self.settings = settings or Settings()
        self.settings.validate()
        options = {"pool_pre_ping": True}
        if self.settings.database_url.startswith("sqlite"):
            options["connect_args"] = {"check_same_thread": False, "timeout": 30}
        self.engine = create_engine(self.settings.database_url, **options)
        if self.engine.dialect.name == "sqlite":
            @event.listens_for(self.engine, "connect")
            def sqlite_settings(connection, _):
                connection.execute("PRAGMA foreign_keys=ON")
                connection.execute("PRAGMA journal_mode=WAL")
        self.session = sessionmaker(self.engine, expire_on_commit=False)
        self._storage_adapters = OrderedDict()
        self._thumbnail_cache = OrderedDict()
        self._thumbnail_bytes = 0
        self._cache_lock = threading.RLock()
        self.credential_cipher = CredentialCipher(self.settings)
        self.storage = (LocalStorage(self.settings.storage_root) if self.settings.storage_backend == "local"
                        else S3Storage(self.settings))
        self.export_dir = self.settings.staging_root / "exports"
        self.export_dir.mkdir(exist_ok=True)
        if initialize:
            ensure_current_schema(self.engine)
            with self.session() as db:
                legacy = legacy_config(db, self.settings, self.credential_cipher)
                self.legacy_storage_id = legacy.id
                if self.settings.storage_backend == "s3":
                    self.storage = adapter_for(legacy, self.credential_cipher)
                    self._legacy_credentials = legacy.credentials_encrypted
                db.commit()
            self.bootstrap()
            self.maintenance()

    def storage_for(self, storage_id):
        if storage_id is None:
            return self.storage
        with self.session() as db:
            config = db.get(StorageConfig, storage_id)
            if config is None:
                raise ValueError("Storage configuration no longer exists")
            if config.is_legacy:
                if self.settings.storage_backend == "s3" and getattr(
                        self, "_legacy_credentials", None) != config.credentials_encrypted:
                    self.storage = adapter_for(config, self.credential_cipher)
                    self._legacy_credentials = config.credentials_encrypted
                return self.storage
            identity = (config.id, config.endpoint, config.bucket, config.region, config.credentials_encrypted)
            with self._cache_lock:
                adapter = self._storage_adapters.get(identity)
                if adapter is None:
                    adapter = adapter_for(config, self.credential_cipher)
                    self._storage_adapters[identity] = adapter
                    if len(self._storage_adapters) > 32:
                        self._storage_adapters.popitem(last=False)
                else:
                    self._storage_adapters.move_to_end(identity)
                return adapter

    def resolve_storage(self, db, project_id, storage_id=None):
        project = db.get(Project, project_id)
        if project.portal_storage_prefix is not None:
            if storage_id is not None and storage_id != project.default_storage_id:
                raise HTTPException(403, "项目只允许使用绑定的存储")
            config = db.get(StorageConfig, project.default_storage_id)
            if config is None or not config.enabled or config.is_legacy:
                raise HTTPException(503, "项目存储不可用")
            return SimpleNamespace(id=config.id, allowed_prefix=project.portal_storage_prefix)
        selected = storage_id if storage_id is not None else project.default_storage_id
        config = db.scalar(select(StorageConfig).where(StorageConfig.id == selected).with_for_update()
                           .execution_options(populate_existing=True)) if selected is not None else None
        if not config or not config.enabled or not db.get(StorageGrant, (config.id, project_id)):
            raise HTTPException(403, "项目未获授权使用此存储或存储已停用")
        return config

    def bootstrap(self):
        with self.session() as db:
            if not db.scalar(select(func.count(User.id))):
                if not self.settings.admin_username or not self.settings.admin_password:
                    raise ValueError("First startup requires BOOTSTRAP_ADMIN_USERNAME and BOOTSTRAP_ADMIN_PASSWORD")
                db.add(User(username=self.settings.admin_username, display_name="管理员",
                            password_hash=hash_password(self.settings.admin_password), is_admin=True))
                try:
                    db.commit()
                except IntegrityError:
                    db.rollback()

    def current_object(self, db, image):
        if image.status == "invalid":
            raise HTTPException(409, "原始对象已变化，请项目负责人重新导入")
        if image.source != "cloud":
            return
        try:
            head = self.storage_for(image.storage_id).head(image.storage_key)
            valid = head["etag"] == image.etag and head["version"] == image.object_version
        except FileNotFoundError:
            valid = False
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") in {"404", "NoSuchKey", "NotFound"}:
                valid = False
            else:
                raise HTTPException(503, "云端存储暂不可用，请稍后重试") from exc
        except Exception as exc:
            raise HTTPException(503, "云端存储暂不可用，请稍后重试") from exc
        if not valid:
            db.execute(update(DatasetImage).where(DatasetImage.id == image.id).values(
                status="invalid", version=DatasetImage.version + 1,
                lease_token=None, lease_user_id=None, lease_expires_at=None))
            db.commit()
            raise HTTPException(409, "云端对象已变化或不可读取，请项目负责人确认并重新导入")

    def read_image(self, db, image, thumbnail=False):
        self.current_object(db, image)
        cache_key = (image.storage_id, image.storage_key, image.etag, image.object_version,
                     image.width, image.height)
        if thumbnail:
            with self._cache_lock:
                cached = self._thumbnail_cache.get(cache_key)
                if cached and cached[0] > time.monotonic():
                    self._thumbnail_cache.move_to_end(cache_key)
                    return cached[1]
                if cached:
                    self._thumbnail_bytes -= len(cached[1])
                    del self._thumbnail_cache[cache_key]
        try:
            data = self.storage_for(image.storage_id).read(image.storage_key, image.etag, image.object_version)
            result, dimensions = normalize(data, thumbnail)
            if dimensions != (image.width, image.height):
                raise ValueError("图片尺寸发生变化")
            if thumbnail and len(result) <= 32 * 1024 * 1024:
                with self._cache_lock:
                    previous = self._thumbnail_cache.pop(cache_key, None)
                    if previous:
                        self._thumbnail_bytes -= len(previous[1])
                    self._thumbnail_cache[cache_key] = (time.monotonic() + 300, result)
                    self._thumbnail_bytes += len(result)
                    while len(self._thumbnail_cache) > 256 or self._thumbnail_bytes > 32 * 1024 * 1024:
                        _, removed = self._thumbnail_cache.popitem(last=False)
                        self._thumbnail_bytes -= len(removed[1])
            return result
        except HTTPException:
            raise
        except Exception as exc:
            code = exc.response.get("Error", {}).get("Code") if isinstance(exc, ClientError) else None
            if not isinstance(exc, (ValueError, FileNotFoundError)) and code not in {
                "404", "NoSuchKey", "NotFound", "412", "PreconditionFailed",
            }:
                raise HTTPException(503, "图片存储暂不可用，请稍后重试") from exc
            if image.source == "cloud":
                db.execute(update(DatasetImage).where(DatasetImage.id == image.id).values(
                    status="invalid", version=DatasetImage.version + 1))
                db.commit()
            logger.warning("Image %s is unavailable: %s", image.id, type(exc).__name__)
            raise HTTPException(409, "无法读取原始图片，请项目负责人检查数据源") from exc

    def dispatch(self, job_id):
        if self.settings.task_mode == "eager":
            self.run_job(job_id)
        else:
            from .tasks import celery_app
            with self.session() as db:
                generation = db.scalar(select(Job.attempt).where(Job.id == job_id))
            try:
                celery_app.send_task("annotator.run_job", args=[job_id])
            except Exception:
                logger.exception("Could not dispatch job %s", job_id)
                with self.session() as db:
                    db.execute(update(Job).where(
                        Job.id == job_id, Job.status == "queued", Job.attempt == generation).values(
                        status="failed", finished_at=now(),
                        errors=[{"filename": "", "message": "任务队列暂不可用，请重试"}]))
                    db.commit()

    def run_job(self, job_id):
        with self.session() as db:
            claimed = db.execute(update(Job).where(Job.id == job_id, Job.status == "queued").values(
                status="running", attempt=Job.attempt + 1, updated_at=now()).returning(
                Job.attempt, Job.kind)).first()
            db.commit()
            if not claimed:
                return
            attempt, kind = claimed
        try:
            if kind == "export":
                self.export_job(job_id, attempt)
            else:
                self.import_job(job_id, attempt)
        except LostAttempt:
            return
        except Exception:
            logger.exception("Job %s failed", job_id)
            with self.session() as db:
                if not self.heartbeat(db, job_id, attempt):
                    return
                job = db.get(Job, job_id)
                job.status = "failed"
                job.finished_at = now()
                job.updated_at = now()
                if job.kind == "export":
                    job.failed = max(job.total - job.succeeded, 1)
                    job.processed = job.total
                job.errors = [*job.errors[:ERROR_PREVIEW_LIMIT - 1],
                              {"filename": "", "message": "任务处理失败，请检查后台日志并重试"}]
                db.commit()

    @staticmethod
    def heartbeat(db, job_id, attempt, **values):
        # The conditional write also serializes short mutation/publication sections.
        return db.execute(update(Job).where(
            Job.id == job_id, Job.status == "running", Job.attempt == attempt).values(
            updated_at=now(), **values)).rowcount == 1

    def require_attempt(self, db, job_id, attempt, **values):
        if not self.heartbeat(db, job_id, attempt, **values):
            raise LostAttempt()

    def recount(self, db, job):
        db.flush()
        counts = dict(db.execute(select(ImportItem.status, func.count()).where(
            ImportItem.job_id == job.id).group_by(ImportItem.status)).all())
        job.total = sum(counts.values())
        job.succeeded = counts.get("completed", 0)
        job.failed = counts.get("failed", 0)
        job.processed = job.succeeded + job.failed
        job.errors = [{"filename": filename, "message": error} for filename, error in db.execute(
            select(ImportItem.filename, ImportItem.error).where(
                ImportItem.job_id == job.id, ImportItem.status == "failed").order_by(
                ImportItem.id).limit(ERROR_PREVIEW_LIMIT))]
        job.updated_at = now()

    def import_job(self, job_id, attempt):
        with self.session() as db:
            job = db.get(Job, job_id)
            listing = job.kind == "cloud" and not job.payload.get("listed")
            prefix = job.payload.get("prefix")
            storage_id = job.storage_id
        storage = self.storage_for(storage_id)
        if listing:
            keys = iter(storage.list(prefix))
            while batch := list(islice(keys, 100)):
                with self.session() as db:
                    self.require_attempt(db, job_id, attempt)
                    existing = set(db.scalars(select(ImportItem.storage_key).where(
                        ImportItem.job_id == job_id, ImportItem.storage_key.in_(batch))))
                    added = 0
                    for key in batch:
                        if key in existing:
                            continue
                        db.add(ImportItem(job_id=job_id, filename=Path(key).name[:255], storage_key=key,
                                          storage_id=storage_id))
                        existing.add(key)
                        added += 1
                    db.execute(update(Job).where(Job.id == job_id).values(total=Job.total + added))
                    db.commit()
            with self.session() as db:
                self.require_attempt(db, job_id, attempt)
                job = db.get(Job, job_id)
                job.payload = {**job.payload, "listed": True}
                self.recount(db, job)
                db.commit()
        last_id = 0
        while True:
            with self.session() as db:
                item_ids = list(db.scalars(select(ImportItem.id).where(
                    ImportItem.job_id == job_id, ImportItem.status == "pending", ImportItem.id > last_id
                ).order_by(ImportItem.id).limit(100)))
            if not item_ids:
                break
            for item_id in item_ids:
                last_id = item_id
                with self.session() as db:
                    self.require_attempt(db, job_id, attempt)
                    job = db.get(Job, job_id)
                    item = db.get(ImportItem, item_id)
                    project_id, filename = job.project_id, item.filename
                    storage_key, staging_path = item.storage_key, item.staging_path
                    item_storage_id = item.storage_id if item.storage_id is not None else storage_id
                    storage = self.storage_for(item_storage_id)
                    existing_id = db.scalar(select(DatasetImage.id).where(
                        DatasetImage.project_id == project_id, DatasetImage.storage_id == item_storage_id,
                        DatasetImage.storage_key == storage_key))
                    db.commit()
                uploaded_key, committed = None, False
                try:
                    if not existing_id:
                        if staging_path:
                            path = Path(staging_path)
                            if not path.is_file():
                                raise ValueError("暂存文件已过期，请重新上传")
                            if path.stat().st_size > self.settings.max_upload_bytes:
                                raise ValueError("图片超过 50MB 限制")
                            data = path.read_bytes()
                            _, (width, height) = normalize(data)
                            # Obsolete uploads may finish I/O, but can only write their own object.
                            storage_key = f"{storage_key}/attempt-{attempt}"
                            uploaded_key = storage_key
                            head = storage.put_file(storage_key, path)
                        else:
                            head = storage.head(storage_key)
                            if head["size"] > self.settings.max_upload_bytes:
                                raise ValueError("图片超过 50MB 限制")
                            data = storage.read(storage_key, head["etag"], head["version"])
                            _, (width, height) = normalize(data)
                    with self.session() as db:
                        self.require_attempt(db, job_id, attempt)
                        item = db.get(ImportItem, item_id)
                        if item.status != "pending":
                            continue
                        if not existing_id:
                            image = DatasetImage(
                                project_id=project_id, filename=filename, storage_key=storage_key, storage_id=item_storage_id,
                                etag=head["etag"], object_version=head["version"], width=width, height=height,
                                source="upload" if staging_path else "cloud")
                            db.add(image)
                            db.flush()
                            existing_id = image.id
                        item.image_id, item.storage_key = existing_id, storage_key
                        item.status, item.error = "completed", ""
                        db.execute(update(Job).where(Job.id == job_id).values(
                            processed=Job.processed + 1, succeeded=Job.succeeded + 1))
                        db.commit()
                        committed = True
                    if staging_path:
                        with self.session() as db:
                            self.require_attempt(db, job_id, attempt)
                            Path(staging_path).unlink(missing_ok=True)
                            db.commit()
                except LostAttempt:
                    raise
                except Exception as exc:
                    with self.session() as db:
                        self.require_attempt(db, job_id, attempt)
                        item = db.get(ImportItem, item_id)
                        if item.status != "pending":
                            continue
                        item.status = "failed"
                        item.error = (str(exc)[:300] if isinstance(exc, (ValueError, FileNotFoundError))
                                      else "图片读取失败或格式不受支持")
                        logger.warning("Import item %s failed: %s", item_id, type(exc).__name__)
                        job = db.get(Job, job_id)
                        job.processed += 1
                        job.failed += 1
                        if len(job.errors) < ERROR_PREVIEW_LIMIT:
                            job.errors = [*job.errors, {"filename": item.filename, "message": item.error}]
                        db.commit()
                finally:
                    if uploaded_key and not committed:
                        try:
                            storage.delete(uploaded_key)
                        except Exception:
                            logger.warning("Could not remove abandoned upload object %s", uploaded_key)
        with self.session() as db:
            self.require_attempt(db, job_id, attempt)
            job = db.get(Job, job_id)
            self.recount(db, job)
            job.status = "completed" if job.succeeded or not job.failed else "failed"
            job.finished_at = now()
            db.commit()

    @staticmethod
    def zip_write(archive, name, data=b""):
        info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
        info.compress_type = zipfile.ZIP_DEFLATED
        info.external_attr = (0o40755 if name.endswith("/") else 0o100644) << 16
        archive.writestr(info, data)

    def export_image(self, image, job_id, attempt):
        try:
            storage = self.storage_for(image.get("storage_id"))
            head = storage.head(image["storage_key"])
            if head["etag"] != image["etag"] or head["version"] != image["object_version"]:
                raise ValueError("快照中的原图已变化，无法导出")
            raw = storage.read(image["storage_key"], image["etag"], image["object_version"])
            data, dimensions = normalize(raw)
            if dimensions != (image["width"], image["height"]):
                raise ValueError("快照中的原图尺寸已变化")
            return data
        except Exception as exc:
            code = exc.response.get("Error", {}).get("Code") if isinstance(exc, ClientError) else None
            changed = isinstance(exc, (ValueError, FileNotFoundError)) or code in {
                "404", "NoSuchKey", "NotFound", "412", "PreconditionFailed"}
            if changed and image.get("source") == "cloud":
                with self.session() as db:
                    self.require_attempt(db, job_id, attempt)
                    db.execute(update(DatasetImage).where(
                        DatasetImage.id == image["id"], DatasetImage.etag == image["etag"],
                        DatasetImage.object_version == image["object_version"]).values(
                        status="invalid", version=DatasetImage.version + 1,
                        lease_token=None, lease_user_id=None, lease_expires_at=None))
                    db.commit()
            raise

    def export_job(self, job_id, attempt):
        with self.session() as db:
            job = db.get(Job, job_id)
            snapshot = job.payload
        images = sorted(snapshot["images"], key=lambda image: image["id"])
        random.Random(snapshot["seed"]).shuffle(images)
        train_count = round(len(images) * snapshot["train_ratio"])
        train_ids = {image["id"] for image in images[:train_count]}
        descriptor, temp = tempfile.mkstemp(prefix=f".{job_id}-{attempt}-", suffix=".zip", dir=self.export_dir)
        os.close(descriptor)
        final = self.export_dir / f"{job_id}-{attempt}.zip"
        try:
            with zipfile.ZipFile(temp, "w") as archive:
                for directory in ("images/train/", "images/val/", "labels/train/", "labels/val/"):
                    self.zip_write(archive, directory)
                names = {int(category["class_id"]): category["name"] for category in snapshot["classes"]}
                config = yaml.safe_dump(
                    {"train": "images/train", "val": "images/val", "nc": len(names), "names": names},
                    allow_unicode=True, sort_keys=False,
                ).encode()
                self.zip_write(archive, "data.yaml", config)
                for image in sorted(images, key=lambda value: value["id"]):
                    with self.session() as db:
                        self.require_attempt(db, job_id, attempt)
                        db.commit()
                    data = self.export_image(image, job_id, attempt)
                    split = "train" if image["id"] in train_ids else "val"
                    name = f"image_{image['id']:08d}"
                    self.zip_write(archive, f"images/{split}/{name}.jpg", data)
                    lines = []
                    for box in image["boxes"]:
                        x = (box["x"] + box["width"] / 2) / image["width"]
                        y = (box["y"] + box["height"] / 2) / image["height"]
                        w, h = box["width"] / image["width"], box["height"] / image["height"]
                        lines.append(f"{box['class_id']} {x:.8f} {y:.8f} {w:.8f} {h:.8f}")
                    self.zip_write(archive, f"labels/{split}/{name}.txt",
                                   (("\n".join(lines) + "\n") if lines else "").encode())
                    with self.session() as db:
                        self.require_attempt(db, job_id, attempt,
                                             processed=Job.processed + 1, succeeded=Job.succeeded + 1)
                        db.commit()
            with self.session() as db:
                self.require_attempt(db, job_id, attempt)
                os.replace(temp, final)
                self.require_attempt(db, job_id, attempt, status="completed", result_key=final.name,
                                     finished_at=now(),
                                     expires_at=now() + timedelta(hours=self.settings.export_ttl_hours))
                db.commit()
        finally:
            Path(temp).unlink(missing_ok=True)

    def maintenance(self):
        threshold = now() - timedelta(seconds=self.settings.job_stale_seconds)
        with self.session() as db:
            stale = db.scalars(select(Job).where(
                Job.status.in_(["running", "queued"]), Job.updated_at < threshold
            ).with_for_update().execution_options(populate_existing=True)).all()
            for job in stale:
                job.status = "failed"
                job.finished_at = now()
                job.errors = [*job.errors[:ERROR_PREVIEW_LIMIT - 1],
                              {"filename": "", "message": "任务中断或超时，可重试继续处理"}]
            expired = db.scalars(select(Job).where(
                Job.kind == "export", Job.status == "completed", Job.expires_at < now()
            ).with_for_update().execution_options(populate_existing=True)).all()
            for job in expired:
                if job.result_key:
                    (self.export_dir / job.result_key).unlink(missing_ok=True)
                job.status = "expired"
                job.result_key = None
            db.execute(delete(LoginSession).where(LoginSession.expires_at < now()))
            db.execute(delete(LoginAttempt).where(LoginAttempt.expires_at < now()))
            db.commit()
            cutoff = now() - timedelta(hours=self.settings.stage_retention_hours)
            for path in self.settings.staging_root.glob("upload-*"):
                try:
                    old = path.stat().st_mtime < cutoff.timestamp()
                except FileNotFoundError:
                    continue
                if not old:
                    continue
                job = db.scalar(select(Job).join(ImportItem).where(
                    ImportItem.staging_path == str(path)).with_for_update(of=Job)
                    .execution_options(populate_existing=True))
                if not job or job.status not in {"queued", "running"}:
                    path.unlink(missing_ok=True)
                db.commit()
            for path in self.export_dir.glob("*.zip"):
                try:
                    old = path.stat().st_mtime < threshold.timestamp()
                except FileNotFoundError:
                    continue
                if not old:
                    continue
                parts = path.stem.lstrip(".").split("-")
                job = db.scalar(select(Job).where(Job.id == int(parts[0])).with_for_update()
                                .execution_options(populate_existing=True)) if parts[0].isdigit() else None
                active = job and (job.result_key == path.name or (
                    len(parts) > 2 and parts[1].isdigit()
                    and job.status == "running" and job.attempt == int(parts[1])))
                if not active:
                    path.unlink(missing_ok=True)
                db.commit()
