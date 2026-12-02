"""Kraftly shop MCP server (Model Context Protocol), built with the official SDK's FastMCP.

One server, the three MCP primitives:
  * tools     (tools.py)     - 14 read-only shop tools + `search_knowledge` (RAG); called by the model
  * resources (resources.py) - the knowledge documents; attached by the application
  * prompts   (prompts.py)   - the agent skills; chosen by the user

Transports
  * in-memory : the app's own LangGraph agents (app/ai/mcp_client.py) - real MCP protocol, no network hop;
  * Streamable HTTP at /mcp (http.py): external clients (Claude Desktop, VS Code, MCP Inspector, another service);
  * stdio (`python -m app.mcp_server`): desktop clients that start the server themselves.
"""
from __future__ import annotations

from functools import lru_cache

from mcp.server.fastmcp import FastMCP

from app.mcp_server import prompts, resources, tools

SERVER_NAME = "kraftly-shop"
INSTRUCTIONS = ("Read-only data and knowledge of a jewellery shop (Kraftly). Numbers returned by tools are exact; "
                "use them instead of estimating. Money is Indian Rupees.")


def build_server(**settings) -> FastMCP:
    """A new FastMCP server with every tool, resource and prompt registered."""
    mcp = FastMCP(SERVER_NAME, instructions=INSTRUCTIONS, **settings)
    tools.register(mcp)
    resources.register(mcp)
    prompts.register(mcp)
    return mcp


@lru_cache
def get_server() -> FastMCP:
    """The shared in-process server the app's agents connect to."""
    return build_server()
