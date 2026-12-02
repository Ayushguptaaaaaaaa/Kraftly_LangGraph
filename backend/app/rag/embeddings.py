"""Embeddings for the RAG knowledge base.

* Gemini embeddings (GoogleGenerativeAIEmbeddings) when an API key is set: real semantic search.
* LocalHashEmbeddings otherwise (tests, offline, mock mode, or Gemini quota exhausted): a deterministic
  hashing-trick bag of words + bigrams. Not semantic, but good enough to keep retrieval working with no network.
"""
from __future__ import annotations

import hashlib
import math
import re

from langchain_core.embeddings import Embeddings

from app.core.config import get_settings

TOKEN = re.compile(r"[a-z0-9]+")
STOP = {"the", "a", "an", "and", "or", "of", "to", "in", "on", "for", "is", "are", "be", "it", "with", "as", "by",
        "at", "this", "that", "from", "my", "i", "me", "what", "how", "do", "does", "should", "which", "who"}


class LocalHashEmbeddings(Embeddings):
    """Hashing-trick embeddings (unigrams + bigrams, sublinear tf, L2-normalised). No API calls."""

    def __init__(self, dims: int = 384) -> None:
        self.dims = dims

    def _vec(self, text: str) -> list[float]:
        words = [w for w in TOKEN.findall(text.lower()) if w not in STOP]
        grams = words + [f"{a}_{b}" for a, b in zip(words, words[1:], strict=False)]
        v = [0.0] * self.dims
        counts: dict[str, int] = {}
        for g in grams:
            counts[g] = counts.get(g, 0) + 1
        for g, c in counts.items():
            h = int(hashlib.md5(g.encode()).hexdigest(), 16)
            v[h % self.dims] += (1 if (h >> 8) & 1 else -1) * (1 + math.log(c))
        norm = math.sqrt(sum(x * x for x in v)) or 1.0
        return [x / norm for x in v]

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self._vec(t) for t in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._vec(text)


def get_embeddings() -> tuple[Embeddings, str]:
    """Return (embeddings, provider_name). The provider name keys the vector collection, so switching between
    Gemini and local embeddings never mixes vectors of different sizes."""
    s = get_settings()
    if s.api_key and not s.LLM_MOCK_MODE and not s.RAG_LOCAL_EMBEDDINGS:
        try:
            from langchain_google_genai import GoogleGenerativeAIEmbeddings

            return GoogleGenerativeAIEmbeddings(model=s.EMBEDDING_MODEL, google_api_key=s.api_key), "gemini"
        except Exception:  # pragma: no cover - package/config problem: stay offline
            pass
    return LocalHashEmbeddings(), "local"
