"""Idempotency records committed in the same transaction as new portal tasks."""

from dataclasses import dataclass
import hashlib
import json
from typing import Annotated, Literal
from uuid import UUID

from fastapi import Header, HTTPException
from sqlalchemy.exc import IntegrityError

from .models import PortalTaskRequest


TaskOperation = Literal["upload", "cloud", "export", "training", "training-retry"]
TaskRequestKey = Annotated[UUID | None, Header(alias="Idempotency-Key")]


@dataclass(frozen=True)
class TaskRequest:
    project_id: int
    actor_id: str
    operation: TaskOperation
    request_id: str
    fingerprint: str

    @property
    def key(self):
        return (self.project_id, self.actor_id, self.operation, self.request_id)


def task_request(user, project_id, operation: TaskOperation, key: UUID | None, payload):
    portal = getattr(user, "portal", None)
    if not portal or key is None:
        return None
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    return TaskRequest(project_id, portal.actor, operation, str(key), hashlib.sha256(encoded).hexdigest())


def find_task_request(db, request):
    if request is None:
        return None
    record = db.get(PortalTaskRequest, request.key)
    if record is not None and record.fingerprint != request.fingerprint:
        raise HTTPException(409, "请求编号已用于不同的提交内容")
    return record


def claim_task_request(db, request):
    """Return the row and whether this transaction owns creation."""
    if request is None:
        return None, True
    record = find_task_request(db, request)
    if record is not None:
        return record, False
    record = PortalTaskRequest(project_id=request.project_id, actor_id=request.actor_id,
                               operation=request.operation, request_id=request.request_id,
                               fingerprint=request.fingerprint, result_ids=[])
    db.add(record)
    try:
        db.flush()
    except IntegrityError:
        # A concurrent request may have committed while this transaction waited on the unique key.
        db.rollback()
        existing = find_task_request(db, request)
        if existing is None:
            raise
        return existing, False
    return record, True


def task_result(db, record, model, serialize):
    items = [db.get(model, item_id) for item_id in record.result_ids]
    if not items or any(item is None or item.project_id != record.project_id for item in items):
        raise HTTPException(410, "原任务已不可用，请刷新任务列表")
    return [serialize(item) for item in items]
