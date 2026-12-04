"""The knowledge base the agents use: corpus + indexes + hybrid retriever, kept up to date as reports arrive.

    ingest.load_corpus() ─► KeywordRetriever (BM25) ─┐
                         └► Chroma vector store ─────┴─► HybridRetriever (RRF) ─► top-k chunks with sources

Consumers: the insights specialists (role-specific queries, app/ai/graphs/insights), the chat knowledge and
purchasing specialists (app/ai/graphs/chat) and the `search_knowledge` MCP tool. If the vector index cannot be
built (no API key, quota, Chroma error) keyword retrieval keeps working.
"""
from __future__ import annotations

import logging
import threading

from langchain_core.documents import Document

from app.core.config import get_settings
from app.core.tenant import current_shop_id
from app.rag import ingest, vectorstore
from app.rag.retriever import HybridRetriever, KeywordRetriever

log = logging.getLogger("app.rag")
VECTOR_CANDIDATES = 10   # how many candidates each retriever contributes to the fusion


class KnowledgeBase:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self.docs: dict[str, Document] = {}
        self._keyword: KeywordRetriever | None = None
        self._store = None
        self.provider: str | None = None
        self.dense_ready = False
        self.last_error: str | None = None

    # ------------------------------------------------------------------ indexing
    def ensure_loaded(self) -> None:
        with self._lock:
            if not self.docs:
                self.docs = {d.metadata["id"]: d for d in ingest.load_corpus()}
                self._keyword = KeywordRetriever(docs=list(self.docs.values()), k=VECTOR_CANDIDATES)

    def build_vector_index(self) -> None:
        """Embed the corpus into the vector store (once; persisted)."""
        self.ensure_loaded()
        with self._lock:
            if self.dense_ready:
                return
            try:
                self._store, self.provider = vectorstore.open_vector_store(list(self.docs.values()))
                self.dense_ready, self.last_error = True, None
                log.info("RAG vector index ready (%s embeddings, %d chunks)", self.provider, len(self.docs))
            except Exception as e:  # noqa: BLE001 - keep keyword retrieval working
                self._record_error(f"{type(e).__name__}: {str(e)[:200]}")
                log.warning("RAG vector index unavailable, using keyword search only: %s", self.last_error)

    def add_documents(self, docs: list[Document | None]) -> None:
        """Add (or replace) documents in both indexes, e.g. a finished insights report."""
        self.ensure_loaded()
        docs = [d for d in docs if d is not None]
        if not docs:
            return
        with self._lock:
            for d in docs:
                self.docs[d.metadata["id"]] = d
            self._keyword = KeywordRetriever(docs=list(self.docs.values()), k=VECTOR_CANDIDATES)
            if self._store is not None:
                try:
                    vectorstore.upsert(self._store, docs)
                except Exception as e:  # noqa: BLE001
                    self._record_error(f"{type(e).__name__}: {str(e)[:200]}")

    def index_reports(self, db, limit: int = 200) -> int:
        """Index recent finished reports (of every shop when called in system scope); each keeps its shop_id."""
        from app.models import InsightRun
        from app.models.enums import RunStatus

        runs = (db.query(InsightRun).filter(InsightRun.status.in_([RunStatus.COMPLETE, RunStatus.PARTIAL]))
                .order_by(InsightRun.id.desc()).limit(limit).all())
        docs = [d for d in (ingest.report_document(r) for r in runs) if d]
        self.add_documents(docs)
        return len(docs)

    def _record_error(self, message: str) -> None:
        self.last_error = message

    # ------------------------------------------------------------------ retrieval
    def as_retriever(self, k: int | None = None, kinds: list[str] | None = None) -> HybridRetriever:
        """Retriever for the current shop: shared trade knowledge plus this shop's own reports only."""
        self.ensure_loaded()
        shop = current_shop_id()

        def visible(d: Document) -> bool:
            owner = d.metadata.get("shop_id")
            return owner is None or owner == shop

        retrievers = {"bm25": self._keyword.with_filter(visible)}
        if self._store is not None:
            where = {"$or": [{"kind": "knowledge"}, {"shop_id": shop}]} if shop is not None else {"kind": "knowledge"}
            retrievers["vector"] = self._store.as_retriever(search_kwargs={"k": VECTOR_CANDIDATES, "filter": where})
        return HybridRetriever(retrievers=retrievers, k=k or get_settings().RAG_TOP_K, kinds=kinds, visible=visible,
                               on_error=self._record_error)

    def search(self, query: str, k: int | None = None, kinds: list[str] | None = None) -> list[Document]:
        """Hybrid retrieval. Each document's metadata has source, title, section, kind, score and matched.

        Not traced while a PII vault is active: past reports hold real customer names (the agents get the
        retrieved text masked, and that masked prompt is what a trace shows)."""
        from app.ai import tracing
        from app.ai.guardrails import pii

        if pii.current() is not None:
            with tracing.paused():
                return self.as_retriever(k, kinds).invoke(query)
        return self.as_retriever(k, kinds).invoke(query)

    def context(self, query: str, k: int | None = None, kinds: list[str] | None = None) -> str:
        """Retrieved chunks formatted for an agent prompt, with numbered sources to cite."""
        return format_docs(self.search(query, k, kinds)) or "(no matching knowledge)"

    def status(self) -> dict:
        return {"documents": len(self.docs), "vector_index": self.dense_ready, "embeddings": self.provider or "none",
                "retrieval": "hybrid (BM25 + vector, RRF)" if self.dense_ready else "keyword (BM25)",
                "last_error": self.last_error}


def format_docs(docs: list[Document]) -> str:
    """[1] Title › Section (source)\\n text ... - the agents cite these numbers."""
    parts = []
    for n, d in enumerate(docs, start=1):
        m = d.metadata
        section = f" › {m['section']}" if m.get("section") and m.get("section") != m.get("title") else ""
        parts.append(f"[{n}] {m.get('title', '')}{section} ({m.get('source', '')})\n{d.page_content}")
    return "\n\n".join(parts)


_KBS: dict[str, KnowledgeBase] = {}
_KB_LOCK = threading.Lock()


def get_kb() -> KnowledgeBase:
    """One knowledge base per database (tests use a fresh database each time)."""
    s = get_settings()
    key = f"{s.DATABASE_URL}|{s.DATABASE_SCHEMA}|{s.RAG_DIR}|{s.LLM_MOCK_MODE}"
    with _KB_LOCK:
        if key not in _KBS:
            _KBS[key] = KnowledgeBase()
        return _KBS[key]


def warm_up() -> None:
    """Startup (background thread): load the corpus, build the vector index, index recent reports."""
    from app.core.database import SessionLocal

    kb = get_kb()
    kb.build_vector_index()
    try:
        with SessionLocal() as db:
            kb.index_reports(db)
    except Exception as e:  # noqa: BLE001
        log.warning("Could not index past reports: %s", e)


def search_payload(query: str, k: int = 4, kind: str | None = None) -> dict:
    """What the `search_knowledge` MCP tool returns."""
    kb = get_kb()
    if not kb.dense_ready:
        kb.build_vector_index()
    docs = kb.search(query, k=max(1, min(int(k or 4), 8)), kinds=[kind] if kind else None)
    keep = ("source", "title", "section", "kind", "score", "matched")
    return {"query": query, "retrieval": kb.status()["retrieval"],
            "results": [{**{f: d.metadata.get(f) for f in keep}, "text": d.page_content} for d in docs]}
