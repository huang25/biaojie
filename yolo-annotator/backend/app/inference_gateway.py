import asyncio
from contextlib import asynccontextmanager
import json
from pathlib import PurePosixPath

import anyio
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from python_multipart.exceptions import MultipartParseError
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile
from starlette.formparsers import MultiPartException, MultiPartParser, parse_options_header
from starlette.requests import ClientDisconnect
from sqlalchemy import select

from . import inference
from .inference_models import InferenceItem
from .inference_urls import MAX_URL_LENGTH, validate_url
from .models import now
from .request_log import AnnotationRequestLog
from .services import Services


SINGLE_WAIT_SECONDS = 30
_MULTIPART_OVERHEAD = 8192


class _BodyTooLarge(MultiPartException):
    pass


class _UploadParser(MultiPartParser):
    def on_part_begin(self):
        super().on_part_begin()
        self._part_bytes = 0
        self._header_bytes = 0

    def _count_header(self, start, end):
        self._header_bytes += end - start
        if self._header_bytes > _MULTIPART_OVERHEAD:
            raise _BodyTooLarge("Multipart headers exceed size limit")

    def on_header_field(self, data, start, end):
        self._count_header(start, end)
        super().on_header_field(data, start, end)

    def on_header_value(self, data, start, end):
        self._count_header(start, end)
        super().on_header_value(data, start, end)

    def on_part_data(self, data, start, end):
        self._part_bytes += end - start
        if self._part_bytes > inference.MAX_IMAGE_BYTES:
            raise _BodyTooLarge("Image exceeds size limit")
        super().on_part_data(data, start, end)

    def on_end(self):
        self.complete = True


async def _bounded_body(request, limit):
    length = request.headers.get("content-length")
    if length is not None:
        if not length.isascii() or not length.isdecimal() or len(length) > 20:
            raise HTTPException(400, "Invalid Content-Length")
        if int(length) > limit:
            raise _BodyTooLarge("Request exceeds size limit")
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > limit:
            raise _BodyTooLarge("Request exceeds size limit")
        for offset in range(0, len(chunk), 65536):
            yield chunk[offset:offset + 65536]


