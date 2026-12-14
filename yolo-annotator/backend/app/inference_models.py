from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, JSON, String
from sqlalchemy.orm import Mapped, mapped_column

from .models import Base, now


class ModelVersion(Base):
    __tablename__ = "model_versions"
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"), index=True)
    training_run_id: Mapped[int] = mapped_column(ForeignKey("training_runs.id"), unique=True)
    storage_id: Mapped[int] = mapped_column(ForeignKey("storage_configs.id"))
    artifact: Mapped[dict] = mapped_column(JSON)
    classes: Mapped[list] = mapped_column(JSON)
    imgsz: Mapped[int]
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    activated_at: Mapped[datetime | None] = mapped_column(DateTime)


class ModelService(Base):
    __tablename__ = "model_services"
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"), primary_key=True)
    active_version_id: Mapped[int | None] = mapped_column(ForeignKey("model_versions.id"))
    pending_version_id: Mapped[int | None] = mapped_column(ForeignKey("model_versions.id"))
    request_id: Mapped[str | None] = mapped_column(String(32))
    requested_at: Mapped[datetime | None] = mapped_column(DateTime)
    error: Mapped[str] = mapped_column(String(300), default="")


class InferenceKey(Base):
    __tablename__ = "inference_keys"
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"), index=True)
    digest: Mapped[str] = mapped_column(String(64), unique=True)
    name: Mapped[str] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime)


class InferenceJob(Base):
    __tablename__ = "inference_jobs"
    __table_args__ = (Index("ix_inference_claim", "status", "created_at", "id"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"), index=True)
    key_id: Mapped[int] = mapped_column(ForeignKey("inference_keys.id"), index=True)
    version_id: Mapped[int] = mapped_column(ForeignKey("model_versions.id"))
    status: Mapped[str] = mapped_column(String(20), default="queued")
    total: Mapped[int]
    processed: Mapped[int] = mapped_column(default=0)
    failed: Mapped[int] = mapped_column(default=0)
    archive_ready: Mapped[bool] = mapped_column(default=False)
    error: Mapped[str] = mapped_column(String(300), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime, index=True)


class InferenceItem(Base):
    __tablename__ = "inference_items"
    job_id: Mapped[str] = mapped_column(ForeignKey("inference_jobs.id"), primary_key=True)
    index: Mapped[int] = mapped_column(primary_key=True)
    filename: Mapped[str] = mapped_column(String(255))
    url: Mapped[str | None] = mapped_column(String(4096))
    status: Mapped[str] = mapped_column(String(16), default="pending")
    result: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    error: Mapped[str] = mapped_column(String(300), default="")


class InferenceURLPolicy(Base):
    __tablename__ = "inference_url_policy"
    id: Mapped[int] = mapped_column(primary_key=True)
    domains: Mapped[list] = mapped_column(JSON)
    cidrs: Mapped[list] = mapped_column(JSON)


class PortalTrialKey(Base):
    __tablename__ = "portal_trial_keys"
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"), primary_key=True)
    key_id: Mapped[int] = mapped_column(ForeignKey("inference_keys.id"), unique=True)


INFERENCE_TABLES = (
    ModelVersion.__table__, ModelService.__table__, InferenceKey.__table__,
    InferenceJob.__table__, InferenceItem.__table__, InferenceURLPolicy.__table__, PortalTrialKey.__table__,
)
