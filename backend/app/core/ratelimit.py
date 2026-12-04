"""Attempt limits for login, sign-up and password reset (slows down password guessing and email spam).

In-process sliding window, per client address and action. Fine for one replica; M7 moves it to shared storage
if the app ever runs more than one.
"""
from __future__ import annotations

import threading
import time
from collections import defaultdict, deque

from fastapi import Request

from app.core.config import get_settings
from app.core.errors import AppError

_hits: dict[tuple[str, str], deque[float]] = defaultdict(deque)
_lock = threading.Lock()
WINDOW_SECONDS = 60.0


def reset() -> None:
    with _lock:
        _hits.clear()


def check(action: str, client: str, limit: int | None = None) -> None:
    limit = limit or get_settings().AUTH_RATE_LIMIT_PER_MINUTE
    now = time.monotonic()
    with _lock:
        q = _hits[(action, client)]
        while q and now - q[0] > WINDOW_SECONDS:
            q.popleft()
        if len(q) >= limit:
            wait = int(WINDOW_SECONDS - (now - q[0])) + 1
            raise AppError("TOO_MANY_ATTEMPTS", f"Too many attempts. Please wait {wait} seconds and try again.", 429,
                           {"retry_after": wait})
        q.append(now)


def client_address(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def limit(action: str):
    """FastAPI dependency: `Depends(limit("login"))`."""
    def _dep(request: Request) -> None:
        check(action, client_address(request))

    return _dep
