"""Streamable HTTP endpoint for the shop MCP server, mounted at /mcp inside the FastAPI app.

Auth: `Authorization: Bearer <token>` where the token is either MCP_API_KEY (for service-to-service or desktop
clients) or a normal Kraftly login token (owner or admin).
"""
from __future__ import annotations

import hmac
import json

from mcp.server.streamable_http_manager import StreamableHTTPSessionManager

from app.core.config import get_settings
from app.mcp_server.server import build_server

_manager: StreamableHTTPSessionManager | None = None


def get_manager() -> StreamableHTTPSessionManager:
    global _manager
    if _manager is None:
        _manager = StreamableHTTPSessionManager(app=build_server(), stateless=True, json_response=True)
    return _manager


def reset_manager() -> None:
    global _manager
    _manager = None


def _authorized(scope) -> bool:
    headers = {k.decode().lower(): v.decode() for k, v in scope.get("headers", [])}
    auth = headers.get("authorization", "")
    token = auth[7:].strip() if auth.lower().startswith("bearer ") else headers.get("x-api-key", "")
    if not token:
        return False
    key = get_settings().MCP_API_KEY
    if key and hmac.compare_digest(token, key):
        return True
    try:
        from app.core.security import decode_access_token

        return bool(decode_access_token(token).get("sub"))
    except Exception:  # noqa: BLE001
        return False


class McpEndpoint:
    """ASGI app: checks the bearer token, then hands the request to the MCP session manager."""

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            return
        if not _authorized(scope):
            body = json.dumps({"error": {"code": "UNAUTHORIZED", "message": "MCP needs a bearer token"}}).encode()
            await send({"type": "http.response.start", "status": 401,
                        "headers": [(b"content-type", b"application/json"), (b"www-authenticate", b"Bearer")]})
            await send({"type": "http.response.body", "body": body})
            return
        await get_manager().handle_request(scope, receive, send)
