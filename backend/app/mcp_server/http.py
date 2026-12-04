"""Streamable HTTP endpoint for the shop MCP server, mounted at /mcp inside the FastAPI app.

Auth: `Authorization: Bearer <token>` where the token is either a normal Kraftly login token (owner or admin: the
tools see that user's shop) or MCP_API_KEY plus an `X-Shop-Id` header (service-to-service). The FastAPI lifespan runs the session manager
(app/main.py). For a public deployment, the SDK's OAuth resource-server support (TokenVerifier + AuthSettings)
is the next step.
"""
from __future__ import annotations

import hmac
import json

from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.server.transport_security import TransportSecuritySettings

from app.core.config import get_settings
from app.mcp_server.server import build_server

_manager: StreamableHTTPSessionManager | None = None


def get_manager() -> StreamableHTTPSessionManager:
    """The FastMCP server's Streamable HTTP session manager (stateless, JSON responses: easy to scale out)."""
    global _manager
    if _manager is None:
        hosts = get_settings().MCP_ALLOWED_HOSTS
        security = TransportSecuritySettings(enable_dns_rebinding_protection=True, allowed_hosts=hosts,
                                             allowed_origins=[f"http://{h}" for h in hosts] + [f"https://{h}" for h in hosts])
        mcp = build_server(stateless_http=True, json_response=True, transport_security=security)
        mcp.streamable_http_app()          # creates mcp.session_manager
        _manager = mcp.session_manager
    return _manager


def reset_manager() -> None:
    global _manager
    _manager = None


def authorized_shop(scope) -> int | None:
    """The shop this MCP request may read, or None (reject).

    A login token carries its shop. The static MCP_API_KEY (service-to-service) must name the shop in an
    `X-Shop-Id` header."""
    headers = {k.decode().lower(): v.decode() for k, v in scope.get("headers", [])}
    auth = headers.get("authorization", "")
    token = auth[7:].strip() if auth.lower().startswith("bearer ") else headers.get("x-api-key", "")
    if not token:
        return None
    key = get_settings().MCP_API_KEY.get_secret_value()
    if key and hmac.compare_digest(token, key):
        shop = headers.get("x-shop-id", "")
        return int(shop) if shop.isdigit() else None
    try:
        from app.core.security import decode_access_token

        claims = decode_access_token(token)
    except Exception:  # noqa: BLE001
        return None
    shop = claims.get("shop")
    if not (str(claims.get("sub", "")).isdigit() and isinstance(shop, int)):
        return None
    return shop if _login_still_valid(int(claims["sub"]), shop, claims.get("ver", 0)) else None


def _login_still_valid(user_id: int, shop_id: int, version: int) -> bool:
    """Same rules as the web app: active user of an active shop, not signed out since (password reset etc.)."""
    from app.core.database import system_session
    from app.models import Shop, User

    with system_session() as s:
        user = s.get(User, user_id)
        shop = s.get(Shop, shop_id)
        return bool(user and shop and user.shop_id == shop_id and user.is_active and shop.is_active
                    and user.token_version == version)


class McpEndpoint:
    """ASGI app: checks the bearer token, then hands the request to the MCP session manager."""

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            return
        shop = authorized_shop(scope)
        if shop is None:
            body = json.dumps({"error": {"code": "UNAUTHORIZED",
                                         "message": "MCP needs a login token, or MCP_API_KEY with X-Shop-Id"}}).encode()
            await send({"type": "http.response.start", "status": 401,
                        "headers": [(b"content-type", b"application/json"), (b"www-authenticate", b"Bearer")]})
            await send({"type": "http.response.body", "body": body})
            return
        scope.setdefault("state", {})["shop_id"] = shop      # read by the tool handlers (tools.py)
        await get_manager().handle_request(scope, receive, send)
