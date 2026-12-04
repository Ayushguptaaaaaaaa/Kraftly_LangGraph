"""RAG retrievers (LangChain BaseRetriever implementations).

* KeywordRetriever - BM25 (rank-bm25). Finds exact terms such as "HUID", "916", "Pitru Paksha", "CGST".
* HybridRetriever  - runs several retrievers (keyword + vector) and merges their rankings with Reciprocal Rank
                     Fusion: score(d) = sum over retrievers of 1 / (rrf_k + rank). Documents found by both
                     rank highest. Each result records its fused score and which retrievers matched it.

Both are Runnables, so they can be used with .invoke(), in chains, or wrapped as tools.
"""
from __future__ import annotations

import logging
import re
from collections.abc import Callable
from typing import Any

from langchain_core.callbacks import CallbackManagerForRetrieverRun
from langchain_core.documents import Document
from langchain_core.retrievers import BaseRetriever
from pydantic import ConfigDict, PrivateAttr

log = logging.getLogger("app.rag")
_TOKEN = re.compile(r"[a-z0-9]+")
_STOP = {"the", "a", "an", "and", "or", "of", "to", "in", "on", "for", "is", "are", "be", "it", "with", "as", "by",
         "at", "this", "that", "from", "my", "i", "me", "what", "how", "do", "does", "should", "which", "who",
         "can", "you", "your", "we", "our", "there", "when", "why", "about", "any", "if", "not", "no"}


def tokenize(text: str) -> list[str]:
    out = []
    for w in _TOKEN.findall(text.lower()):
        if w in _STOP:
            continue
        if len(w) > 4 and w.endswith("s"):  # tiny stemmer: bangles -> bangle
            w = w[:-1]
        out.append(w)
    return out


class KeywordRetriever(BaseRetriever):
    """BM25 keyword retrieval over a fixed list of documents (title and section are indexed too).

    `visible` hides documents before ranking (e.g. other shops' reports); `with_filter` returns a copy that shares
    the BM25 index."""

    docs: list[Document]
    k: int = 10
    visible: Callable[[Document], bool] | None = None
    _bm25: Any = PrivateAttr(default=None)

    def with_filter(self, visible: Callable[[Document], bool]) -> KeywordRetriever:
        return self.model_copy(update={"visible": visible})

    def model_post_init(self, __context: Any) -> None:
        from rank_bm25 import BM25Okapi

        corpus = [tokenize(f"{d.metadata.get('title', '')} {d.metadata.get('section', '')} {d.page_content}")
                  for d in self.docs]
        self._bm25 = BM25Okapi(corpus) if corpus else None

    def _get_relevant_documents(self, query: str, *, run_manager: CallbackManagerForRetrieverRun) -> list[Document]:
        tokens = tokenize(query)
        if self._bm25 is None or not tokens:
            return []
        scores = self._bm25.get_scores(tokens)
        order = [i for i in sorted(range(len(scores)), key=lambda i: -scores[i])
                 if scores[i] > 0 and (self.visible is None or self.visible(self.docs[i]))]
        return [self.docs[i] for i in order[: self.k]]


class HybridRetriever(BaseRetriever):
    """Reciprocal Rank Fusion of named retrievers, with optional filters on metadata["kind"] and on visibility."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    retrievers: dict[str, BaseRetriever]
    k: int = 4
    kinds: list[str] | None = None
    visible: Callable[[Document], bool] | None = None
    rrf_k: int = 60
    on_error: Callable[[str], None] | None = None

    def _get_relevant_documents(self, query: str, *, run_manager: CallbackManagerForRetrieverRun) -> list[Document]:
        ranks: dict[str, dict[str, int]] = {}
        docs: dict[str, Document] = {}
        for name, retriever in self.retrievers.items():
            try:
                found = retriever.invoke(query, config={"callbacks": run_manager.get_child(name)})
            except Exception as e:  # noqa: BLE001 - e.g. embedding quota: the other retrievers still answer
                log.warning("Retriever %s failed: %s", name, e)
                if self.on_error:
                    self.on_error(f"{type(e).__name__}: {str(e)[:200]}")
                continue
            for rank, d in enumerate(found):
                doc_id = d.metadata.get("id") or d.page_content[:80]
                ranks.setdefault(doc_id, {})[name] = rank
                docs.setdefault(doc_id, d)
        fused = []
        for doc_id, by_retriever in ranks.items():
            d = docs[doc_id]
            if self.kinds and d.metadata.get("kind") not in self.kinds:
                continue
            if self.visible is not None and not self.visible(d):
                continue
            score = sum(1.0 / (self.rrf_k + r + 1) for r in by_retriever.values())
            fused.append(Document(page_content=d.page_content, id=doc_id, metadata={
                **d.metadata, "score": round(score, 4), "matched": sorted(by_retriever)}))
        fused.sort(key=lambda d: -d.metadata["score"])
        return fused[: self.k]
