"""Security headers on every API response (pure ASGI, safe with SSE streaming).

The API serves JSON, files and short-lived photo links, never HTML for a browser to render (the web app is a
separate static site with its own headers in frontend/public/staticwebapp.config.json), so the policy is strict:
nothing may be framed, sniffed, or run. HSTS only in production (it is pinned by browsers for a year).
"""
from __future__ import annotations

from app.core.config import get_settings

BASE = [
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"DENY"),
    (b"referrer-policy", b"no-referrer"),
    (b"permissions-policy", b"camera=(), microphone=(), geolocation=(), payment=()"),
    (b"cross-origin-opener-policy", b"same-origin"),
]
API_CSP = (b"content-security-policy", b"default-src 'none'; frame-ancestors 'none'; base-uri 'none'")
HSTS = (b"strict-transport-security", b"max-age=31536000; includeSubDomains")
DOCS = ("/docs", "/openapi.json", "/redoc")          # Swagger UI needs its own scripts (development only)


class SecurityHeadersMiddleware:
    def __init__(self, app):
        self.app = app
        self.hsts = get_settings().is_production

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        path = scope.get("path", "")

        async def _send(message):
            if message["type"] == "http.response.start":
                have = {k.lower() for k, _ in message.get("headers", [])}
                extra = [h for h in BASE if h[0] not in have]
                if not path.startswith(DOCS) and API_CSP[0] not in have:
                    extra.append(API_CSP)
                if self.hsts:
                    extra.append(HSTS)
                if path.startswith("/api/") and b"cache-control" not in have:
                    extra.append((b"cache-control", b"no-store"))      # responses hold the shop's private data
                message["headers"] = [*message.get("headers", []), *extra]
            await send(message)

        await self.app(scope, receive, _send)
