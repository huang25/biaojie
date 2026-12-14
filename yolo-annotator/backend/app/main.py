from contextlib import asynccontextmanager
from datetime import datetime, timedelta
import hashlib
from html import escape
import os
from pathlib import Path, PurePosixPath
import secrets
import tempfile
from urllib.parse import urlsplit
import uuid

from fastapi import APIRouter, Depends, FastAPI, File, Form, HTTPException, Query, Request, Response, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.security import APIKeyCookie
from fastapi.staticfiles import StaticFiles
import fastapi_offline
from sqlalchemy import Integer, and_, cast, func, or_, select, update, delete
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import schemas as body
from .models import Category, DatasetImage, ImportItem, Job, LoginAttempt, LoginSession, Membership, PortalTaskRequest, Project, StorageConfig, StorageGrant, User, now
from .portal import ACTOR_PREFIX, HEADER as PORTAL_HEADER, install_portal_routes, scoped_user, update_activity
from .request_log import AnnotationRequestLog
from .security import hash_password, token_hash, verify_password
from .services import Services
from .storage import normalize
from .storage_registry import allowed_key
from .task_requests import TaskOperation, TaskRequestKey, claim_task_request, task_request, task_result
from .training import run_json
from .training_models import TrainingRun


COOKIE = "annotator_session"
cookie_auth = APIKeyCookie(name=COOKIE, auto_error=False)


def fields_json(item, keys):
    return {key: (value.isoformat() + "Z" if isinstance(value := getattr(item, key), datetime) else value)
            for key in keys}


def user_json(user):
    return fields_json(user, ("id", "username", "display_name", "is_admin"))


def category_json(category):
    return fields_json(category, ("id", "class_id", "name", "color", "archived"))


def image_json(image):
    result = fields_json(image, (
        "id", "project_id", "filename", "width", "height", "status", "version", "source", "created_at"))
    result["box_count"] = len(image.boxes)
    return result


def annotation_json(image):
    return fields_json(image, ("boxes", "version", "status", "empty_confirmed"))


def job_json(job):
    return fields_json(job, (
        "id", "project_id", "kind", "status", "total", "processed", "succeeded", "failed", "errors",
        "created_at", "finished_at", "expires_at"))


