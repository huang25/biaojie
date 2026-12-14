from fastapi import Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import Field, field_validator
from sqlalchemy import func, select

from .models import DatasetImage, now
from .schemas import Input
from .task_requests import TaskRequestKey, claim_task_request, find_task_request, task_request, task_result
from .training import METRICS, TrainingService, run_json, runtime_status
from .training_models import TrainingMetric, TrainingRun


class TrainingParameters(Input):
    epochs: int = Field(default=100, ge=1, le=10000)
    batch: int = Field(default=8, ge=1, le=256)
    imgsz: int = Field(default=640, ge=32, le=2048)
    train_ratio: float = Field(default=.8, ge=.1, le=.9)
    seed: int = Field(default=42, ge=0, le=2147483647)

    @field_validator("imgsz")
    @classmethod
    def aligned_image_size(cls, value):
        if value % 32:
            raise ValueError("图片尺寸须为 32 的倍数")
        return value


class TrainingBatch(Input):
    runs: list[TrainingParameters] = Field(min_length=1, max_length=100)
    storage_id: int | None = Field(default=None, gt=0)


def install_training_routes(api, service, database, current_user, get_project):
    def get_run(db, user, run_id, manage=False):
        run = db.get(TrainingRun, run_id)
        if not run:
            raise HTTPException(404, "训练任务不存在")
        portal = getattr(user, "portal", None)
        project = get_project(db, user, run.project_id, manage=bool(manage and portal))
        if manage and not portal and not (user.is_admin or project.owner_id == user.id or run.created_by == user.id):
            raise HTTPException(403, "只能管理自己的训练任务")
        return run

    @api.get("/training/status", tags=["训练"])
    def status(user=Depends(current_user), svc=Depends(service)):
        return runtime_status(svc)

    @api.post("/projects/{pid}/training-runs", tags=["训练"])
    def submit(pid: int, data: TrainingBatch, user=Depends(current_user),
               db=Depends(database), svc=Depends(service), request_key: TaskRequestKey = None):
        get_project(db, user, pid)
        request = task_request(user, pid, "training", request_key, data.model_dump())
        receipt = find_task_request(db, request)
        if receipt is not None:
            return {"items": task_result(db, receipt, TrainingRun, run_json)}
        state = runtime_status(svc)
        if not state["enabled"]:
            raise HTTPException(409, state["reason"])
        return {"items": TrainingService(svc).submit(
            pid, user.id, [params.model_dump() for params in data.runs], data.storage_id, request)}

    @api.get("/projects/{pid}/training-runs", tags=["训练"])
    def listing(pid: int, page: int = Query(1, ge=1), per_page: int = Query(20, ge=1, le=100),
                user=Depends(current_user), db=Depends(database), svc=Depends(service)):
        get_project(db, user, pid)
        TrainingService(svc).check_heartbeats()
        condition = TrainingRun.project_id == pid
        total = db.scalar(select(func.count()).select_from(TrainingRun).where(condition))
        runs = db.scalars(select(TrainingRun).where(condition).order_by(
            TrainingRun.created_at.desc(), TrainingRun.id.desc()).offset((page - 1) * per_page).limit(per_page))
        return {"items": [run_json(run) for run in runs], "total": total, "page": page, "per_page": per_page}

    @api.get("/training-runs/{run_id}", tags=["训练"])
    def detail(run_id: int, user=Depends(current_user), db=Depends(database), svc=Depends(service)):
        TrainingService(svc).check_heartbeats()
        return run_json(get_run(db, user, run_id))

    @api.get("/training-runs/{run_id}/metrics", tags=["训练"])
    def metrics(run_id: int, user=Depends(current_user), db=Depends(database)):
        get_run(db, user, run_id)
        return {"items": [{"epoch": metric.epoch, **{key: getattr(metric, key) for key in METRICS}}
                          for metric in db.scalars(select(TrainingMetric).where(
                              TrainingMetric.run_id == run_id).order_by(TrainingMetric.epoch))]}

    @api.get("/training-runs/{run_id}/logs", tags=["训练"])
    def logs(run_id: int, cursor: int = Query(0, ge=0), user=Depends(current_user),
             db=Depends(database), svc=Depends(service)):
        get_run(db, user, run_id)
        path = TrainingService(svc).run_dir(run_id) / "training.log"
        if not path.is_file():
            return {"lines": [], "next_cursor": 0}
        with path.open("rb") as stream:
            stream.seek(min(cursor, path.stat().st_size))
            lines = []
            for _ in range(200):
                line = stream.readline(4096)
                if not line:
                    break
                lines.append(line.decode("utf-8", errors="replace").rstrip("\r\n"))
            return {"lines": lines, "next_cursor": stream.tell()}

    @api.post("/training-runs/{run_id}/cancel", tags=["训练"])
    def cancel(run_id: int, user=Depends(current_user), db=Depends(database)):
        get_run(db, user, run_id, True)
        run = db.scalar(select(TrainingRun).where(TrainingRun.id == run_id).with_for_update()
                        .execution_options(populate_existing=True))
        if run.status not in {"queued", "preparing", "running", "exporting"} and not (
                run.status == "interrupted" and run.worker_token):
            raise HTTPException(409, "当前任务不可取消")
        run.cancel_requested = True
        if run.worker_token is None:
            run.status, run.finished_at = "cancelled", now()
        db.commit()
        return run_json(run)

    @api.post("/training-runs/{run_id}/retry", tags=["训练"])
    def retry(run_id: int, user=Depends(current_user), db=Depends(database), svc=Depends(service),
              request_key: TaskRequestKey = None):
        original = get_run(db, user, run_id, True)
        request = task_request(user, original.project_id, "training-retry", request_key, {"run_id": run_id})
        receipt = find_task_request(db, request)
        if receipt is not None:
            return task_result(db, receipt, TrainingRun, run_json)[0]
        if original.status not in {"failed", "cancelled", "interrupted", "export_failed"} or original.worker_token:
            raise HTTPException(409, "当前任务不可重试")
        if getattr(user, "portal", None):
            completed = db.scalar(select(func.count()).select_from(DatasetImage).where(
                DatasetImage.project_id == original.project_id, DatasetImage.status == "completed"))
            if completed < 2:
                raise HTTPException(422, "至少完成 2 张图片标注后才能重试训练")
        state = runtime_status(svc)
        if not state["enabled"]:
            raise HTTPException(409, state["reason"])
        svc.resolve_storage(db, original.project_id, original.storage_id)
        receipt, fresh = claim_task_request(db, request)
        if not fresh:
            return task_result(db, receipt, TrainingRun, run_json)[0]
        run = TrainingRun(project_id=original.project_id, created_by=user.id, snapshot_id=original.snapshot_id,
                          storage_id=original.storage_id, source_run_id=original.id, params=original.params)
        db.add(run)
        if receipt is not None:
            db.flush()
            receipt.result_ids = [run.id]
        db.commit()
        return run_json(run)

    @api.post("/training-runs/{run_id}/retry-export", tags=["训练"])
    def retry_export(run_id: int, user=Depends(current_user), db=Depends(database)):
        get_run(db, user, run_id, True)
        run = db.scalar(select(TrainingRun).where(TrainingRun.id == run_id).with_for_update()
                        .execution_options(populate_existing=True))
        if run.status != "export_failed" or not any(item["name"] == "best.pt" for item in run.artifacts):
            raise HTTPException(409, "没有可重试导出的训练权重")
        run.status, run.error, run.worker_token, run.finished_at = "exporting", "", None, None
        run.cancel_requested = False
        db.commit()
        return run_json(run)

    @api.get("/training-runs/{run_id}/artifacts/{name}", tags=["训练"])
    def artifact(run_id: int, name: str, user=Depends(current_user),
                 db=Depends(database), svc=Depends(service)):
        run = get_run(db, user, run_id)
        item = next((entry for entry in run.artifacts if entry["name"] == name), None)
        if not item:
            raise HTTPException(404, "成果尚未生成或上传")
        store = svc.storage_for(item["storage_id"])
        try:
            head = store.head(item["key"])
            if head["etag"] != item["etag"] or head["version"] != item["version"] or head["size"] != item["size"]:
                raise ValueError("artifact changed")
        except Exception:
            raise HTTPException(409, "成果对象发生变化或不可读取") from None
        return StreamingResponse(store.iter_bytes(item["key"], item["etag"], item["version"]),
                                 media_type="application/octet-stream",
                                 headers={"Content-Disposition": f'attachment; filename="{name}"',
                                          "Content-Length": str(item["size"])})
