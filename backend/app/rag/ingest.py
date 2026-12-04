"""RAG ingestion: load the corpus and split it into chunks.

Corpus
  * backend/knowledge/*.md - jewellery trade knowledge (metals and purity, GST and billing, imitation jewellery,
    seasons and festivals, inventory and purchasing, customers and regions) and the Kraftly user guide;
  * finished AI insight reports, one document each - the agents' long-term memory.

Splitting: MarkdownHeaderTextSplitter keeps each chunk inside one section (title and section go into the
metadata), then RecursiveCharacterTextSplitter cuts long sections into ~1000-character chunks with overlap.
"""
from __future__ import annotations

import hashlib
from typing import Any

from langchain_core.documents import Document
from langchain_text_splitters import MarkdownHeaderTextSplitter, RecursiveCharacterTextSplitter

from app.core.config import BACKEND_DIR

KNOWLEDGE_DIR = BACKEND_DIR / "knowledge"
CHUNK_SIZE = 1000
CHUNK_OVERLAP = 200


def doc_id(*parts: str) -> str:
    return hashlib.sha1("|".join(parts).encode()).hexdigest()[:16]


def load_knowledge_documents() -> list[Document]:
    """One Document per knowledge file."""
    return [Document(page_content=f.read_text(encoding="utf-8"), metadata={"source": f.name, "kind": "knowledge"})
            for f in sorted(KNOWLEDGE_DIR.glob("*.md"))]


def split_documents(docs: list[Document]) -> list[Document]:
    """Section-aware chunks with metadata: source, kind, title, section and a stable id."""
    headers = MarkdownHeaderTextSplitter([("#", "title"), ("##", "section")], strip_headers=False)
    chunker = RecursiveCharacterTextSplitter(chunk_size=CHUNK_SIZE, chunk_overlap=CHUNK_OVERLAP)
    chunks: list[Document] = []
    for doc in docs:
        for part in headers.split_text(doc.page_content):
            for i, text in enumerate(chunker.split_text(part.page_content)):
                meta = {**doc.metadata, "title": part.metadata.get("title", ""),
                        "section": part.metadata.get("section", "")}
                meta["id"] = doc_id(meta["source"], meta["section"], str(i), text[:40])
                chunks.append(Document(page_content=text, metadata=meta))
    return chunks


def load_corpus() -> list[Document]:
    return split_documents(load_knowledge_documents())


def report_document(run: Any) -> Document | None:
    """One document per finished insights report (so chat and later runs can recall earlier analyses)."""
    r = run.report or {}
    if not r.get("headline"):
        return None
    actions = "; ".join(f"{a.get('title')} ({a.get('priority', '').lower()})" for a in r.get("recommended_actions", []))
    text = (f"AI insights report for {run.period_label} (generated {str(run.created_at)[:10]}). "
            f"Headline: {r.get('headline')}. Conclusion: {r.get('conclusion', '')} "
            f"Recommended actions: {actions}. What is selling: {r.get('whats_selling', '')} "
            f"What is not selling: {r.get('whats_not_selling', '')} Money: {r.get('money_view', '')} "
            f"Customers: {r.get('customers_view', '')} Risks: {r.get('risks', '')}")
    return Document(page_content=text, metadata={
        "source": f"insights-report-{run.id}", "kind": "report", "title": f"Insights report · {run.period_label}",
        "section": str(run.created_at)[:10], "id": f"report-{run.id}",
        "shop_id": run.shop_id})   # reports are private to their shop; trade knowledge has no shop_id
