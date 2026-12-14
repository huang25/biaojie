"""Model publication and durable per-image inference jobs."""
from datetime import timedelta, timezone
import json
import logging
from pathlib import PurePosixPath
import shutil
import uuid
import zipfile

from fastapi import HTTPException
from fastapi.responses import StreamingResponse
from starlette.background import BackgroundTask
from sqlalchemy import func, select, update

from .inference_models import InferenceItem, InferenceJob, InferenceKey, InferenceURLPolicy, ModelService, ModelVersion
from .inference_urls import fetch_image, validate_url
from .models import Project, now
from .security import token_hash
from .storage import normalize
from .training_models import TrainingSnapshot


MAX_IMAGE_BYTES = 20 * 1024 * 1024
MAX_BATCH = 100
MAX_PENDING = 1000
RETENTION = timedelta(hours=24)
logger = logging.getLogger(__name__)


def date_json(value):
    return value.isoformat() + "Z" if value is not None else None


def lock_project(db, project_id):
    if db.bind.dialect.name == "sqlite":
        db.execute(update(Project).where(Project.id == project_id).values(id=Project.id))
    return db.scalar(select(Project).where(Project.id == project_id).with_for_update())


def register_version(db, run):
    best = next((item for item in run.artifacts if item["name"] == "best.pt"), None)
    if best and not db.scalar(select(ModelVersion.id).where(ModelVersion.training_run_id == run.id)):
        snapshot = db.get(TrainingSnapshot, run.snapshot_id)
        db.add(ModelVersion(project_id=run.project_id, training_run_id=run.id, storage_id=best["storage_id"],
                            artifact=best, classes=snapshot.payload["classes"], imgsz=run.params["imgsz"]))


def authenticate_key(db, token, project_id=None):
    if not token or not 20 <= len(token) <= 128:
        raise HTTPException(401, "需要有效的 X-API-Key")
    key = db.scalar(select(InferenceKey).where(
        InferenceKey.digest == token_hash(token), InferenceKey.revoked_at.is_(None)))
    if not key:
        raise HTTPException(401, "需要有效的 X-API-Key")
    if project_id is not None and key.project_id != project_id:
        raise HTTPException(403, "API Key 不属于此项目")
    return key


def owned_job(db, job_id, key_id):
    job = db.get(InferenceJob, job_id) if len(job_id) == 32 else None
    if not job or job.key_id != key_id:
        raise HTTPException(404, "推理任务不存在")
    return job


def job_json(db, job, detail=False):
    expired = job.expires_at is not None and job.expires_at <= now()
    result = dict(id=job.id, project_id=job.project_id, version_id=job.version_id,
                  status="expired" if expired else job.status, total=job.total, processed=job.processed,
                  failed=job.failed, succeeded=job.processed - job.failed, created_at=date_json(job.created_at),
                  expires_at=date_json(job.expires_at), error=job.error if not expired else "",
                  result_available=job.archive_ready and not expired)
    if detail:
        result["errors"] = ([] if expired else [
            dict(index=item.index, filename=item.filename, message=item.error)
            for item in db.scalars(select(InferenceItem).where(
                InferenceItem.job_id == job.id, InferenceItem.status == "failed").order_by(InferenceItem.index))
        ])
        if job.total == 1 and job.status == "completed" and not expired:
            item = db.get(InferenceItem, (job.id, 0))
            if item and item.result is not None:
                result["result"] = item.result
    return result


