import uuid
from itertools import islice

from fastapi import Depends, HTTPException
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from . import schemas as body
from .models import Base, Job, PortalStorageProfile, Project, StorageConfig, StorageGrant, User
from .services import Services
from .storage_registry import safe_storage, validate_identity


def install_storage_routes(api, service, database, current_user, get_project):
    def admin(user):
        if not user.is_admin:
            raise HTTPException(403, "仅管理员可管理存储配置")

    def config_by_id(db, sid):
        config = db.scalar(select(StorageConfig).where(StorageConfig.id == sid).with_for_update())
        if config is None:
            raise HTTPException(404, "存储配置不存在")
        return config

    def require_manual_config(db, sid):
        if db.scalar(select(PortalStorageProfile.storage_id).where(PortalStorageProfile.storage_id == sid)):
            raise HTTPException(409, "平台托管的存储配置由 Door 管理")

    @api.get("/storage-configs", tags=["存储"])
    def configs(db: Session = Depends(database), user: User = Depends(current_user)):
        admin(user)
        configured_ids = select(PortalStorageProfile.storage_id)
        configs = db.scalars(select(StorageConfig).where(StorageConfig.id.not_in(configured_ids))
                             .order_by(StorageConfig.id))
        return [safe_storage(db, item) for item in configs]

    @api.post("/storage-configs", tags=["存储"])
    def create(data: body.NewStorage, db: Session = Depends(database),
               user: User = Depends(current_user), svc: Services = Depends(service)):
        admin(user)
        values = data.model_dump()
        validate_identity(data.endpoint, data.bucket, data.allowed_prefix)
        credentials = svc.credential_cipher.encrypt(values.pop("access_key"), values.pop("secret_key"))
        config = StorageConfig(**values, credentials_encrypted=credentials)
        db.add(config)
        db.commit()
        return safe_storage(db, config)

    @api.patch("/storage-configs/{sid}", tags=["存储"])
    def edit(sid: int, data: body.EditStorage, db: Session = Depends(database),
             user: User = Depends(current_user), svc: Services = Depends(service)):
        admin(user)
        config = config_by_id(db, sid)
        require_manual_config(db, sid)
        values = data.model_dump(exclude_none=True)
        changed_identity = any(key in values and values[key] != getattr(config, key)
                               for key in ("endpoint", "bucket", "region"))
        if changed_identity:
            referenced = config.is_legacy
            for table in Base.metadata.tables.values():
                if "storage_id" in table.c and db.scalar(select(table.c.storage_id).where(
                        table.c.storage_id == sid).limit(1)) is not None:
                    referenced = True
            for payload in db.scalars(select(Job.payload).where(Job.kind == "export")):
                referenced = referenced or any(image.get("storage_id") == sid for image in payload.get("images", []))
            if referenced:
                raise HTTPException(409, "存储已被引用，不能更改端点、桶或区域")
        validate_identity(values.get("endpoint", config.endpoint), values.get("bucket", config.bucket),
                          values.get("allowed_prefix", config.allowed_prefix))
        access, secret = values.pop("access_key", ""), values.pop("secret_key", "")
        if access or secret:
            previous = svc.credential_cipher.decrypt(config.credentials_encrypted)
            config.credentials_encrypted = svc.credential_cipher.encrypt(
                access or previous["access_key"], secret or previous["secret_key"])
        for key, value in values.items():
            setattr(config, key, value)
        db.commit()
        return safe_storage(db, config)

    @api.put("/storage-configs/{sid}/projects", tags=["存储"])
    def grants(sid: int, data: body.StorageProjects, db: Session = Depends(database),
               user: User = Depends(current_user)):
        admin(user)
        config = config_by_id(db, sid)
        require_manual_config(db, sid)
        project_ids = set(data.project_ids)
        portal_ids = select(Project.id).where(Project.portal_storage_prefix.is_not(None))
        found = set(db.scalars(select(Project.id).where(Project.id.in_(project_ids), ~Project.id.in_(portal_ids))))
        if found != project_ids:
            raise HTTPException(422, "项目不存在")
        db.execute(delete(StorageGrant).where(StorageGrant.storage_id == sid, ~StorageGrant.project_id.in_(portal_ids)))
        db.add_all(StorageGrant(storage_id=sid, project_id=pid) for pid in project_ids)
        db.commit()
        return safe_storage(db, config)

    @api.post("/storage-configs/{sid}/test", tags=["存储"])
    def test_connection(sid: int, db: Session = Depends(database),
                        user: User = Depends(current_user), svc: Services = Depends(service)):
        admin(user)
        config = config_by_id(db, sid)
        result = {name: {"ok": False, "detail": "未执行"} for name in ("list", "read", "write", "cleanup")}
        try:
            storage = svc.storage_for(sid)
        except Exception:
            return {name: {"ok": False, "detail": "无法初始化存储连接"} for name in result}
        probe = config.allowed_prefix + ".annotator-probe-" + uuid.uuid4().hex
        try:
            list(islice(iter(storage.list(config.allowed_prefix)), 1))
            result["list"] = {"ok": True, "detail": "列表权限正常"}
        except Exception:
            result["list"]["detail"] = "列表失败，请检查连接及权限"
        try:
            storage.put(probe, b"annotator-storage-probe")
            result["write"] = {"ok": True, "detail": "写入权限正常"}
            try:
                if storage.read(probe) != b"annotator-storage-probe":
                    raise ValueError("Probe mismatch")
                result["read"] = {"ok": True, "detail": "读取权限正常"}
            except Exception:
                result["read"]["detail"] = "读取失败，请检查权限"
        except Exception:
            result["write"]["detail"] = "写入失败，请检查连接及权限"
            result["read"]["detail"] = "写入失败，无法读取测试对象"
        finally:
            try:
                storage.delete(probe)
                result["cleanup"] = {"ok": True, "detail": "测试对象已清理"}
            except Exception:
                result["cleanup"]["detail"] = "清理失败，请检查删除权限"
        return result

    @api.get("/projects/{pid}/storages", tags=["存储"])
    def project_storages(pid: int, db: Session = Depends(database), user: User = Depends(current_user)):
        project = get_project(db, user, pid)
        configs = db.scalars(select(StorageConfig).join(StorageGrant).where(
            StorageGrant.project_id == pid, StorageConfig.enabled.is_(True)).order_by(StorageConfig.id))
        return {"items": [safe_storage(db, item) for item in configs],
                "default_storage_id": project.default_storage_id}

    @api.put("/projects/{pid}/default-storage", tags=["存储"])
    def set_default(pid: int, data: body.DefaultStorage, db: Session = Depends(database),
                    user: User = Depends(current_user), svc: Services = Depends(service)):
        project = get_project(db, user, pid, manage=True)
        project.default_storage_id = svc.resolve_storage(db, pid, data.storage_id).id
        db.commit()
        return {"default_storage_id": project.default_storage_id}
