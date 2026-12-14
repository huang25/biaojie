import json
from pathlib import PurePosixPath
from types import SimpleNamespace
from urllib.parse import urlsplit

from cryptography.fernet import Fernet, InvalidToken
from fastapi import HTTPException
from sqlalchemy import inspect, select

from .models import Base, Project, StorageConfig, StorageGrant
from .storage import S3Storage


_TEST_KEY = Fernet.generate_key()


class CredentialCipher:
    def __init__(self, settings):
        if settings.storage_master_key_file:
            from pathlib import Path
            key = Path(settings.storage_master_key_file).read_bytes().strip()
        elif settings.app_env == "test":
            key = _TEST_KEY
        else:
            raise ValueError("STORAGE_MASTER_KEY_FILE is required for encrypted storage credentials")
        try:
            self.fernet = Fernet(key)
        except (ValueError, TypeError) as exc:
            raise ValueError("Invalid STORAGE_MASTER_KEY_FILE; use a Fernet key") from exc

    def encrypt(self, access_key, secret_key):
        return self.fernet.encrypt(json.dumps({
            "access_key": access_key, "secret_key": secret_key,
        }).encode()).decode()

    def decrypt(self, value):
        try:
            return json.loads(self.fernet.decrypt(value.encode()))
        except (InvalidToken, ValueError) as exc:
            raise ValueError("Storage credentials cannot be decrypted with this master key") from exc


def validate_identity(endpoint, bucket, prefix):
    try:
        url = urlsplit(endpoint)
    except ValueError as exc:
        raise HTTPException(422, "存储端点必须是无凭证的 HTTP(S) 地址") from exc
    if url.scheme not in {"https", "http"} or not url.hostname or url.username or url.password or url.query or url.fragment:
        raise HTTPException(422, "存储端点必须是无凭证的 HTTP(S) 地址")
    if not bucket or "/" in bucket or "\\" in bucket:
        raise HTTPException(422, "存储桶名称无效")
    if prefix.startswith("/") or "\\" in prefix or ".." in PurePosixPath(prefix).parts:
        raise HTTPException(422, "存储前缀无效")


def allowed_key(config, key):
    return (bool(key) and not key.startswith("/") and "\\" not in key
            and ".." not in PurePosixPath(key).parts and key.startswith(config.allowed_prefix))


def safe_storage(db, config):
    return {**{key: getattr(config, key) for key in (
        "id", "name", "endpoint", "bucket", "region", "allowed_prefix", "enabled")},
        "project_ids": list(db.scalars(select(StorageGrant.project_id).where(
            StorageGrant.storage_id == config.id, ~StorageGrant.project_id.in_(select(Project.id).where(Project.portal_storage_prefix.is_not(None))))
            .order_by(StorageGrant.project_id)))}


def adapter_for(config, cipher):
    credentials = cipher.decrypt(config.credentials_encrypted)
    return S3Storage(SimpleNamespace(
        s3_endpoint=config.endpoint, s3_bucket=config.bucket, s3_region=config.region,
        s3_access_key=credentials["access_key"], s3_secret_key=credentials["secret_key"]))


def register_models():
    from . import inference_models, training_models  # noqa: F401


def ensure_current_schema(engine):
    schema = inspect(engine)
    for table, column in (("projects", "default_storage_id"), ("images", "storage_id"),
                          ("jobs", "storage_id"), ("import_items", "storage_id")):
        if schema.has_table(table) and column not in {item["name"] for item in schema.get_columns(table)}:
            raise ValueError("Legacy database schema detected; run python -m app.migrate before startup")
    register_models()
    Base.metadata.create_all(engine)


def legacy_config(db, settings, cipher):
    config = db.scalar(select(StorageConfig).where(StorageConfig.is_legacy.is_(True)))
    if config is None:
        validate_identity(settings.s3_endpoint or "http://local.invalid",
                          settings.s3_bucket or "local", settings.cloud_prefix)
        config = StorageConfig(
            name="Legacy storage", endpoint=settings.s3_endpoint or "http://local.invalid",
            bucket=settings.s3_bucket or "local", region=settings.s3_region,
            allowed_prefix=settings.cloud_prefix, is_legacy=True,
            credentials_encrypted=cipher.encrypt(settings.s3_access_key, settings.s3_secret_key))
        db.add(config)
        db.flush()
    return config
