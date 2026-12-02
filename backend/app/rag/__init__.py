"""Retrieval-augmented generation (RAG): ingest -> embeddings -> vector store -> hybrid retriever -> knowledge base."""
from app.rag.knowledge_base import KnowledgeBase, format_docs, get_kb, search_payload, warm_up

__all__ = ["KnowledgeBase", "format_docs", "get_kb", "search_payload", "warm_up"]
