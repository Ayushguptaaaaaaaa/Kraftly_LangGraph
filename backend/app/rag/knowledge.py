"""RAG knowledge base for the AI agents.

Corpus
  * backend/knowledge/*.md: jewellery trade knowledge (metals, purity, GST, imitation jewellery, seasons,
    inventory and purchasing, customers and regions) and the Kraftly user guide.
  * Past AI insight reports (one document per report): the agents' long-term memory
    ("what did last month's report say?").

Pipeline
  load → split by markdown headings → chunk (900 chars, 120 overlap) → index twice:
    1. BM25 keyword index (rank-bm25), exact terms such as "HUID", "916", "Pitru Paksha";
    2. Chroma vector store with Gemini embeddings, meaning ("when do people avoid buying gold?").
  Query → both retrievers → Reciprocal Rank Fusion (k=60) → top-k chunks with their source.

Degrades gracefully: no API key / quota exhausted / Chroma unavailable → BM25 (and local hashing
embeddings) keep retrieval working.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import threading
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from langchain_core.documents import Document
from langchain_text_splitters import MarkdownHeaderTextSplitter, RecursiveCharacterTextSplitter

from app.core.config import BACKEND_DIR, get_settings
from app.rag.embeddings import get_embeddings

log = logging.getLogger("app.rag")
KNOWLEDGE_DIR = BACKEND_DIR / "knowledge"
TOKEN = re.compile(r"[a-z0-9]+")
STOP = {"the", "a", "an", "and", "or", "of", "to", "in", "on", "for", "is", "are", "be", "it", "with", "as", "by",
        "at", "this", "that", "from", "my", "i", "me", "what", "how", "do", "does", "should", "which", "who",
        "can", "you", "your", "we", "our", "there", "when", "why", "about", "any", "if", "not", "no"}
RRF_K = 60


def _tokens(text: str) -> list[str]:
    out = []
    for w in TOKEN.findall(text.lower()):
        if w in STOP:
            continue
        if len(w) > 4 and w.endswith("s"):  # tiny stemmer: bangles -> bangle
            w = w[:-1]
        out.append(w)
    return out


def _doc_id(*parts: str) -> str:
    return hashlib.sha1("|".join(parts).encode()).hexdigest()[:16]


def load_static_docs() -> list[Document]:
    headers = MarkdownHeaderTextSplitter([("#", "title"), ("##", "section")], strip_headers=False)
    chunker = RecursiveCharacterTextSplitter(chunk_size=900, chunk_overlap=120)
    docs: list[Document] = []
    for f in sorted(KNOWLEDGE_DIR.glob("*.md")):
        for part in headers.split_text(f.read_text(encoding="utf-8")):
            for i, chunk in enumerate(chunker.split_text(part.page_content)):
                meta = {"source": f.name, "kind": "knowledge", "title": part.metadata.get("title", ""),
                        "section": part.metadata.get("section", "")}
                meta["id"] = _doc_id(f.name, meta["section"], str(i), chunk[:40])
                docs.append(Document(page_content=chunk, metadata=meta))
    return docs


def report_doc(run: Any) -> Document | None:
    """One document per finished insights report (agents' memory of earlier analyses)."""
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
        "section": str(run.created_at)[:10], "id": f"report-{run.id}"})


@dataclass
class Hit:
    id: str
    text: str
    source: str
    title: str
    section: str
    kind: str
    score: float
    matched: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {"source": self.source, "title": self.title, "section": self.section, "kind": self.kind,
                "score": round(self.score, 4), "matched": self.matched, "text": self.text}