class InferenceService:
    def __init__(self, svc):
        self.svc = svc
        self.root = svc.settings.staging_root / "inference"

    def job_dir(self, job_id):
        return self.root / "jobs" / uuid.UUID(job_id).hex

    def submit(self, key_id, project_id, entries, *, key_digest=None):
        if not 1 <= len(entries) <= MAX_BATCH:
            raise HTTPException(422, "每批须包含 1 至 100 张图片")
        job_id = uuid.uuid4().hex
        directory = self.job_dir(job_id)
        directory.mkdir(mode=0o700, parents=True)
        items = []
        try:
            for index, (filename, source) in enumerate(entries):
                label = PurePosixPath(filename.replace("\\", "/")).name
                label = "".join(char for char in label if char.isprintable())[:255] or f"image-{index + 1}"
                if isinstance(source, str):
                    try:
                        validate_url(source)
                    except ValueError:
                        raise HTTPException(422, "图片 URL 格式无效") from None
                else:
                    total = 0
                    with (directory / str(index)).open("xb") as output:
                        while chunk := source.read(1024 * 1024):
                            total += len(chunk)
                            if total > MAX_IMAGE_BYTES:
                                raise HTTPException(413, "单张图片不得超过 20 MB")
                            output.write(chunk)
                    if not total:
                        raise HTTPException(422, "图片文件不能为空")
                items.append(InferenceItem(job_id=job_id, index=index, filename=label,
                                           url=source if isinstance(source, str) else None))
            with self.svc.session.begin() as db:
                # Serialize quota checks, activation, and key changes per project.
                lock_project(db, project_id)
                key = db.get(InferenceKey, key_id)
                if (not key or key.project_id != project_id or key.revoked_at
                        or (key_digest is not None and key.digest != key_digest)):
                    raise HTTPException(401, "API Key 已失效")
                model = db.get(ModelService, project_id)
                if not model or not model.active_version_id:
                    raise HTTPException(409, "项目没有已发布的推理模型")
                pending = db.scalar(select(func.coalesce(func.sum(InferenceJob.total - InferenceJob.processed), 0))
                                    .where(InferenceJob.project_id == project_id,
                                           InferenceJob.status.in_(("queued", "running"))))
                if pending + len(items) > MAX_PENDING:
                    raise HTTPException(429, "项目待推理图片已达到上限，请稍后重试")
                job = InferenceJob(id=job_id, project_id=project_id, key_id=key_id,
                                   version_id=model.active_version_id, total=len(items))
                db.add(job)
                db.flush()
                db.add_all(items)
            return job
        except Exception:
            # An uncertain commit must not remove input for a job that may exist.
            with self.svc.session() as db:
                if not db.get(InferenceJob, job_id):
                    shutil.rmtree(directory)
            raise

    def publish_next(self, load):
        with self.svc.session() as db:
            candidate = db.scalar(select(ModelService).where(ModelService.pending_version_id.is_not(None))
                                  .order_by(ModelService.requested_at, ModelService.project_id).limit(1))
            if not candidate:
                return False
            project_id, request_id = candidate.project_id, candidate.request_id
            version = db.get(ModelVersion, candidate.pending_version_id)
        message = ""
        try:
            load(version)
        except Exception as exc:
            logger.warning("Model version %s did not load: %s", version.id, type(exc).__name__)
            message = "模型校验或 NPU 加载失败，活动模型保持不变"
        with self.svc.session.begin() as db:
            lock_project(db, project_id)
            state = db.get(ModelService, project_id)
            if state.request_id != request_id:
                return True
            if not message:
                state.active_version_id = version.id
                db.get(ModelVersion, version.id).activated_at = now()
            state.pending_version_id = state.request_id = state.requested_at = None
            state.error = message
        return True

    def work_one(self, predict):
        # The worker holds the single host NPU flock across selection and inference.
        # A restarted container can immediately resume the same running row.
        with self.svc.session.begin() as db:
            job = db.scalar(select(InferenceJob).where(InferenceJob.status.in_(("queued", "running")))
                            .order_by(InferenceJob.status.desc(), InferenceJob.created_at, InferenceJob.id)
                            .with_for_update(skip_locked=True).limit(1))
            if not job:
                return False
            job.status = "running"
            item = db.scalar(select(InferenceItem).where(
                InferenceItem.job_id == job.id, InferenceItem.status == "pending").order_by(InferenceItem.index).limit(1))
            version = db.get(ModelVersion, job.version_id)
            policy = db.get(InferenceURLPolicy, 1) if item and item.url else None
        if item:
            source = self.job_dir(job.id) / str(item.index)
            result, error = None, ""
            try:
                data = (fetch_image(item.url, policy.domains if policy else [], policy.cidrs if policy else [],
                                    MAX_IMAGE_BYTES) if item.url else source.read_bytes())
                normalized, _ = normalize(data)
            except Exception as exc:
                logger.info("Inference input %s/%s rejected: %s", job.id, item.index, type(exc).__name__)
                error = "图片无效、不可读取或 URL 未获授权"
            if not error:
                try:
                    result = predict(version, normalized)
                except Exception as exc:
                    logger.warning("Inference %s/%s failed: %s", job.id, item.index, type(exc).__name__)
                    error = "NPU 推理失败，请联系管理员"
            with self.svc.session.begin() as db:
                current = db.get(InferenceItem, (job.id, item.index))
                current.status, current.result, current.error = ("failed" if error else "completed"), result, error
                current.url = None
                job = db.get(InferenceJob, job.id)
                job.processed += 1
                job.failed += int(bool(error))
        if job.processed == job.total:
            try:
                self.finish(job.id)
            except OSError as exc:
                logger.warning("Inference archive %s failed: %s", job.id, type(exc).__name__)
                with self.svc.session.begin() as db:
                    job = db.get(InferenceJob, job.id)
                    job.status = "completed" if job.failed < job.total else "failed"
                    job.expires_at = now() + RETENTION
                    job.error = "结果 ZIP 无法写入，请联系管理员"
        return True

    def finish(self, job_id):
        directory = self.job_dir(job_id)
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        temporary = directory / "result.partial"
        with self.svc.session.begin() as db:
            job = db.get(InferenceJob, job_id)
            items = db.scalars(select(InferenceItem).where(InferenceItem.job_id == job_id)
                               .order_by(InferenceItem.index))
            index, failures = [], []
            with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED) as archive:
                with archive.open("results.jsonl", "w") as stream:
                    for item in items:
                        entry = dict(index=item.index, filename=item.filename)
                        index.append({**entry, "status": item.status})
                        if item.result is not None:
                            stream.write((json.dumps({**entry, **item.result}, ensure_ascii=False,
                                                     allow_nan=False) + "\n").encode())
                        if item.error:
                            failures.append({**entry, "message": item.error})
                archive.writestr("index.json", json.dumps(index, ensure_ascii=False))
                archive.writestr("failures.json", json.dumps(failures, ensure_ascii=False))
            temporary.replace(directory / "result.zip")
            job.archive_ready = True
            job.status = "completed" if job.failed < job.total else "failed"
            job.expires_at = now() + RETENTION

    def result_response(self, job):
        if not job.archive_ready or not job.expires_at or job.expires_at <= now():
            raise HTTPException(409, "结果尚未就绪或已过期")
        try:
            stream = (self.job_dir(job.id) / "result.zip").open("rb")
        except FileNotFoundError:
            raise HTTPException(409, "结果文件不可用") from None

        def chunks():
            with stream:
                yield from iter(lambda: stream.read(1024 * 1024), b"")

        return StreamingResponse(chunks(), media_type="application/zip",
                                 headers={"Content-Disposition": f'attachment; filename="inference-{job.id}.zip"',
                                          "Cache-Control": "no-store"}, background=BackgroundTask(stream.close))

    def cleanup(self):
        with self.svc.session.begin() as db:
            expired = list(db.scalars(select(InferenceJob).where(
                InferenceJob.status.in_(("completed", "failed")), InferenceJob.expires_at <= now()).limit(100)))
            for job in expired:
                directory = self.job_dir(job.id)
                if directory.is_dir():
                    shutil.rmtree(directory)
                db.execute(update(InferenceItem).where(InferenceItem.job_id == job.id)
                           .values(result=None, error="", url=None, filename=""))
                job.status = "expired"
        jobs_dir = self.root / "jobs"
        if jobs_dir.is_dir():
            with self.svc.session() as db:
                for path in jobs_dir.iterdir():
                    try:
                        cutoff = (now() - RETENTION).replace(tzinfo=timezone.utc).timestamp()
                        if (path.is_dir() and path.stat().st_mtime < cutoff and not db.get(InferenceJob, path.name)):
                            shutil.rmtree(path)
                    except FileNotFoundError:
                        pass
