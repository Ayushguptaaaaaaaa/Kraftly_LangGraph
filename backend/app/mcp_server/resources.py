"""MCP resources: the knowledge documents behind RAG, readable by any MCP client.

    kraftly://knowledge/<file>.md   (text/markdown)

Resources are application-controlled context: a client (or its user) chooses to attach them, unlike tools,
which the model calls itself.
"""
from __future__ import annotations

from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.resources import FileResource

from app.rag.ingest import KNOWLEDGE_DIR

URI_PREFIX = "kraftly://knowledge/"


def register(mcp: FastMCP) -> None:
    for f in sorted(KNOWLEDGE_DIR.glob("*.md")):
        mcp.add_resource(FileResource(
            uri=f"{URI_PREFIX}{f.name}", path=f.resolve(), name=f.stem, title=f.stem.replace("_", " ").capitalize(),
            description="Jewellery trade knowledge used by the AI accountant (RAG corpus)", mime_type="text/markdown"))
