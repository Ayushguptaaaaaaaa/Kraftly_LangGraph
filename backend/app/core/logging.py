"""Logging setup: readable text on a laptop, one JSON object per line in the cloud.

Every log line carries the request id of the HTTP request that produced it (also returned to the
client in the X-Request-ID header), so one failing request can be traced through the logs.
"""
from __future__ import annotations

import json
import logging
import time
import uuid
from contextvars import ContextVar
from datetime import UTC, datetime

request_id_var: ContextVar[str] = ContextVar("request_id", default="-")

NOISY_LOGGERS = ("httpx", "httpx2", "opentelemetry", "google_genai", "chromadb", "mcp", "langchain_google_genai",
                 "alembic.runtime.migration")


class _RequestIdFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = request_id_var.get()
        return True


class _DropLibraryChatter(logging.Filter):
    PREFIXES = ("Gemini: Successfully validated tool", "Using an approximate input token count",
                "Both GOOGLE_API_KEY and GEMINI_API_KEY")

    def filter(self, record: logging.LogRecord) -> bool:
        return not record.getMessage().startswith(self.PREFIXES)


class JsonFormatter(logging.Formatter):
    EXTRA = ("method", "path", "status", "duration_ms", "client")

    def format(self, record: logging.LogRecord) -> str:
        out = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
            "request_id": getattr(record, "request_id", "-"),
        }
        for key in self.EXTRA:
            if hasattr(record, key):
                out[key] = getattr(record, key)
        if record.exc_info:
            out["exc"] = self.formatException(record.exc_info)
        return json.dumps(out, ensure_ascii=False, default=str)


def setup_logging(level: str = "INFO", fmt: str = "text") -> None:
    handler = logging.StreamHandler()
    if fmt == "json":
        handler.setFormatter(JsonFormatter())
    else:
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s [%(request_id)s]: %(message)s"))
    handler.addFilter(_RequestIdFilter())
    handler.addFilter(_DropLibraryChatter())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(getattr(logging, level.upper(), logging.INFO))
    for name in NOISY_LOGGERS:
        logging.getLogger(name).setLevel(logging.WARNING)
    logging.getLogger("uvicorn.access").disabled = True   # replaced by RequestContextMiddleware


access_log = logging.getLogger("kraftly.access")


class RequestContextMiddleware:
    """Pure ASGI middleware (safe with SSE streaming): request id + one access-log line per request."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        headers = dict(scope.get("headers") or [])
        incoming = headers.get(b"x-request-id", b"").decode("latin-1")[:64]
        rid = incoming if incoming.replace("-", "").isalnum() and incoming else uuid.uuid4().hex[:16]
        token = request_id_var.set(rid)
        started = time.perf_counter()
        status = {"code": 500}

        async def _send(message):
            if message["type"] == "http.response.start":
                status["code"] = message["status"]
                message.setdefault("headers", [])
                message["headers"] = [*message["headers"], (b"x-request-id", rid.encode())]
            await send(message)

        try:
            await self.app(scope, receive, _send)
        finally:
            path = scope.get("path", "")
            if not path.startswith(("/healthz", "/readyz")):
                client = scope.get("client") or ("-", 0)
                access_log.info(
                    "%s %s %s", scope.get("method"), path, status["code"],
                    extra={"method": scope.get("method"), "path": path, "status": status["code"],
                           "duration_ms": round((time.perf_counter() - started) * 1000, 1), "client": client[0]},
                )
            request_id_var.reset(token)
