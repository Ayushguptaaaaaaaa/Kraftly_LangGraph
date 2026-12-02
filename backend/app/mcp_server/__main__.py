"""stdio transport: `python -m app.mcp_server` (run from the backend folder).

For desktop MCP clients that start the server themselves, e.g. Claude Desktop:
  {"mcpServers": {"kraftly": {"command": "<backend>/.venv/Scripts/python.exe",
                              "args": ["-m", "app.mcp_server"], "cwd": "<backend>"}}}
"""
from __future__ import annotations

from app.core.config import export_ai_env, get_settings
from app.core.database import create_all, get_engine
from app.mcp_server.server import build_server

if __name__ == "__main__":
    export_ai_env(get_settings())
    get_engine()
    create_all()
    build_server().run(transport="stdio")