class KnowledgeBase:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self.docs: dict[str, Document] = {}
        self._bm25 = None
        self._bm25_ids: list[str] = []
        self._store = None
        self.provider: str | None = None
        self.dense_ready = False
        self.last_error: str | None = None

    # ------------------------------------------------------------------ indexing
    def ensure_loaded(self) -> None:
        with self._lock:
            if not self.docs:
                for d in load_static_docs():
                    self.docs[d.metadata["id"]] = d
                self._rebuild_bm25()

    def _rebuild_bm25(self) -> None:
        from rank_bm25 import BM25Okapi

        self._bm25_ids = list(self.docs)
        corpus = [_tokens(self.docs[i].metadata.get("title", "") + " " + self.docs[i].metadata.get("section", "")
                          + " " + self.docs[i].page_content) for i in self._bm25_ids]
        self._bm25 = BM25Okapi(corpus) if corpus else None

    def _fingerprint(self, model: str) -> str:
        static = sorted((i, d.page_content) for i, d in self.docs.items() if d.metadata.get("kind") == "knowledge")
        return hashlib.sha1(json.dumps([model, static]).encode()).hexdigest()

    def build_vector_index(self) -> None:
        """Embed the corpus into Chroma (persisted; rebuilt only when the documents or the model change)."""
        self.ensure_loaded()
        with self._lock:
            if self.dense_ready:
                return
            try:
                import chromadb
                from chromadb.config import Settings as ChromaSettings
                from langchain_chroma import Chroma

                s = get_settings()
                emb, provider = get_embeddings()
                base = s.rag_dir
                chroma_settings = ChromaSettings(anonymized_telemetry=False, allow_reset=True)
                if base:
                    path = base / provider
                    path.mkdir(parents=True, exist_ok=True)
                    client = chromadb.PersistentClient(path=str(path), settings=chroma_settings)
                    name = f"kraftly_{provider}"
                else:
                    path = None
                    client = chromadb.EphemeralClient(settings=chroma_settings)
                    name = f"kraftly_{provider}_{uuid.uuid4().hex[:8]}"
                store = Chroma(client=client, collection_name=name, embedding_function=emb,
                               collection_metadata={"hnsw:space": "cosine"})
                fp = self._fingerprint(s.EMBEDDING_MODEL if provider == "gemini" else "local-hash")
                fp_file = path / "fingerprint.txt" if path else None
                if not fp_file or not fp_file.exists() or fp_file.read_text() != fp:
                    try:
                        store.delete_collection()
                    except Exception:  # noqa: BLE001
                        pass
                    store = Chroma(client=client, collection_name=name, embedding_function=emb,
                                   collection_metadata={"hnsw:space": "cosine"})
                    docs = list(self.docs.values())
                    store.add_documents(docs, ids=[d.metadata["id"] for d in docs])
                    if fp_file:
                        fp_file.write_text(fp)
                else:  # static docs unchanged; make sure memory documents are there too
                    self._upsert(store, [d for d in self.docs.values() if d.metadata.get("kind") != "knowledge"])
                self._store, self.provider, self.dense_ready, self.last_error = store, provider, True, None
                log.info("RAG vector index ready (%s embeddings, %d chunks)", provider, len(self.docs))
            except Exception as e:  # noqa: BLE001 - keep keyword retrieval working
                self.last_error = f"{type(e).__name__}: {str(e)[:200]}"
                log.warning("RAG vector index unavailable, using keyword search only: %s", self.last_error)

    @staticmethod
    def _upsert(store, docs: list[Document]) -> None:
        if docs:
            ids = [d.metadata["id"] for d in docs]
            try:
                store.delete(ids=ids)
            except Exception:  # noqa: BLE001
                pass
            store.add_documents(docs, ids=ids)

    def add_documents(self, docs: list[Document]) -> None:
        self.ensure_loaded()
        docs = [d for d in docs if d is not None]
        if not docs:
            return
        with self._lock:
            for d in docs:
                self.docs[d.metadata["id"]] = d
            self._rebuild_bm25()
            if self._store is not None:
                try:
                    self._upsert(self._store, docs)
                except Exception as e:  # noqa: BLE001
                    self.last_error = f"{type(e).__name__}: {str(e)[:200]}"

    def index_reports(self, db, limit: int = 24) -> int:
        from app.models import InsightRun
        from app.models.enums import RunStatus

        runs = (db.query(InsightRun).filter(InsightRun.status.in_([RunStatus.COMPLETE, RunStatus.PARTIAL]))
                .order_by(InsightRun.id.desc()).limit(limit).all())
        docs = [report_doc(r) for r in runs]
        self.add_documents([d for d in docs if d])
        return len([d for d in docs if d])

    # ------------------------------------------------------------------ retrieval
    def search(self, query: str, k: int | None = None, kinds: list[str] | None = None) -> list[Hit]:
        """Hybrid retrieval: BM25 + vector similarity fused with Reciprocal Rank Fusion."""
        self.ensure_loaded()
        k = k or get_settings().RAG_TOP_K
        ranks: dict[str, dict[str, int]] = {}
        toks = _tokens(query)
        if self._bm25 is not None and toks:
            scores = self._bm25.get_scores(toks)
            order = sorted(range(len(scores)), key=lambda i: -scores[i])
            for r, i in enumerate([i for i in order if scores[i] > 0][:10]):
                ranks.setdefault(self._bm25_ids[i], {})["bm25"] = r
        if self._store is not None:
            try:
                for r, (doc, _dist) in enumerate(self._store.similarity_search_with_score(query, k=10)):
                    ranks.setdefault(doc.metadata.get("id"), {})["vector"] = r
            except Exception as e:  # noqa: BLE001 - e.g. embedding quota: BM25 still answers
                self.last_error = f"{type(e).__name__}: {str(e)[:200]}"
        hits = []
        for doc_id, rk in ranks.items():
            d = self.docs.get(doc_id)
            if d is None or (kinds and d.metadata.get("kind") not in kinds):
                continue
            score = sum(1.0 / (RRF_K + r + 1) for r in rk.values())
            m = d.metadata
            hits.append(Hit(doc_id, d.page_content, m.get("source", ""), m.get("title", ""), m.get("section", ""),
                            m.get("kind", ""), score, sorted(rk)))
        hits.sort(key=lambda h: -h.score)
        return hits[:k]

    def context(self, query: str, k: int | None = None, kinds: list[str] | None = None) -> str:
        """Retrieved chunks formatted for an agent prompt, with numbered sources to cite."""
        hits = self.search(query, k, kinds)
        if not hits:
            return "(no matching knowledge)"
        return "\n\n".join(f"[{n}] {h.title}{' › ' + h.section if h.section and h.section != h.title else ''} "
                           f"({h.source})\n{h.text}" for n, h in enumerate(hits, start=1))

    def status(self) -> dict:
        return {"documents": len(self.docs), "vector_index": self.dense_ready, "embeddings": self.provider or "none",
                "retrieval": "hybrid (BM25 + vector, RRF)" if self.dense_ready else "keyword (BM25)",
                "last_error": self.last_error}


_KBS: dict[str, KnowledgeBase] = {}
_KB_LOCK = threading.Lock()


def get_kb() -> KnowledgeBase:
    """One knowledge base per database (tests use a fresh DB each time)."""
    s = get_settings()
    key = f"{s.database_url}|{s.RAG_DIR}|{s.LLM_MOCK_MODE}"
    with _KB_LOCK:
        if key not in _KBS:
            _KBS[key] = KnowledgeBase()
        return _KBS[key]


def warm_up() -> None:
    """Startup: load docs, build the vector index and index recent reports (runs in a background thread)."""
    from app.core.database import SessionLocal

    kb = get_kb()
    kb.build_vector_index()
    try:
        with SessionLocal() as db:
            kb.index_reports(db)
    except Exception as e:  # noqa: BLE001
        log.warning("Could not index past reports: %s", e)


def search_json(query: str, k: int = 4, kind: str | None = None) -> str:
    kb = get_kb()
    if not kb.dense_ready:
        kb.build_vector_index()
    hits = kb.search(query, k=max(1, min(int(k or 4), 8)), kinds=[kind] if kind else None)
    return json.dumps({"query": query, "retrieval": kb.status()["retrieval"],
                       "results": [h.as_dict() for h in hits]}, ensure_ascii=False)
