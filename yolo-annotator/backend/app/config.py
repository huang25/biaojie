import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy.engine import URL


def database_url():
    explicit = os.getenv("DATABASE_URL", "")
    if explicit or not os.getenv("POSTGRES_HOST"):
        return explicit
    schema = os.getenv("POSTGRES_SCHEMA", "")
    if schema and not re.fullmatch(r"[a-z_][a-z0-9_]{0,62}", schema):
        raise ValueError("POSTGRES_SCHEMA must be a lowercase PostgreSQL identifier (up to 63 characters)")
    return URL.create(
        "postgresql+psycopg", username=os.getenv("POSTGRES_USER", "annotator"),
        password=os.getenv("POSTGRES_PASSWORD", ""), host=os.environ["POSTGRES_HOST"],
        port=int(os.getenv("POSTGRES_PORT", "5432")), database=os.getenv("POSTGRES_DB", "annotator"),
        query={"options": f"-csearch_path={schema}"} if schema else {},
    ).render_as_string(hide_password=False)


@dataclass
class Settings:
    app_env: str = field(default_factory=lambda: os.getenv("APP_ENV", "production"))
    database_url: str = field(default_factory=database_url)
    storage_backend: str = field(default_factory=lambda: os.getenv("STORAGE_BACKEND", "s3"))
    storage_root: Path = field(default_factory=lambda: Path(os.getenv("STORAGE_ROOT", "/data/storage")))
    staging_root: Path = field(default_factory=lambda: Path(os.getenv("STAGING_ROOT", "/data/staging")))
    task_mode: str = field(default_factory=lambda: os.getenv("TASK_MODE", "celery"))
    redis_url: str = field(default_factory=lambda: os.getenv("REDIS_URL", "redis://redis:6379/0"))
    s3_endpoint: str = field(default_factory=lambda: os.getenv("S3_ENDPOINT_URL", ""))
    s3_bucket: str = field(default_factory=lambda: os.getenv("S3_BUCKET", ""))
    s3_region: str = field(default_factory=lambda: os.getenv("S3_REGION", "us-east-1"))
    s3_access_key: str = field(default_factory=lambda: os.getenv("S3_ACCESS_KEY_ID", ""))
    s3_secret_key: str = field(default_factory=lambda: os.getenv("S3_SECRET_ACCESS_KEY", ""))
    cloud_prefix: str = field(default_factory=lambda: os.getenv("CLOUD_PREFIX", ""))
    storage_master_key_file: str = field(default_factory=lambda: os.getenv("STORAGE_MASTER_KEY_FILE", ""))
    training_root: Path = field(default_factory=lambda: Path(os.getenv("TRAINING_ROOT", "/data/training")))
    training_enabled: bool = field(default_factory=lambda: os.getenv("TRAINING_ENABLED", "false").lower() == "true")
    admin_username: str = field(default_factory=lambda: os.getenv("BOOTSTRAP_ADMIN_USERNAME", ""))
    admin_password: str = field(default_factory=lambda: os.getenv("BOOTSTRAP_ADMIN_PASSWORD", ""))
    cookie_secure: bool = field(default_factory=lambda: os.getenv("SESSION_COOKIE_SECURE", "true").lower() == "true")
    session_ttl_hours: int = field(default_factory=lambda: int(os.getenv("SESSION_TTL_HOURS", "24")))
    public_origin: str = field(default_factory=lambda: os.getenv("PUBLIC_ORIGIN", "").rstrip("/"))
    portal_signing_key: str = field(default_factory=lambda: os.getenv("ANNOTATION_SIGNING_KEY", ""))
    max_upload_bytes: int = 50 * 1024 * 1024
    job_stale_seconds: int = 600
    export_ttl_hours: int = 24
    stage_retention_hours: int = 72

    def validate(self):
        if self.portal_signing_key and len(self.portal_signing_key.encode()) < 32:
            raise ValueError("ANNOTATION_SIGNING_KEY must contain at least 32 bytes")
        if self.app_env not in {"production", "development", "test"}:
            raise ValueError("APP_ENV must be production, development or test")
        if not self.database_url:
            raise ValueError("DATABASE_URL or POSTGRES_HOST is required; there is no automatic database fallback")
        if self.storage_backend not in {"s3", "local"} or self.task_mode not in {"celery", "eager"}:
            raise ValueError("Invalid STORAGE_BACKEND or TASK_MODE")
        if self.app_env == "production":
            if not self.database_url.startswith("postgresql") or self.storage_backend != "s3" or self.task_mode != "celery":
                raise ValueError("Production requires PostgreSQL, S3 storage and Celery")
        if self.storage_backend == "s3" and not all([
            self.s3_endpoint, self.s3_bucket, self.s3_access_key, self.s3_secret_key,
        ]):
            raise ValueError("S3 endpoint, bucket and credentials are required")
        if self.admin_password and len(self.admin_password) < 12:
            raise ValueError("Bootstrap password must contain at least 12 characters")
        self.storage_root.mkdir(parents=True, exist_ok=True)
        self.staging_root.mkdir(parents=True, exist_ok=True)
