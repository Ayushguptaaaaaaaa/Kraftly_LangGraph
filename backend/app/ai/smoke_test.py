"""Check Gemini access through LangChain: `python -m app.ai.smoke_test` (add --fallback for the light model only).

Calls the chat model(s) once and the embedding model once, and prints what works.
"""
from __future__ import annotations

import sys
import time

from app.core.config import export_ai_env, get_settings


def main() -> int:
    s = get_settings()
    export_ai_env(s)
    if not s.api_key:
        print("No GEMINI_API_KEY in backend/.env")
        return 1
    from app.ai.agents.base import message_text
    from app.ai.llm import model_manager

    kinds = ["fallback"] if "--fallback" in sys.argv else ["primary", "fallback", "chat"]
    ok = True
    for kind in kinds:
        t0 = time.time()
        try:
            out = model_manager.get_llm(kind).invoke("Reply with exactly: OK")
            print(f"{kind:9} {model_manager.model_name(kind):28} OK in {time.time() - t0:.1f}s: {message_text(out.content)[:40]!r}")
        except Exception as e:  # noqa: BLE001
            ok = False
            print(f"{kind:9} {model_manager.model_name(kind):28} FAILED: {str(e)[:160]}")
    try:
        from app.rag.embeddings import get_embeddings

        emb, provider = get_embeddings()
        vec = emb.embed_query("22K gold necklace")
        print(f"embeddings {provider} ({s.EMBEDDING_MODEL}): {len(vec)} dimensions")
    except Exception as e:  # noqa: BLE001
        ok = False
        print(f"embeddings FAILED: {str(e)[:160]}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
