"""stdio transport: `python -m app.mcp_server` (run from the backend folder).

For desktop MCP clients that start the server themselves, e.g. Claude Desktop:
  {"mcpServers": {"kraftly": {"command": "<backend>/.venv/Scripts/python.exe",
                              "args": ["-m", "app.mcp_server"], "cwd": "<backend>"}}}
"""
from __future__ import annotations

import anyio
from mcp.server.stdio import stdio_server

from app.core.config import export_ai_env, get_settings
from app.core.database import create_all, get_engine
from app.mcp_server.server import build_server


async def _main() -> None:
    export_ai_env(get_settings())
    get_engine()
    create_all()
    server = build_server()
    async with stdio_server() as (read, write):
        await server.run(read, write, server.create_initialization_options())


if __name__ == "__main__":
    anyio.run(_main)
