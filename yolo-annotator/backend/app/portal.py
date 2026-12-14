import base64
from dataclasses import dataclass
from datetime import datetime
import hashlib
import hmac
import json
import re
import time
import uuid

from fastapi import Depends, HTTPException, Request
from pydantic import BaseModel, Field, PositiveInt
from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from . import schemas
from .inference_api import URLPolicy, read_url_policy, write_url_policy
from .inference_models import InferenceKey, ModelService, ModelVersion, PortalTrialKey
from .models import (Category, DatasetImage, Job, PortalStorageProfile,
                     Project, StorageConfig, StorageGrant, User, now)
from .storage_registry import validate_identity
from .training import runtime_status
from .training_models import TrainingRun
from .security import token_hash


HEADER = "X-Annotation-Assertion"
ACTOR_PREFIX = "portal:"
INTERNAL = "/internal/annotation"
_IDENTIFIER = re.compile(r"[A-Za-z0-9_-]{1,80}")
_UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
_ACTIVE_RUNS = ("queued", "preparing", "running", "exporting")
_SCOPED_PATH = re.compile(
    r"/api/(?:projects/[1-9]\d*(?:/(?:classes|images|imports|jobs|exports|training-runs|model-versions"
    r"|model-service|inference-keys|inference-jobs|task-requests)(?:/[A-Za-z0-9_-]+)*)?"
    r"|images/[1-9]\d*(?:/(?:preview|refresh|annotations|lease))?"
    r"|jobs/[1-9]\d*/(?:retry|errors|download)"
    r"|training-runs/[1-9]\d*(?:/(?:metrics|logs|cancel|retry|retry-export|artifacts)(?:/[A-Za-z0-9_.-]+)?)?)"
)


@dataclass(frozen=True)
class PortalAssertion:
    enterprise: str | None
    actor: str
    display: str
    project: int | None
    write: bool
    body_digest: str | None


@dataclass(frozen=True)
class PortalUser:
    id: int
    username: str
    display_name: str
    portal: PortalAssertion
    is_admin: bool = False


def _decode(value):
    return base64.b64decode(value + "=" * (-len(value) % 4), altchars=b"-_", validate=True)


def assertion(request, settings):
    value = request.headers.get(HEADER, "")
    secret = settings.portal_signing_key
    if not secret or not value or len(value) > 4096:
        raise HTTPException(401, "内部服务认证失败")
    try:
        payload, signature = value.split(".")
        expected = hmac.digest(secret.encode(), payload.encode("ascii"), "sha256")
        if not hmac.compare_digest(expected, _decode(signature)):
            raise ValueError()
        claims = json.loads(_decode(payload))
        timestamp = int(time.time())
        if (claims["aud"] != "biaojie-annotation" or claims["method"] != request.method
                or claims["path"] != request.url.path or type(claims["exp"]) is not int
                or not timestamp <= claims["exp"] <= timestamp + 60
                or (claims["enterprise"] is not None and not _IDENTIFIER.fullmatch(claims["enterprise"]))
                or not _IDENTIFIER.fullmatch(claims["actor"])
                or type(claims["write"]) is not bool or not isinstance(claims["display"], str)
                or (claims["project"] is not None and
                    (type(claims["project"]) is not int or claims["project"] <= 0))):
            raise ValueError()
    except (ValueError, TypeError, KeyError, UnicodeError, AttributeError):
        raise HTTPException(401, "内部服务认证失败") from None
    digest = claims.get("body_sha256")
    if digest is not None and (not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest)):
        raise HTTPException(401, "内部服务认证失败")
    return PortalAssertion(claims["enterprise"], claims["actor"], claims["display"][:100],
                           claims["project"], claims["write"], digest)


def _insert(db, model):
    return (pg_insert if db.bind.dialect.name == "postgresql" else sqlite_insert)(model)


def portal_actor(db, claims):
    # Preserve local actor IDs for existing annotations and editing leases.
    identity = f"{claims.enterprise}/{claims.actor}" if claims.enterprise else f"personal:{claims.actor}"
    username = ACTOR_PREFIX + hashlib.sha256(identity.encode()).hexdigest()
    db.execute(_insert(db, User).values(username=username, display_name=claims.display,
               password_hash="portal", is_admin=False).on_conflict_do_nothing(index_elements=["username"]))
    record = db.scalar(select(User).where(User.username == username))
    if record.password_hash != "portal" or record.is_admin:
        raise HTTPException(409, "标注操作人记录冲突")
    if record.display_name != claims.display:
        record.display_name = claims.display
    return PortalUser(record.id, record.username, record.display_name, claims)


