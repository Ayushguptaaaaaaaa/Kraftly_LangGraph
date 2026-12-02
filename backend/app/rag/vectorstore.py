"""RAG vector store: Chroma with Gemini (or local) embeddings.

Persisted under RAG_DIR/<provider>/ so each embedding model keeps its own vectors. The corpus is re-embedded only
when the knowledge documents or the embedding model change (a fingerprint file records what was embedded).
With RAG_DIR empty (tests) the store lives in memory.
"""
from __future__ import annotations

import hashlib
import json
import uuid

from langchain_core.documents import Document

from app.core.config import get_settings
from app.rag.embeddings import get_embeddings


def _fingerprint(model: str, docs: list[Document]) -> str:
    static = sorted((d.metadata["id"], d.page_content) for d in docs if d.metadata.get("kind") == "knowledge")
    return hashlib.sha1(json.dumps([model, static]).encode()).hexdigest()


def upsert(store, docs: list[Document]) -> None:
    """Add or replace documents by id."""
    if not docs:
        return
    ids = [d.metadata["id"] for d in docs]
    try:
        store.delete(ids=ids)
    except Exception:  # noqa: BLE001 - ids not there yet
        pass
    store.add_documents(docs, ids=ids)


def open_vector_store(docs: list[Document]):
    """Return (Chroma store containing `docs`, provider name)."""
    import chromadb
    from chromadb.config import Settings as ChromaSettings
    from langchain_chroma import Chroma

    s = get_settings()
    embeddings, provider = get_embeddings()
    chroma_settings = ChromaSettings(anonymized_telemetry=False, allow_reset=True)
    if s.rag_dir:
        path = s.rag_dir / provider
        path.mkdir(parents=True, exist_ok=True)
        client = chromadb.PersistentClient(path=str(path), settings=chroma_settings)
        name, fp_file = f"kraftly_{provider}", path / "fingerprint.txt"
    else:
        client = chromadb.EphemeralClient(settings=chroma_settings)
        name, fp_file = f"kraftly_{provider}_{uuid.uuid4().hex[:8]}", None

    def collection():
        return Chroma(client=client, collection_name=name, embedding_function=embeddings,
                      collection_metadata={"hnsw:space": "cosine"})

    store = collection()
    fp = _fingerprint(s.EMBEDDING_MODEL if provider == "gemini" else "local-hash", docs)
    if fp_file is None or not fp_file.exists() or fp_file.read_text() != fp:
        store.delete_collection()          # corpus or model changed: embed everything again
        store = collection()
        store.add_documents(docs, ids=[d.metadata["id"] for d in docs])
        if fp_file is not None:
            fp_file.write_text(fp)
    else:                                  # knowledge unchanged: only make sure the report memory is there
        upsert(store, [d for d in docs if d.metadata.get("kind") != "knowledge"])
    return store, provider