def create_app():
    @asynccontextmanager
    async def lifespan(application):
        application.state.services = Services()
        yield
        application.state.services.engine.dispose()

    application = FastAPI(title="内网 YOLO 标注平台", version="2.0.0", lifespan=lifespan,
                          docs_url=None, redoc_url=None, openapi_url="/api/openapi.json")
    application.add_middleware(AnnotationRequestLog)
    docs_assets = Path(fastapi_offline.__file__).parent / "static"
    application.mount("/api/docs-assets", StaticFiles(directory=docs_assets), name="docs-assets")

    @application.get("/api/docs", include_in_schema=False)
    @application.get("/docs", include_in_schema=False)
    def docs():
        return HTMLResponse(f"""<!doctype html>
<html><head><meta charset="utf-8"><title>{escape(application.title)}</title>
<link rel="stylesheet" href="/api/docs-assets/swagger-ui.css">
<link rel="icon" href="/api/docs-assets/favicon.png">
<link rel="alternate" type="application/json" href="/api/openapi.json">
</head><body><div id="swagger-ui"></div>
<script src="/api/docs-assets/swagger-ui-bundle.js"></script>
<script src="/api/docs-init.js"></script></body></html>""")

    @application.get("/api/docs-init.js", include_in_schema=False)
    def docs_init():
        return Response("""window.ui = SwaggerUIBundle({
  url: "/api/openapi.json",
  dom_id: "#swagger-ui",
  layout: "BaseLayout",
  deepLinking: true,
  showExtensions: true,
  showCommonExtensions: true,
  validatorUrl: null,
  presets: [SwaggerUIBundle.presets.apis]
});""", media_type="application/javascript")

    @application.get("/openapi.json", include_in_schema=False)
    def old_schema():
        return JSONResponse(application.openapi())

    api = APIRouter(prefix="/api")

    @application.exception_handler(RequestValidationError)
    async def validation_error(_, exc):
        errors = exc.errors()
        message = "；".join(f"{'.'.join(str(p) for p in e['loc'][1:])}: {e['msg']}" for e in errors[:5])
        return JSONResponse(status_code=422, content={"detail": message})

    @application.middleware("http")
    async def security_middleware(request, call_next):
        if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
            origin = request.headers.get("origin")
            service = getattr(request.app.state, "services", None)
            configured = service.settings.public_origin if service else ""
            if origin:
                same_host = urlsplit(origin).netloc == request.headers.get("host")
                if not same_host and origin.rstrip("/") != configured:
                    return JSONResponse(status_code=403, content={"detail": "跨站请求已拒绝"})
            elif request.headers.get("sec-fetch-site") == "cross-site":
                return JSONResponse(status_code=403, content={"detail": "跨站请求已拒绝"})
            length = request.headers.get("content-length", "0")
            if not length.isascii() or not length.isdecimal() or len(length) > 20:
                return JSONResponse(status_code=400, content={"detail": "无效的请求长度"})
            if int(length) > 210 * 1024 * 1024:
                return JSONResponse(status_code=413, content={"detail": "单次上传请控制在 200MB 以内"})
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "same-origin"
        if request.url.path.startswith("/api/"):
            response.headers.setdefault("Cache-Control", "no-store")
        return response

    def service(request: Request):
        return request.app.state.services

    def database(svc: Services = Depends(service)):
        with svc.session() as db:
            yield db

    def current_user(request: Request, token: str | None = Depends(cookie_auth), db: Session = Depends(database),
                     svc: Services = Depends(service)):
        if PORTAL_HEADER in request.headers:
            return scoped_user(request, svc.settings, db)
        session = db.get(LoginSession, token_hash(token)) if token else None
        if not session or session.expires_at <= now():
            raise HTTPException(401, "请先登录")
        user = db.get(User, session.user_id)
        if not user or user.username.startswith(ACTOR_PREFIX):
            raise HTTPException(401, "登录状态已失效")
        return user

    def get_project(db, user, pid, manage=False):
        project = db.get(Project, pid)
        if not project:
            raise HTTPException(404, "项目不存在")
        managed = project.portal_storage_prefix is not None
        portal = getattr(user, "portal", None)
        if managed or portal:
            if not (managed and portal and portal.project == pid):
                raise HTTPException(404, "项目不存在")
            if manage and not portal.write:
                raise HTTPException(403, "当前身份只能查看项目")
            return project
        owner = user.is_admin or project.owner_id == user.id
        member = db.get(Membership, (pid, user.id))
        if (manage and not owner) or (not owner and not member):
            raise HTTPException(403, "没有访问权限")
        return project

    def get_image(db, user, iid, manage=False):
        image = db.get(DatasetImage, iid)
        if not image:
            raise HTTPException(404, "图片不存在")
        get_project(db, user, image.project_id, manage)
        return image

    def get_job(db, user, jid):
        job = db.get(Job, jid)
        if not job:
            raise HTTPException(404, "任务不存在")
        get_project(db, user, job.project_id)
        return job

    def project_json(db, project):
        result = fields_json(project, ("id", "name", "description", "owner_id", "default_storage_id", "created_at"))
        counts = dict(db.execute(select(DatasetImage.status, func.count()).where(
            DatasetImage.project_id == project.id).group_by(DatasetImage.status)).all())
        result.update(total=sum(counts.values()), pending=counts.get("pending", 0),
                      draft=counts.get("draft", 0), completed=counts.get("completed", 0))
        return result

    def member_json(user, role):
        return {"user_id": user.id, "username": user.username, "display_name": user.display_name, "role": role}

    def commit_job(db, job, receipt):
        jid = job.id
        if receipt is not None:
            receipt.result_ids = [jid]
        db.commit()
        return jid

    def dispatch_job(db, svc, jid):
        svc.dispatch(jid)
        db.expire_all()
        return job_json(db.get(Job, jid))

    def dispatch_result(db, svc, job, receipt=None):
        return dispatch_job(db, svc, commit_job(db, job, receipt))

    @api.get("/projects/{pid}/task-requests/{operation}/{request_id}", tags=["任务"])
    def task_status(pid: int, operation: TaskOperation, request_id: uuid.UUID,
                    db: Session = Depends(database), user: User = Depends(current_user)):
        get_project(db, user, pid)
        portal = getattr(user, "portal", None)
        receipt = db.get(PortalTaskRequest, (pid, portal.actor, operation, str(request_id))) if portal else None
        if receipt is None:
            raise HTTPException(404, "暂未找到该提交的任务")
        if operation == "training":
            return {"items": task_result(db, receipt, TrainingRun, run_json)}
        if operation == "training-retry":
            return task_result(db, receipt, TrainingRun, run_json)[0]
        return task_result(db, receipt, Job, job_json)[0]

    @api.get("/health", tags=["系统"])
    def health(svc: Services = Depends(service)):
        with svc.engine.connect() as connection:
            connection.execute(select(1))
        return {"status": "ok", "storage_backend": svc.settings.storage_backend, "task_mode": svc.settings.task_mode}

    @api.post("/auth/login", tags=["认证"], response_model=body.UserOutput)
    def login(data: body.Login, response: Response, request: Request,
              db: Session = Depends(database), svc: Services = Depends(service)):
        host = request.client.host if request.client else ""
        attempt_key = token_hash(host + ":" + data.username.casefold())
        attempt = db.get(LoginAttempt, attempt_key)
        if attempt and attempt.expires_at > now() and attempt.count >= 10:
            raise HTTPException(429, "尝试次数过多，请 10 分钟后重试")
        user = db.scalar(select(User).where(User.username == data.username))
        if not user or user.username.startswith(ACTOR_PREFIX) or not verify_password(data.password, user.password_hash):
            # Verify a real hash even for unknown names to reduce timing leakage.
            if not user:
                verify_password(data.password, hash_password("unused-dummy-password"))
            if not attempt:
                attempt = LoginAttempt(id=attempt_key, count=0, expires_at=now() + timedelta(minutes=10))
                db.add(attempt)
            if attempt.expires_at <= now():
                attempt.count = 0
                attempt.expires_at = now() + timedelta(minutes=10)
            attempt.count += 1
            db.commit()
            raise HTTPException(401, "用户名或密码错误")
        db.execute(delete(LoginAttempt).where(LoginAttempt.id == attempt_key))
        previous = request.cookies.get(COOKIE)
        if previous:
            db.execute(delete(LoginSession).where(LoginSession.id == token_hash(previous)))
        token = secrets.token_urlsafe(32)
        ttl = svc.settings.session_ttl_hours * 3600
        db.add(LoginSession(id=token_hash(token), user_id=user.id, expires_at=now() + timedelta(seconds=ttl)))
        db.commit()
        response.set_cookie(COOKIE, token, httponly=True, secure=svc.settings.cookie_secure,
                            samesite="lax", max_age=ttl, path="/")
        return user_json(user)

    @api.post("/auth/logout", tags=["认证"])
    def logout(request: Request, response: Response, db: Session = Depends(database)):
        token = request.cookies.get(COOKIE)
        if token:
            db.execute(delete(LoginSession).where(LoginSession.id == token_hash(token)))
            db.commit()
        response.delete_cookie(COOKIE, path="/")
        return {"ok": True}

    @api.get("/auth/me", tags=["认证"], response_model=body.UserOutput)
    def me(user: User = Depends(current_user)):
        return user_json(user)

    @api.get("/users", tags=["用户"], response_model=list[body.UserOutput])
    def users(db: Session = Depends(database), user: User = Depends(current_user)):
        if not user.is_admin and not db.scalar(select(Project.id).where(Project.owner_id == user.id).limit(1)):
            raise HTTPException(403, "仅项目负责人可查询用户")
        return [user_json(item) for item in db.scalars(select(User).where(
            ~User.username.startswith(ACTOR_PREFIX)).order_by(User.username))]

    @api.post("/users", tags=["用户"], response_model=body.UserOutput)
    def create_user(data: body.NewUser, db: Session = Depends(database), user: User = Depends(current_user)):
        if not user.is_admin:
            raise HTTPException(403, "仅管理员可创建用户")
        if data.username.startswith(ACTOR_PREFIX):
            raise HTTPException(422, "用户名使用了保留前缀")
        created = User(username=data.username, display_name=data.display_name,
                       is_admin=data.is_admin, password_hash=hash_password(data.password))
        db.add(created)
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            raise HTTPException(409, "用户名已存在")
        return user_json(created)

    @api.get("/projects", tags=["项目"], response_model=list[body.ProjectOutput])
    def projects(db: Session = Depends(database), user: User = Depends(current_user)):
        statement = select(Project).where(Project.portal_storage_prefix.is_(None)).order_by(
            Project.created_at.desc(), Project.id.desc())
        if not user.is_admin:
            statement = statement.where(or_(
                Project.owner_id == user.id,
                Project.id.in_(select(Membership.project_id).where(Membership.user_id == user.id))))
        return [project_json(db, item) for item in db.scalars(statement)]

    @api.post("/projects", tags=["项目"], response_model=body.ProjectOutput)
    def create_project(data: body.NewProject, db: Session = Depends(database), user: User = Depends(current_user),
                       svc: Services = Depends(service)):
        project = Project(**data.model_dump(), owner_id=user.id, default_storage_id=svc.legacy_storage_id)
        db.add(project)
        db.flush()
        db.add(StorageGrant(storage_id=svc.legacy_storage_id, project_id=project.id))
        db.commit()
        return project_json(db, project)

    @api.get("/projects/{pid}", tags=["项目"], response_model=body.ProjectOutput)
    def project_detail(pid: int, db: Session = Depends(database), user: User = Depends(current_user)):
        return project_json(db, get_project(db, user, pid))

    @api.get("/projects/{pid}/members", tags=["成员"], response_model=list[body.MemberOutput])
    def members(pid: int, db: Session = Depends(database), user: User = Depends(current_user)):
        project = get_project(db, user, pid)
        owner = db.get(User, project.owner_id)
        result = [member_json(owner, "owner")]
        for member in db.scalars(select(User).join(Membership).where(
                Membership.project_id == pid).order_by(User.username)):
            if member.id != owner.id:
                result.append(member_json(member, "member"))
        return result

    @api.post("/projects/{pid}/members", tags=["成员"], response_model=body.MemberOutput)
    def add_member(pid: int, data: body.NewMember, db: Session = Depends(database), user: User = Depends(current_user)):
        project = get_project(db, user, pid, manage=True)
        member = db.get(User, data.user_id)
        if not member or member.username.startswith(ACTOR_PREFIX):
            raise HTTPException(404, "用户不存在")
        if member.id == project.owner_id:
            return member_json(member, "owner")
        if not db.get(Membership, (pid, member.id)):
            db.add(Membership(project_id=pid, user_id=member.id))
            try:
                db.commit()
            except IntegrityError:
                db.rollback()
        return member_json(member, "member")

    @api.delete("/projects/{pid}/members/{uid}", tags=["成员"])
    def remove_member(pid: int, uid: int, db: Session = Depends(database), user: User = Depends(current_user)):
        project = get_project(db, user, pid, manage=True)
        if uid == project.owner_id:
            raise HTTPException(409, "不能移除项目负责人")
        db.execute(delete(Membership).where(Membership.project_id == pid, Membership.user_id == uid))
        db.execute(update(DatasetImage).where(
            DatasetImage.project_id == pid, DatasetImage.lease_user_id == uid).values(
            lease_token=None, lease_user_id=None, lease_expires_at=None))
        db.commit()
        return {"ok": True}

    @api.get("/projects/{pid}/classes", tags=["类别"], response_model=list[body.CategoryOutput])
    def classes(pid: int, db: Session = Depends(database), user: User = Depends(current_user)):
        get_project(db, user, pid)
        return [category_json(item) for item in db.scalars(select(Category).where(
            Category.project_id == pid).order_by(Category.class_id))]

    @api.post("/projects/{pid}/classes", tags=["类别"], response_model=body.CategoryOutput)
    def create_class(pid: int, data: body.NewCategory, db: Session = Depends(database), user: User = Depends(current_user)):
        get_project(db, user, pid, manage=True)
        # Allocate from a monotonic database counter, including deleted/archived categories.
        class_id = db.execute(update(Project).where(Project.id == pid).values(
            next_class_id=Project.next_class_id + 1).returning(Project.next_class_id)).scalar_one() - 1
        category = Category(project_id=pid, class_id=class_id, **data.model_dump())
        db.add(category)
        update_activity(db, pid)
        db.commit()
        return category_json(category)

    def category_by_id(db, pid, cid):
        category = db.get(Category, cid)
        if not category or category.project_id != pid:
            raise HTTPException(404, "类别不存在")
        return category

    @api.patch("/projects/{pid}/classes/{cid}", tags=["类别"], response_model=body.CategoryOutput)
    def edit_class(pid: int, cid: int, data: body.EditCategory,
                   db: Session = Depends(database), user: User = Depends(current_user)):
        get_project(db, user, pid, manage=True)
        db.scalar(select(Project).where(Project.id == pid).with_for_update())
        category = category_by_id(db, pid, cid)
        for key, value in data.model_dump(exclude_none=True).items():
            setattr(category, key, value)
        update_activity(db, pid)
        db.commit()
        return category_json(category)

    @api.delete("/projects/{pid}/classes/{cid}", tags=["类别"])
    def delete_class(pid: int, cid: int, db: Session = Depends(database), user: User = Depends(current_user)):
        get_project(db, user, pid, manage=True)
        db.scalar(select(Project).where(Project.id == pid).with_for_update())
        category = category_by_id(db, pid, cid)
        for boxes in db.scalars(select(DatasetImage.boxes).where(DatasetImage.project_id == pid)):
            if any(box["class_id"] == category.class_id for box in boxes):
                raise HTTPException(409, "类别已被标注引用，请使用归档")
        category.archived = True
        db.commit()
        return {"ok": True}

    @api.get("/projects/{pid}/images", tags=["图片"], response_model=body.ImagePageOutput)
    def images(pid: int, page: int = Query(1, ge=1), per_page: int = Query(40, ge=1, le=100),
               status: str = Query("all", pattern="^(all|pending|draft|completed|invalid)$"),
               q: str = Query("", max_length=255),
               source: str = Query("all", pattern="^(all|upload|cloud)$"),
               class_id: int | None = Query(None, ge=0),
               db: Session = Depends(database), user: User = Depends(current_user)):
        get_project(db, user, pid)
        criteria = [DatasetImage.project_id == pid]
        if status != "all":
            criteria.append(DatasetImage.status == status)
        if source != "all":
            criteria.append(DatasetImage.source == source)
        if class_id is not None:
            if db.bind.dialect.name == "postgresql":
                boxes = func.jsonb_array_elements(cast(DatasetImage.boxes, JSONB)).table_valued("value")
                matching = cast(boxes.c.value.op("->>")("class_id"), Integer) == class_id
            else:
                boxes = func.json_each(DatasetImage.boxes).table_valued("value")
                matching = func.json_extract(boxes.c.value, "$.class_id") == class_id
            criteria.append(select(1).select_from(boxes).where(matching).correlate(DatasetImage).exists())
        if q:
            escaped = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            criteria.append(DatasetImage.filename.ilike(f"%{escaped}%", escape="\\"))
        total = db.scalar(select(func.count()).select_from(DatasetImage).where(*criteria))
        values = db.scalars(select(DatasetImage).where(*criteria).order_by(
            DatasetImage.id).offset((page - 1) * per_page).limit(per_page))
        return {"items": [image_json(item) for item in values], "total": total, "page": page, "per_page": per_page}

    @api.post("/projects/{pid}/imports/upload", tags=["导入"], response_model=body.JobOutput)
    def upload(pid: int, files: list[UploadFile] = File(...), storage_id: int | None = Form(None),
               db: Session = Depends(database), user: User = Depends(current_user),
               svc: Services = Depends(service), request_key: TaskRequestKey = None):
        get_project(db, user, pid)
        if not files or len(files) > 200:
            raise HTTPException(422, "每次请选择 1 至 200 张图片")
        request = None
        if request_key is not None and getattr(user, "portal", None):
            parts = []
            for file in files:
                digest = hashlib.sha256()
                while chunk := file.file.read(1024 * 1024):
                    digest.update(chunk)
                file.file.seek(0)
                parts.append((file.filename, digest.hexdigest()))
            request = task_request(user, pid, "upload", request_key, {"files": parts, "storage_id": storage_id})
        receipt, fresh = claim_task_request(db, request)
        if not fresh:
            return task_result(db, receipt, Job, job_json)[0]
        config = svc.resolve_storage(db, pid, storage_id)
        job = Job(project_id=pid, kind="upload", storage_id=config.id)
        db.add(job)
        db.flush()
        staged = []
        try:
            for file in files:
                filename = PurePosixPath((file.filename or "image").replace("\\", "/")).name[:255]
                descriptor, path = tempfile.mkstemp(prefix="upload-", dir=svc.settings.staging_root)
                staged.append(path)
                size, error = 0, ""
                with os.fdopen(descriptor, "wb") as output:
                    while chunk := file.file.read(1024 * 1024):
                        size += len(chunk)
                        if size > svc.settings.max_upload_bytes:
                            error = "图片超过 50MB 限制"
                            break
                        output.write(chunk)
                file.file.close()
                if error:
                    Path(path).unlink(missing_ok=True)
                key_prefix = config.allowed_prefix
                if key_prefix and not key_prefix.endswith("/"):
                    key_prefix += "/"
                db.add(ImportItem(job_id=job.id, filename=filename, storage_id=config.id,
                                  storage_key=f"{key_prefix}uploads/{pid}/{uuid.uuid4().hex}",
                                  staging_path=path, status="failed" if error else "pending", error=error))
            svc.recount(db, job)
            job_id = commit_job(db, job, receipt)
        except Exception:
            db.rollback()
            for path in staged:
                Path(path).unlink(missing_ok=True)
            raise
        return dispatch_job(db, svc, job_id)

    @api.post("/projects/{pid}/imports/cloud", tags=["导入"], response_model=body.JobOutput)
    def cloud_import(pid: int, data: body.CloudImport, db: Session = Depends(database),
                     user: User = Depends(current_user), svc: Services = Depends(service),
                     request_key: TaskRequestKey = None):
        get_project(db, user, pid)
        receipt, fresh = claim_task_request(db, task_request(user, pid, "cloud", request_key, data.model_dump()))
        if not fresh:
            return task_result(db, receipt, Job, job_json)[0]
        config = svc.resolve_storage(db, pid, data.storage_id)
        if not allowed_key(config, data.prefix):
            raise HTTPException(403, "前缀不在允许的数据目录内")
        job = Job(project_id=pid, kind="cloud", storage_id=config.id, payload={"prefix": data.prefix})
        db.add(job)
        db.flush()
        return dispatch_result(db, svc, job, receipt)

    @api.get("/images/{iid}/preview", tags=["图片"])
    def preview(iid: int, request: Request, thumbnail: bool = False, db: Session = Depends(database),
                user: User = Depends(current_user), svc: Services = Depends(service)):
        image = get_image(db, user, iid)
        data = svc.read_image(db, image, thumbnail)
        etag = '"' + hashlib.sha256(data).hexdigest() + '"'
        headers = {"ETag": etag, "Cache-Control": "private, no-cache"}
        if request.headers.get("if-none-match") == etag:
            return Response(status_code=304, headers=headers)
        return Response(content=data, media_type="image/jpeg", headers=headers)

    @api.get("/images/{iid}", tags=["图片"], response_model=body.ImageOutput)
    def image_detail(iid: int, db: Session = Depends(database), user: User = Depends(current_user)):
        return image_json(get_image(db, user, iid))

    @api.post("/images/{iid}/refresh", tags=["图片"], response_model=body.ImageOutput)
    def refresh(iid: int, db: Session = Depends(database), user: User = Depends(current_user),
                svc: Services = Depends(service)):
        image = get_image(db, user, iid, manage=True)
        if image.source != "cloud":
            raise HTTPException(422, "仅云端图片可重新导入")
        db.scalar(select(DatasetImage).where(DatasetImage.id == iid).with_for_update())
        try:
            storage = svc.storage_for(image.storage_id)
            head = storage.head(image.storage_key)
            data = storage.read(image.storage_key, head["etag"], head["version"])
            _, dimensions = normalize(data)
        except Exception:
            raise HTTPException(422, "当前云端对象无效，现有标注未修改")
        if head["etag"] != image.etag or head["version"] != image.object_version:
            image.etag, image.object_version = head["etag"], head["version"]
            image.width, image.height = dimensions
            image.boxes = []
            image.empty_confirmed = False
            image.status = "pending"
            image.version += 1
            image.lease_token = image.lease_user_id = image.lease_expires_at = None
        elif image.status == "invalid":
            image.status = "completed" if image.boxes or image.empty_confirmed else "pending"
        db.commit()
        return image_json(image)

    @api.get("/images/{iid}/annotations", tags=["标注"], response_model=body.AnnotationOutput)
    def annotations(iid: int, db: Session = Depends(database), user: User = Depends(current_user)):
        return annotation_json(get_image(db, user, iid))

    @api.post("/images/{iid}/lease", tags=["标注"], response_model=body.LeaseOutput)
    def acquire_lease(iid: int, data: body.LeaseRequest, db: Session = Depends(database),
                      user: User = Depends(current_user), svc: Services = Depends(service)):
        image = get_image(db, user, iid)
        svc.current_object(db, image)
        token = data.token or secrets.token_urlsafe(32)
        expiry = now() + timedelta(seconds=90)
        available = or_(DatasetImage.lease_token.is_(None), DatasetImage.lease_expires_at <= now())
        if data.token:
            available = or_(available, and_(DatasetImage.lease_token == data.token, DatasetImage.lease_user_id == user.id))
        changed = db.execute(update(DatasetImage).where(
            DatasetImage.id == iid, available).values(
            lease_token=token, lease_user_id=user.id, lease_expires_at=expiry)).rowcount
        if not changed:
            db.rollback()
            db.refresh(image)
            holder = db.get(User, image.lease_user_id)
            raise HTTPException(409, f"{holder.display_name or holder.username if holder else '其他用户'} 正在标注此图片")
        db.commit()
        return {"token": token, "expires_at": expiry.isoformat() + "Z", "username": user.username}

    @api.delete("/images/{iid}/lease", tags=["标注"])
    def release_lease(iid: int, data: body.ReleaseLease, db: Session = Depends(database), user: User = Depends(current_user)):
        get_image(db, user, iid)
        changed = db.execute(update(DatasetImage).where(
            DatasetImage.id == iid, DatasetImage.lease_token == data.token, DatasetImage.lease_user_id == user.id).values(
            lease_token=None, lease_user_id=None, lease_expires_at=None)).rowcount
        db.commit()
        if not changed:
            raise HTTPException(409, "标注锁已失效")
        return {"ok": True}

    @api.put("/images/{iid}/annotations", tags=["标注"], response_model=body.AnnotationOutput)
    def save(iid: int, data: body.SaveAnnotation, db: Session = Depends(database),
             user: User = Depends(current_user), svc: Services = Depends(service)):
        image = get_image(db, user, iid)
        svc.current_object(db, image)
        if data.status == "completed" and not data.boxes and not data.empty_confirmed:
            raise HTTPException(422, "无目标图片需要确认后才能完成")
        categories = {item.class_id: item for item in db.scalars(select(Category).where(Category.project_id == image.project_id))}
        previous_ids = {(box["id"], box["class_id"]) for box in image.boxes}
        ids = set()
        for box in data.boxes:
            category = categories.get(box.class_id)
            if box.id in ids:
                raise HTTPException(422, "标注框 ID 重复")
            ids.add(box.id)
            if not category or (category.archived and (box.id, box.class_id) not in previous_ids):
                raise HTTPException(422, "类别不存在或已归档")
            if box.x + box.width > image.width + 1e-6 or box.y + box.height > image.height + 1e-6:
                raise HTTPException(422, "标注框超出图片范围")
        changed = db.execute(update(DatasetImage).where(
            DatasetImage.id == iid, DatasetImage.version == data.version,
            DatasetImage.lease_token == data.lease_token, DatasetImage.lease_user_id == user.id,
            DatasetImage.lease_expires_at > now(), DatasetImage.status != "invalid").values(
            boxes=[box.model_dump() for box in data.boxes], status=data.status,
            empty_confirmed=data.empty_confirmed if not data.boxes else False,
            version=DatasetImage.version + 1)).rowcount
        if not changed:
            db.rollback()
            raise HTTPException(409, "标注锁或版本已变化，请重新载入后重试")
        update_activity(db, image.project_id)
        db.commit()
        db.refresh(image)
        return annotation_json(image)

    @api.get("/projects/{pid}/jobs", tags=["任务"], response_model=list[body.JobOutput])
    def jobs(pid: int, db: Session = Depends(database), user: User = Depends(current_user)):
        get_project(db, user, pid)
        return [job_json(job) for job in db.scalars(select(Job).where(
            Job.project_id == pid).order_by(Job.id.desc()).limit(30))]

    @api.post("/projects/{pid}/exports", tags=["导出"], response_model=body.JobOutput)
    def export(pid: int, data: body.Export, db: Session = Depends(database),
               user: User = Depends(current_user), svc: Services = Depends(service),
               request_key: TaskRequestKey = None):
        get_project(db, user, pid)
        receipt, fresh = claim_task_request(db, task_request(user, pid, "export", request_key, data.model_dump()))
        if not fresh:
            return task_result(db, receipt, Job, job_json)[0]
        db.scalar(select(Project).where(Project.id == pid).with_for_update())
        images = db.scalars(select(DatasetImage).where(
            DatasetImage.project_id == pid, DatasetImage.status == "completed").order_by(DatasetImage.id).with_for_update()).all()
        if not images:
            raise HTTPException(422, "没有已完成标注的图片可供导出")
        snapshot_images = []
        for image in images:
            snapshot_images.append({key: getattr(image, key) for key in (
                "id", "storage_id", "storage_key", "etag", "object_version", "width", "height", "boxes", "version", "source")})
        categories = db.scalars(select(Category).where(Category.project_id == pid).order_by(Category.class_id)).all()
        snapshot = {**data.model_dump(), "images": snapshot_images,
                    "classes": [category_json(category) for category in categories]}
        job = Job(project_id=pid, kind="export", total=len(images), payload=snapshot)
        db.add(job)
        db.flush()
        return dispatch_result(db, svc, job, receipt)

    @api.post("/jobs/{jid}/retry", tags=["任务"], response_model=body.JobOutput)
    def retry(jid: int, db: Session = Depends(database), user: User = Depends(current_user),
              svc: Services = Depends(service)):
        job = get_job(db, user, jid)
        db.scalar(select(Job).where(Job.id == jid).with_for_update().execution_options(populate_existing=True))
        if job.status not in {"failed", "completed"} or (job.status == "completed" and not job.failed):
            raise HTTPException(409, "当前任务无需或不能重试")
        if job.kind == "export":
            job.processed = job.succeeded = job.failed = 0
        else:
            db.execute(update(ImportItem).where(ImportItem.job_id == jid, ImportItem.status == "failed").values(
                status="pending", error=""))
            svc.recount(db, job)
        job.status = "queued"
        job.errors = []
        job.updated_at = now()
        job.finished_at = None
        return dispatch_result(db, svc, job)

    @api.get("/jobs/{jid}/errors", tags=["任务"], response_model=body.JobErrorPageOutput)
    def job_errors(jid: int, page: int = Query(1, ge=1), per_page: int = Query(100, ge=1, le=200),
                   db: Session = Depends(database), user: User = Depends(current_user)):
        get_job(db, user, jid)
        criteria = (ImportItem.job_id == jid, ImportItem.status == "failed")
        total = db.scalar(select(func.count()).select_from(ImportItem).where(*criteria))
        values = db.execute(select(ImportItem.filename, ImportItem.error).where(*criteria).order_by(
            ImportItem.id).offset((page - 1) * per_page).limit(per_page))
        return {"items": [{"filename": filename, "message": error} for filename, error in values],
                "total": total, "page": page, "per_page": per_page}

    @api.get("/jobs/{jid}/download", tags=["导出"])
    def download(jid: int, db: Session = Depends(database), user: User = Depends(current_user),
                 svc: Services = Depends(service)):
        job = get_job(db, user, jid)
        if job.kind != "export" or job.status != "completed" or not job.expires_at or job.expires_at <= now():
            raise HTTPException(409, "导出文件尚未就绪或已过期")
        path = svc.export_dir / (job.result_key or "")
        if not path.is_file():
            raise HTTPException(409, "导出文件不可用，请重新导出")
        return FileResponse(path, media_type="application/zip", filename=f"dataset_{job.project_id}_{job.id}.zip")

    from .storage_api import install_storage_routes
    install_storage_routes(api, service, database, current_user, get_project)
    from .training_api import install_training_routes
    install_training_routes(api, service, database, current_user, get_project)
    from .inference_api import install_inference_routes
    install_inference_routes(api, service, database, current_user, get_project)
    install_portal_routes(api, service, database)
    application.include_router(api)
    return application


app = create_app()