def scoped_user(request, settings, db):
    claims = assertion(request, settings)
    if claims.project is None or not _SCOPED_PATH.fullmatch(request.url.path):
        raise HTTPException(403, "内部服务请求范围无效")
    if request.method not in {"GET", "HEAD"} and not claims.write:
        raise HTTPException(403, "当前身份只能查看项目")
    if not portal_project(db, claims.project):
        raise HTTPException(404, "项目不存在")
    if claims.write:
        user = portal_actor(db, claims)
        db.commit()
        return user
    # Read-only requests never acquire a lease or create a user.
    return PortalUser(0, "", claims.display, claims)


def portal_project(db, project_id):
    project = db.get(Project, project_id)
    return project if project and project.portal_storage_prefix is not None else None


def update_activity(db, project_id):
    project = portal_project(db, project_id)
    if project:
        project.portal_updated_at = now()


class ProvisionProject(schemas.NewProject):
    id: str = Field(pattern=f"^{_UUID}$")
    storage: schemas.NewStorage | None = None
    categories: list[schemas.NewCategory] = Field(min_length=1, max_length=100)


class ProjectSummaries(BaseModel):
    project_ids: list[PositiveInt] = Field(min_length=1, max_length=100)


def _storage(db, storage_id):
    storage = db.get(StorageConfig, storage_id)
    if not storage or not storage.enabled or storage.is_legacy:
        raise HTTPException(503, "平台默认对象存储不可用")
    return storage


def storage_metadata(storage, prefix=None):
    return dict(id=storage.id, name=storage.name, bucket=storage.bucket, region=storage.region,
                enabled=storage.enabled, prefix=prefix)


def storage_root_prefix(storage):
    return f"{storage.allowed_prefix.rstrip('/') or 'biaojie'}/"


def lock_portal_write(db, key):
    if db.bind.dialect.name == "postgresql":
        lock = int.from_bytes(hashlib.sha256(key.encode()).digest()[:8], "big", signed=True)
        db.execute(text("SELECT pg_advisory_xact_lock(:lock)"), {"lock": lock})
    else:
        db.execute(text("BEGIN IMMEDIATE"))


def _format_date(value):
    return value.isoformat() + "Z" if isinstance(value, datetime) else None


def summaries(db, project_ids, detail=False):
    selected = select(Project.id).where(Project.id.in_(project_ids), Project.portal_storage_prefix.is_not(None))
    projects = db.execute(select(Project, ModelService).outerjoin(
        ModelService, ModelService.project_id == Project.id).where(Project.id.in_(selected))).all()
    image_counts = {}
    for pid, status, count in db.execute(select(DatasetImage.project_id, DatasetImage.status, func.count())
            .where(DatasetImage.project_id.in_(selected)).group_by(DatasetImage.project_id, DatasetImage.status)):
        image_counts.setdefault(pid, {})[status] = count
    training_counts = {}
    if not detail:
        active = set(db.scalars(select(TrainingRun.project_id).where(
            TrainingRun.project_id.in_(selected), TrainingRun.status.in_(_ACTIVE_RUNS)).distinct()))
    else:
        training_counts = dict(db.execute(select(TrainingRun.status, func.count()).where(
            TrainingRun.project_id.in_(selected)).group_by(TrainingRun.status)).all())
        active = set(project_ids) if any(status in training_counts for status in _ACTIVE_RUNS) else set()
    trained = set(db.scalars(select(ModelVersion.project_id).where(ModelVersion.project_id.in_(selected)).distinct()))
    latest = [dict(db.execute(select(model.project_id, func.max(column)).where(model.project_id.in_(selected))
                        .group_by(model.project_id)).all())
              for model, column in ((Job, Job.updated_at), (TrainingRun, TrainingRun.finished_at),
                                    (ModelVersion, ModelVersion.activated_at))]
    result = []
    for item, service in projects:
        counts = image_counts.get(item.id, {})
        total = sum(counts.values())
        active_version = service.active_version_id if service else None
        phase = ("deployed" if active_version is not None else "training" if item.id in active
                 else "annotating" if total > counts.get("invalid", 0) else "pending")
        updated = max([item.portal_updated_at or item.created_at] + [entry[item.id] for entry in latest if entry.get(item.id)])
        summary = dict(id=str(item.id), name=item.name, description=item.description, status=phase,
                       total=total, pending=counts.get("pending", 0), draft=counts.get("draft", 0),
                       completed=counts.get("completed", 0), invalid=counts.get("invalid", 0),
                       has_model=item.id in trained, active_version_id=active_version,
                       created_at=_format_date(item.created_at), updated_at=_format_date(updated))
        if detail:
            summary.update(has_training_runs=bool(training_counts),
                           has_completed_training="completed" in training_counts,
                           training_in_progress=item.id in active,
                           pending_version_id=service.pending_version_id if service else None)
        result.append(summary)
    return result


