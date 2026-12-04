"""How the LangGraph agents get their tools: through an MCP client session to the shop MCP server.

  MCP_CLIENT_MODE=inprocess (default): in-memory MCP transport to the server in this process; real MCP protocol
                                        (initialize, tools/list, tools/call) with no network hop.
  MCP_CLIENT_MODE=http                 : Streamable HTTP to MCP_URL (e.g. a separate MCP container on Azure).

The MCP tools are converted to LangChain tools with langchain-mcp-adapters, so any LangGraph agent can call them.
"""
from __future__ import annotations

from collections.abc import AsyncIterator, Iterable
from contextlib import asynccontextmanager

from langchain_core.tools import BaseTool

from app.core.config import get_settings
from app.core.tenant import require_shop_id


def _pick(tools: list[BaseTool], names: Iterable[str] | None) -> list[BaseTool]:
    if names is None:
        return tools
    wanted = list(names)
    by = {t.name: t for t in tools}
    return [by[n] for n in wanted if n in by]


@asynccontextmanager
async def shop_tools(names: Iterable[str] | None = None) -> AsyncIterator[list[BaseTool]]:
    """Async context yielding LangChain tools backed by the shop MCP server (optionally a subset by name)."""
    from langchain_mcp_adapters.tools import load_mcp_tools

    s = get_settings()
    names = list(names) if names is not None else None
    if names == []:
        yield []
        return
    if s.MCP_CLIENT_MODE == "http" and s.MCP_URL:
        key = s.MCP_API_KEY.get_secret_value()
        headers = {"Authorization": f"Bearer {key}", "X-Shop-Id": str(require_shop_id())} if key else None
        conn = {"transport": "streamable_http", "url": s.MCP_URL, "headers": headers}
        yield _pick(await load_mcp_tools(None, connection=conn, server_name="kraftly-shop"), names)
        return
    from mcp.shared.memory import create_connected_server_and_client_session

    from app.mcp_server.server import get_server

    async with create_connected_server_and_client_session(get_server()) as session:  # already initialized
        yield _pick(await load_mcp_tools(session, server_name="kraftly-shop"), names)
