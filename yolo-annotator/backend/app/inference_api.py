import os
import secrets
import uuid

from fastapi import Depends, HTTPException, Query
from pydantic import Field
from sqlalchemy import func, select, text

from .inference import InferenceService, date_json, job_json, lock_project
from .inference_models import InferenceJob, InferenceKey, InferenceURLPolicy, ModelService, ModelVersion
from .inference_urls import normalize_policy
from .models import now
from .schemas import Input
from .security import token_hash


class NewKey(Input):
    name: str = Field(min_length=1, max_length=100)


class URLPolicy(Input):
    domains: list[str] = Field(max_length=200)
    cidrs: list[str] = Field(max_length=200)


def read_url_policy(db):
    policy = db.get(InferenceURLPolicy, 1)
    return dict(domains=policy.domains if policy else [], cidrs=policy.cidrs if policy else [])


def write_url_policy(db, data):
    try:
        domains, cidrs = normalize_policy(data.domains, data.cidrs)
    except (ValueError, UnicodeError):
        raise HTTPException(422, "域名或 CIDR 无效") from None
    if db.bind.dialect.name == "postgresql":
        db.execute(text("SELECT pg_advisory_xact_lock(706203262)"))
    db.merge(InferenceURLPolicy(id=1, domains=domains, cidrs=cidrs))
    db.commit()
    return dict(domains=domains, cidrs=cidrs)


def key_json(key):
    return dict(id=key.id, name=key.name, created_at=date_json(key.created_at), revoked_at=date_json(key.revoked_at))


