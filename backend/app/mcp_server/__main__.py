"""stdio transport: `python -m app.mcp_server` (run from the backend folder).

For desktop MCP clients that start the server themselves, e.g. Claude Desktop:
  {"mcpServers": {"kraftly": {"command": "<backend>/.venv/Scripts/python.exe",
                              "args": ["-m", "app.mcp_server"], "cwd": "<backend>",
                              "env": {"MCP_SHOP_ID": "1"}}}}

stdio has no login, so the server serves one shop: MCP_SHOP_ID (default 1).
"""
from __future__ import annotations

import os

from app.core.config import export_ai_env, get_settings
from app.core.database import get_engine, migrate
from app.core.tenant import shop_scope
from app.mcp_server.server import build_server

if __name__ == "__main__":
    export_ai_env(get_settings())
    get_engine()
    migrate()
    with shop_scope(int(os.environ.get("MCP_SHOP_ID", "1"))):
        build_server().run(transport="stdio")