def provision_storage(db, svc, data):
    if not data.enabled:
        raise HTTPException(503, "平台对象存储未启用")
    validate_identity(data.endpoint, data.bucket, data.allowed_prefix)
    values = data.model_dump()
    values["allowed_prefix"] = storage_root_prefix(data)
    if len(values["allowed_prefix"]) + 128 > 850:
        raise HTTPException(422, "平台对象存储前缀过长")
    fingerprint = hmac.new(svc.settings.portal_signing_key.encode(),
                           json.dumps(values, sort_keys=True).encode(), "sha256").hexdigest()
    # SQLite already holds the creation transaction's write lock.
    if db.bind.dialect.name == "postgresql":
        lock_portal_write(db, "storage:" + fingerprint)
    profile = db.get(PortalStorageProfile, fingerprint)
    if profile is not None:
        return _storage(db, profile.storage_id)
    credentials = svc.credential_cipher.encrypt(values.pop("access_key"), values.pop("secret_key"))
    config = StorageConfig(**values, credentials_encrypted=credentials)
    db.add(config)
    db.flush()
    db.add(PortalStorageProfile(fingerprint=fingerprint, storage_id=config.id))
    return config


def _digest(payload):
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def install_portal_routes(api, service, database):
    async def internal(request: Request, svc=Depends(service)):
        claims = assertion(request, svc.settings)
        if ((request.method == "POST" and request.url.path in {
                "/api" + INTERNAL + "/projects", "/api" + INTERNAL + "/project-summaries"})
                or (request.method == "PUT" and request.url.path == "/api" + INTERNAL + "/url-policy")):
            if not claims.body_digest or not hmac.compare_digest(
                    claims.body_digest, hashlib.sha256(await request.body()).hexdigest()):
                raise HTTPException(401, "内部服务认证失败")
        return claims

    def scoped(db, claims, pid, write=False):
        project = portal_project(db, pid) if claims.project == pid else None
        if project is None:
            raise HTTPException(404, "项目不存在")
        if write and not claims.write:
            raise HTTPException(403, "当前身份只能查看项目")
        return project

    @api.get(INTERNAL + "/url-policy")
    def portal_url_policy(db=Depends(database), claims=Depends(internal)):
        if claims.project is not None or claims.write:
            raise HTTPException(403, "内部服务请求范围无效")
        return read_url_policy(db)

    @api.put(INTERNAL + "/url-policy")
    def save_portal_url_policy(data: URLPolicy, db=Depends(database), claims=Depends(internal)):
        if claims.project is not None or not claims.write:
            raise HTTPException(403, "内部服务请求范围无效")
        return write_url_policy(db, data)

    @api.post(INTERNAL + "/project-summaries")
    def project_summaries(data: ProjectSummaries, db=Depends(database), claims=Depends(internal)):
        if claims.project is not None or claims.write:
            raise HTTPException(403, "内部服务请求范围无效")
        return summaries(db, data.project_ids)

    @api.post(INTERNAL + "/projects")
    def provision(data: ProvisionProject, db=Depends(database), claims=Depends(internal), svc=Depends(service)):
        if claims.project is not None or not claims.write:
            raise HTTPException(403, "当前身份无法创建项目")
        lock_portal_write(db, data.id)
        payload = data.model_dump(exclude={"storage"})
        request_digest = _digest(payload)
        existing = db.scalar(select(Project).where(Project.portal_create_key == data.id))
        if existing:
            # The migrated digest used the original storage ID. Recompute it without the current config.
            old_digest = _digest({**payload, "storage_id": existing.default_storage_id})
            if existing.portal_create_digest not in {request_digest, old_digest}:
                raise HTTPException(409, "创建请求已使用，请重新发起")
            return {"project_id": existing.id}
        if data.storage is None:
            raise HTTPException(503, "平台默认对象存储不可用")
        names = {item.name.casefold() for item in data.categories}
        if len(names) != len(data.categories):
            raise HTTPException(422, "标注类别不能重名")
        storage = provision_storage(db, svc, data.storage)
        scope = claims.enterprise if claims.enterprise else f"personal/{claims.actor}"
        prefix = f"{storage_root_prefix(storage)}{scope}/{data.id}/"
        if len(prefix) > 850:
            raise HTTPException(503, "平台对象存储前缀过长")
        user = portal_actor(db, claims)
        project = Project(name=data.name, description=data.description, owner_id=user.id,
                          default_storage_id=storage.id, next_class_id=len(data.categories),
                          portal_storage_prefix=prefix, portal_create_key=data.id,
                          portal_create_digest=request_digest, portal_updated_at=now())
        db.add(project)
        db.flush()
        db.add(StorageGrant(project_id=project.id, storage_id=storage.id))
        db.add_all(Category(project_id=project.id, class_id=index, **category.model_dump())
                   for index, category in enumerate(data.categories))
        db.commit()
        return {"project_id": project.id}

    @api.get(INTERNAL + "/projects/{pid}")
    def detail(pid: int, db=Depends(database), claims=Depends(internal)):
        project = scoped(db, claims, pid)
        storage = db.get(StorageConfig, project.default_storage_id)
        return {**summaries(db, [pid], detail=True)[0], "storage": storage_metadata(storage, project.portal_storage_prefix)}

    @api.patch(INTERNAL + "/projects/{pid}")
    def change(pid: int, data: schemas.NewProject, db=Depends(database), claims=Depends(internal)):
        project = scoped(db, claims, pid, write=True)
        project.name, project.description = data.name, data.description
        update_activity(db, pid)
        db.commit()
        return {"ok": True}

    @api.get(INTERNAL + "/projects/{pid}/readiness")
    def readiness(pid: int, db=Depends(database), claims=Depends(internal), svc=Depends(service)):
        project = scoped(db, claims, pid)
        completed, empty = db.execute(select(func.count(), func.count().filter(DatasetImage.empty_confirmed))
            .where(DatasetImage.project_id == pid, DatasetImage.status == "completed")).one()
        categories = db.scalar(select(func.count()).select_from(Category).where(
            Category.project_id == pid, Category.archived.is_(False)))
        runtime = runtime_status(svc)
        storage = db.get(StorageConfig, project.default_storage_id)
        reason = (runtime["reason"] if not runtime["enabled"] else
                  "项目对象存储已停用" if not storage or not storage.enabled else
                  "至少需要两张已完成图片，且包含有效目标" if completed < 2 or completed == empty else "")
        return dict(categories=categories, completed=completed, empty=empty, runtime=runtime,
                    can_train=not reason, reason=reason)

    @api.post(INTERNAL + "/projects/{pid}/storage-test")
    def storage_test(pid: int, db=Depends(database), claims=Depends(internal), svc=Depends(service)):
        project = scoped(db, claims, pid, write=True)
        storage = _storage(db, project.default_storage_id)
        prefix = project.portal_storage_prefix
        key = prefix + ".annotation-probe-" + uuid.uuid4().hex
        db.rollback()
        store = svc.storage_for(storage.id)
        result = dict(list=False, write=False, read=False, cleanup=False)
        try:
            next(iter(store.list(prefix)), None)
            result["list"] = True
        except Exception:
            pass
        try:
            store.put(key, b"annotation-probe")
            result["write"] = True
            result["read"] = store.read(key) == b"annotation-probe"
        except Exception:
            pass
        finally:
            try:
                store.delete(key)
                result["cleanup"] = True
            except Exception:
                pass
        return result

    @api.post(INTERNAL + "/projects/{pid}/trial-key")
    def trial_key(pid: int, db=Depends(database), claims=Depends(internal), svc=Depends(service)):
        scoped(db, claims, pid, write=True)
        if db.bind.dialect.name == "sqlite":
            # The scope lookup only read data. Reopen with a write lock for provisioning.
            db.rollback()
            db.execute(text("BEGIN IMMEDIATE"))
        else:
            db.execute(select(Project.id).where(Project.id == pid).with_for_update())
        key_text = "yinf_" + hmac.new(svc.settings.portal_signing_key.encode(),
                                     f"biaojie-trial:{pid}".encode(), "sha256").hexdigest()
        digest = token_hash(key_text)
        record = db.get(PortalTrialKey, pid)
        if record:
            key = db.get(InferenceKey, record.key_id)
            if key.digest != digest:
                key.digest, key.revoked_at = digest, None
        else:
            key = InferenceKey(project_id=pid, name="门户在线试玩", digest=digest)
            db.add(key)
            db.flush()
            db.add(PortalTrialKey(project_id=pid, key_id=key.id))
        db.commit()
        return {"key": key_text}
