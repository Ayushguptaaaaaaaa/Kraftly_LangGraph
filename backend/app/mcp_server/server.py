"""Kraftly shop MCP server (Model Context Protocol).

One server, three MCP primitives:
  * tools     - the 14 read-only shop tools (stock, sales, profit, customers, dealers, reorder, costs) plus
                `search_knowledge` (RAG over the jewellery knowledge base and past AI reports);
  * resources - the knowledge documents (kraftly://knowledge/<file>);
  * prompts   - the agent skills (kraftly skill files) so any MCP client can reuse them.

Transports
  * in-process (default): the LangGraph agents talk to this server over in-memory MCP streams;
  * Streamable HTTP at /mcp: external MCP clients (Claude Desktop, VS Code, MCP Inspector, another service);
  * stdio: `python -m app.mcp_server` for desktop MCP clients that launch the server themselves.
"""
from __future__ import annotations

import json
from typing import Any

import anyio
import mcp.types as types
from mcp.server.lowlevel import Server

from app.ai.tools import all_tools
from app.core.config import get_settings
from app.rag import knowledge

SERVER_NAME = "kraftly-shop"
INSTRUCTIONS = ("Read-only data and knowledge of a jewellery shop (Kraftly). Numbers returned by tools are exact; "
                "use them instead of estimating. Money is Indian Rupees.")

KNOWLEDGE_TOOL = types.Tool(
    name="search_knowledge",
    description=("Search the jewellery knowledge base (metals and purity, hallmark/HUID, GST and billing rules, "
                 "imitation jewellery such as AD and Kundan, festivals and seasons, inventory and dealer practice, "
                 "customer habits by region, how to use Kraftly) and past AI insight reports. Hybrid retrieval "
                 "(keyword + vector). Returns the best passages with their source."),
    inputSchema={"type": "object", "properties": {
        "query": {"type": "string", "description": "What to look up, in plain words"},
        "k": {"type": "integer", "minimum": 1, "maximum": 8, "default": 4, "description": "How many passages"},
        "kind": {"type": "string", "enum": ["knowledge", "report"],
                 "description": "Optional: only trade knowledge, or only past AI reports"}},
        "required": ["query"]},
)


def _skills() -> dict[str, str]:
    from app.ai.agents.base import AGENTS_DIR

    out = {}
    for f in sorted(AGENTS_DIR.glob("*/skills/*.md")) + sorted((AGENTS_DIR / "_shared_skills").glob("*.md")):
        out[f.stem] = f.read_text(encoding="utf-8")
    return out


def build_server() -> Server:
    """A fresh low-level MCP server with the shop's tools, knowledge resources and skill prompts."""
    tools = {t.name: t for t in all_tools()}
    server: Server = Server(SERVER_NAME, version=get_settings().APP_VERSION, instructions=INSTRUCTIONS)

    @server.list_tools()
    async def list_tools() -> list[types.Tool]:
        listed = [types.Tool(name=t.name, description=t.description, inputSchema=t.input_schema())
                  for t in tools.values()]
        return [*listed, KNOWLEDGE_TOOL]

    @server.call_tool()
    async def call_tool(name: str, arguments: dict[str, Any] | None) -> list[types.TextContent]:
        args: dict[str, Any] = dict(arguments or {})
        if name == KNOWLEDGE_TOOL.name:
            text = await anyio.to_thread.run_sync(
                lambda: knowledge.search_json(args.get("query", ""), args.get("k", 4), args.get("kind")))
        elif name in tools:
            text = await anyio.to_thread.run_sync(lambda: tools[name].run(**args))
        else:
            text = json.dumps({"error": f"Unknown tool {name}"})
        return [types.TextContent(type="text", text=text)]

    @server.list_resources()
    async def list_resources() -> list[types.Resource]:
        return [types.Resource(name=f.stem.replace("_", " "), uri=f"kraftly://knowledge/{f.name}",
                               description="Jewellery trade knowledge used by the AI accountant (RAG corpus)",
                               mimeType="text/markdown")
                for f in sorted(knowledge.KNOWLEDGE_DIR.glob("*.md"))]

    @server.read_resource()
    async def read_resource(uri) -> str:
        name = str(uri).rsplit("/", 1)[-1]
        f = knowledge.KNOWLEDGE_DIR / name
        if f.parent != knowledge.KNOWLEDGE_DIR or not f.exists():
            raise ValueError(f"Unknown resource {uri}")
        return f.read_text(encoding="utf-8")

    @server.list_prompts()
    async def list_prompts() -> list[types.Prompt]:
        return [types.Prompt(name=name, description=(body.splitlines() or [""])[0].lstrip("# ").strip())
                for name, body in _skills().items()]

    @server.get_prompt()
    async def get_prompt(name: str, arguments: dict[str, str] | None) -> types.GetPromptResult:
        body = _skills().get(name)
        if body is None:
            raise ValueError(f"Unknown prompt {name}")
        return types.GetPromptResult(description=f"Kraftly agent skill: {name}", messages=[
            types.PromptMessage(role="user", content=types.TextContent(type="text", text=body))])

    return server
