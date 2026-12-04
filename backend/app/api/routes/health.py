from __future__ import annotations

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import current_revision, get_db, head_revision

router = APIRouter(tags=["health"])
probes = APIRouter(tags=["health"], include_in_schema=False)


@probes.get("/healthz")
def liveness():
    """Liveness: the process is up. No database call, so a slow database never restarts the container."""
    return {"status": "ok"}


@probes.get("/readyz")
def readiness():
    """Readiness: the database answers and its schema is at the latest migration."""
    try:
        current, head = current_revision(), head_revision()
    except Exception:  # noqa: BLE001
        return JSONResponse({"status": "unavailable", "db": "error"}, status_code=503)
    if current != head:
        return JSONResponse({"status": "unavailable", "db": "ok", "migrations": "pending"}, status_code=503)
    return {"status": "ok", "db": "ok", "migrations": "current"}


@router.get("/health")
def health(db: Session = Depends(get_db)):
    s = get_settings()
    try:
        db.execute(text("SELECT 1"))
        db_ok = "ok"
    except Exception:  # pragma: no cover
        db_ok = "error"
    return {
        "status": "ok",
        "version": s.APP_VERSION,
        "db": db_ok,
        "ai": {"mock_mode": s.LLM_MOCK_MODE, "primary_model": s.LLM_MODEL, "fallback_model": s.LLM_FALLBACK_MODEL},
    }
