"""Correlate requests forwarded by the portal without logging request content."""

import logging
import re
from time import monotonic


logger = logging.getLogger("uvicorn.error")
TRACE_HEADER = b"x-request-id"
TRACE_PATTERN = re.compile(rb"[A-Za-z0-9][A-Za-z0-9_-]{7,63}")


class AnnotationRequestLog:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        trace = dict(scope.get("headers", ())).get(TRACE_HEADER, b"")
        if not TRACE_PATTERN.fullmatch(trace):
            return await self.app(scope, receive, send)

        started = monotonic()
        status = 500
        method = scope["method"]
        path = scope.get("raw_path", scope["path"].encode()).decode("ascii", errors="backslashreplace")
        trace_id = trace.decode("ascii")
        failure = "-"

        async def send_response(message):
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                message = {**message, "headers": [(key, value) for key, value in message.get("headers", [])
                                                  if key.lower() != TRACE_HEADER] + [(TRACE_HEADER, trace)]}
            await send(message)

        try:
            await self.app(scope, receive, send_response)
        except Exception as exc:
            failure = type(exc).__name__
            raise
        finally:
            level = logging.DEBUG if method in {"GET", "HEAD"} or path.endswith("/lease") else logging.INFO
            if status >= 400 or failure != "-":
                level = logging.WARNING
            logger.log(level, "annotation_request request_id=%s method=%s path=%r status=%s elapsed_ms=%d failure=%s",
                       trace_id, method, path, status, (monotonic() - started) * 1000, failure)