def install_inference_routes(api, service, database, current_user, get_project):
    tag = ["模型服务"]

    @api.get("/projects/{pid}/model-versions", tags=tag)
    def versions(pid: int, db=Depends(database), user=Depends(current_user)):
        get_project(db, user, pid)
        state = db.get(ModelService, pid)
        models = db.scalars(select(ModelVersion).where(ModelVersion.project_id == pid).order_by(ModelVersion.id.desc()))
        return dict(project_id=pid, items=[dict(id=model.id, training_run_id=model.training_run_id, imgsz=model.imgsz,
                                classes=model.classes, sha256=model.artifact["sha256"],
                                created_at=date_json(model.created_at), activated_at=date_json(model.activated_at))
                           for model in models],
                    active_version_id=state.active_version_id if state else None,
                    pending_version_id=state.pending_version_id if state else None,
                    error=state.error if state else "", gateway_origin=os.getenv("INFERENCE_GATEWAY_ORIGIN", ""))

    @api.post("/projects/{pid}/model-versions/{version_id}/publish", status_code=202, tags=tag)
    def publish(pid: int, version_id: int, db=Depends(database), user=Depends(current_user)):
        get_project(db, user, pid, manage=True)
        lock_project(db, pid)
        version = db.get(ModelVersion, version_id)
        if not version or version.project_id != pid:
            raise HTTPException(404, "模型版本不存在")
        state = db.get(ModelService, pid)
        if not state:
            state = ModelService(project_id=pid)
            db.add(state)
        state.pending_version_id, state.request_id = version.id, uuid.uuid4().hex
        state.requested_at, state.error = now(), ""
        db.commit()
        return {"pending_version_id": version_id}

    @api.post("/projects/{pid}/model-service/disable", tags=tag)
    def disable(pid: int, db=Depends(database), user=Depends(current_user)):
        get_project(db, user, pid, manage=True)
        lock_project(db, pid)
        state = db.get(ModelService, pid)
        if state:
            state.active_version_id = state.pending_version_id = state.request_id = state.requested_at = None
            state.error = ""
        db.commit()
        return {"active_version_id": None}

    @api.get("/projects/{pid}/inference-keys", tags=tag)
    def keys(pid: int, db=Depends(database), user=Depends(current_user)):
        get_project(db, user, pid, manage=True)
        from .inference_models import PortalTrialKey
        return {"items": [key_json(key) for key in db.scalars(select(InferenceKey).where(
            InferenceKey.project_id == pid, ~InferenceKey.id.in_(select(PortalTrialKey.key_id)))
            .order_by(InferenceKey.id.desc()))]}

    @api.post("/projects/{pid}/inference-keys", tags=tag)
    def create_key(pid: int, data: NewKey, db=Depends(database), user=Depends(current_user)):
        get_project(db, user, pid, manage=True)
        secret = "yinf_" + secrets.token_urlsafe(32)
        key = InferenceKey(name=data.name, project_id=pid, digest=token_hash(secret))
        db.add(key)
        db.commit()
        return {**key_json(key), "key": secret}

    def mutable_key(db, user, pid, key_id):
        from .inference_models import PortalTrialKey
        get_project(db, user, pid, manage=True)
        lock_project(db, pid)
        key = db.get(InferenceKey, key_id)
        trial = db.get(PortalTrialKey, pid)
        if not key or key.project_id != pid or (trial and trial.key_id == key_id):
            raise HTTPException(404, "API Key 不存在")
        return key

    @api.post("/projects/{pid}/inference-keys/{key_id}/rotate", tags=tag)
    def rotate(pid: int, key_id: int, db=Depends(database), user=Depends(current_user)):
        key = mutable_key(db, user, pid, key_id)
        if key.revoked_at:
            raise HTTPException(409, "已撤销的 API Key 不可轮换")
        secret = "yinf_" + secrets.token_urlsafe(32)
        key.digest = token_hash(secret)
        db.commit()
        return {**key_json(key), "key": secret}

    @api.delete("/projects/{pid}/inference-keys/{key_id}", tags=tag)
    def revoke(pid: int, key_id: int, db=Depends(database), user=Depends(current_user)):
        key = mutable_key(db, user, pid, key_id)
        if not key.revoked_at:
            key.revoked_at = now()
        db.commit()
        return key_json(key)

    @api.get("/projects/{pid}/inference-jobs", tags=tag)
    def jobs(pid: int, page: int = Query(1, ge=1), db=Depends(database), user=Depends(current_user)):
        get_project(db, user, pid)
        condition = InferenceJob.project_id == pid
        count = db.scalar(select(func.count()).select_from(InferenceJob).where(condition))
        items = db.scalars(select(InferenceJob).where(condition).order_by(
            InferenceJob.created_at.desc(), InferenceJob.id.desc()).offset(20 * (page - 1)).limit(20))
        return {"items": [job_json(db, job) for job in items], "total": count}

    def project_job(db, user, pid, job_id):
        get_project(db, user, pid)
        job = db.get(InferenceJob, job_id) if len(job_id) == 32 else None
        if not job or job.project_id != pid:
            raise HTTPException(404, "推理任务不存在")
        return job

    @api.get("/projects/{pid}/inference-jobs/{job_id}", tags=tag)
    def detail(pid: int, job_id: str, db=Depends(database), user=Depends(current_user)):
        return job_json(db, project_job(db, user, pid, job_id), detail=True)

    @api.get("/projects/{pid}/inference-jobs/{job_id}/result", tags=tag)
    def result(pid: int, job_id: str, db=Depends(database), user=Depends(current_user), svc=Depends(service)):
        return InferenceService(svc).result_response(project_job(db, user, pid, job_id))

    @api.get("/inference-url-policy", tags=tag)
    def url_policy(db=Depends(database), user=Depends(current_user)):
        if not user.is_admin:
            raise HTTPException(403, "仅管理员可查看 URL 白名单")
        return read_url_policy(db)

    @api.put("/inference-url-policy", tags=tag)
    def save_url_policy(data: URLPolicy, db=Depends(database), user=Depends(current_user)):
        if not user.is_admin:
            raise HTTPException(403, "仅管理员可修改 URL 白名单")
        return write_url_policy(db, data)