def _unique_fields(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("Duplicate fields")
    return fields


@asynccontextmanager
async def _request_entries(request, batch):
    media, options = parse_options_header(request.headers.get("content-type", ""))
    max_count = inference.MAX_BATCH if batch else 1
    if media == b"application/json":
        try:
            limit = max_count * (MAX_URL_LENGTH * 6 + 4) + 256
            data = json.loads(b"".join([chunk async for chunk in _bounded_body(request, limit)]),
                              object_pairs_hook=_unique_fields)
            field = "image_urls" if batch else "image_url"
            if not isinstance(data, dict) or set(data) != {field}:
                raise ValueError
            urls = data[field] if batch else [data[field]]
            if not isinstance(urls, list) or not 1 <= len(urls) <= max_count:
                raise ValueError
            entries = [(PurePosixPath(validate_url(url).path).name or f"image-{index + 1}", url)
                       for index, url in enumerate(urls)]
        except _BodyTooLarge:
            raise HTTPException(413, "Request exceeds size limit") from None
        except (ValueError, RecursionError, ClientDisconnect):
            raise HTTPException(400, "Invalid image URL input") from None
        yield entries
    elif media == b"multipart/form-data":
        if not 1 <= len(options.get(b"boundary", b"")) <= 70:
            raise HTTPException(400, "Invalid multipart input")
        limit = max_count * (inference.MAX_IMAGE_BYTES + _MULTIPART_OVERHEAD)
        parser = _UploadParser(request.headers, _bounded_body(request, limit), max_files=max_count, max_fields=0)
        parser.complete = False
        try:
            try:
                form = await parser.parse()
                parts = form.multi_items()
                field = "images" if batch else "image"
                if not parser.complete or not 1 <= len(parts) <= max_count or any(
                    name != field or not isinstance(value, UploadFile) or not value.filename or not value.size
                    for name, value in parts
                ):
                    raise MultiPartException("Invalid image upload")
            except _BodyTooLarge:
                raise HTTPException(413, "Request exceeds size limit") from None
            except (MultiPartException, MultipartParseError, ClientDisconnect):
                raise HTTPException(400, "Invalid multipart image input") from None
            yield [(value.filename, value.file) for _, value in parts]
        finally:
            # The parser closes these only for its own multipart exceptions.
            for file in parser._files_to_close_on_error:
                await run_in_threadpool(file.close)
    else:
        raise HTTPException(415, "Use application/json or multipart/form-data")


def _key(svc, request, project_id=None):
    tokens = request.headers.getlist("x-api-key")
    if len(tokens) != 1 or not tokens[0] or len(tokens[0]) > 256:
        raise HTTPException(401, "Invalid API key")
    with svc.session() as db:
        return inference.authenticate_key(db, tokens[0], project_id)


def _single_state(svc, job_id, key_id):
    with svc.session() as db:
        job = inference.owned_job(db, job_id, key_id)
        if job.expires_at is not None and job.expires_at <= now():
            return "expired", None
        item = db.get(InferenceItem, (job.id, 0))
        return job.status, item.result if item else None


def create_app(services=None):
    @asynccontextmanager
    async def lifespan(application):
        application.state.services = services if services is not None else Services(initialize=False)
        try:
            yield
        finally:
            if services is None:
                application.state.services.engine.dispose()

    application = FastAPI(title="Inference Gateway", docs_url=None, redoc_url=None, openapi_url=None,
                          redirect_slashes=False, lifespan=lifespan)
    application.add_middleware(AnnotationRequestLog)

    @application.get("/v1/health")
    def health(request: Request):
        if services is None:
            with request.app.state.services.session() as db:
                db.execute(select(InferenceItem.job_id).limit(0))
        return {"status": "ok"}

    @application.middleware("http")
    async def prevent_caching(request, call_next):
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    async def submit(project_id, request, batch):
        svc = request.app.state.services
        key = await run_in_threadpool(_key, svc, request, project_id)
        async with _request_entries(request, batch) as entries:
            job = await run_in_threadpool(
                inference.InferenceService(svc).submit, key.id, project_id, entries, key_digest=key.digest
            )
        location = f"/v1/infer-jobs/{job.id}"
        if not batch:
            with anyio.move_on_after(SINGLE_WAIT_SECONDS):
                while True:
                    status, result = await anyio.to_thread.run_sync(
                        _single_state, svc, job.id, key.id, abandon_on_cancel=True
                    )
                    if status == "completed" and result is not None:
                        return result
                    if status in {"failed", "completed", "expired"}:
                        raise HTTPException(422, "Image inference failed")
                    await asyncio.sleep(0.2)
        return JSONResponse({"job_id": job.id, "status": job.status}, status_code=202,
                            headers={"Location": location, "Cache-Control": "no-store"})

    @application.post("/v1/projects/{project_id}/infer")
    async def single(project_id: int, request: Request):
        return await submit(project_id, request, False)

    @application.post("/v1/projects/{project_id}/infer-jobs")
    async def batch(project_id: int, request: Request):
        return await submit(project_id, request, True)

    @application.get("/v1/infer-jobs/{job_id}")
    def status(job_id: str, request: Request):
        svc = request.app.state.services
        key = _key(svc, request)
        with svc.session() as db:
            return inference.job_json(db, inference.owned_job(db, job_id, key.id), detail=True)

    @application.get("/v1/infer-jobs/{job_id}/result")
    def result(job_id: str, request: Request):
        svc = request.app.state.services
        key = _key(svc, request)
        with svc.session() as db:
            return inference.InferenceService(svc).result_response(inference.owned_job(db, job_id, key.id))

    return application


app = create_app()
