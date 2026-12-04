"""LangSmith tracing for chat answers and insights runs, privacy first.

Off unless LANGSMITH_TRACING=true and LANGSMITH_API_KEY is set. Tracing is switched on per run with
`with tracing.trace("chat", shop_id=...)` (LangChain's tracing context), never globally, so each chat answer or
insights run is one trace tree: graph nodes, agents, model calls and MCP tool calls.

What a trace can contain:
* prompts and tool results as the model saw them: customer names already masked (guardrails.pii), and the
  insights facts pack is masked where it enters the graph;
* never the knowledge-base search itself (`paused()`): past reports there hold real names;
* a last redaction pass on every run's inputs and outputs (`redact`): names of the request's vault, phone
  numbers, emails and ID numbers.
"""
from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from functools import lru_cache
from typing import Any

from app.core.config import get_settings

log = logging.getLogger("app.ai.tracing")


def enabled() -> bool:
    s = get_settings()
    return bool(s.LANGSMITH_TRACING and s.LANGSMITH_API_KEY.get_secret_value())


def redact(data: Any) -> Any:
    """Masks customer names (when a request vault is active) and removes contact details / ID numbers."""
    from app.ai.guardrails import pii

    vault = pii.current()
    if vault:
        before = vault.masked
        data = vault.mask_obj(data)
        vault.masked = before          # the guardrail counters measure prompts, not trace copies
    return _scrub(data)


def _scrub(x: Any) -> Any:
    from app.ai.guardrails.pii import scrub

    if isinstance(x, str):
        return scrub(x, count=False)
    if isinstance(x, dict):
        return {k: _scrub(v) for k, v in x.items()}
    if isinstance(x, list | tuple):
        return [_scrub(v) for v in x]
    return x


@lru_cache
def client():
    from langsmith import Client

    s = get_settings()
    return Client(api_key=s.LANGSMITH_API_KEY.get_secret_value(), api_url=s.LANGSMITH_ENDPOINT or None,
                  hide_inputs=redact, hide_outputs=redact)


@contextmanager
def trace(kind: str, *, shop_id: int | None = None, tags: list[str] | None = None) -> Iterator[None]:
    """Trace everything inside to LangSmith (no-op when tracing is off). Tags carry ids, never names."""
    if not enabled():
        yield
        return
    from langchain_core.tracers.context import tracing_v2_enabled

    all_tags = [kind, *([f"shop-{shop_id}"] if shop_id else []), *(tags or [])]
    with tracing_v2_enabled(project_name=get_settings().LANGSMITH_PROJECT, client=client(), tags=all_tags):
        yield


@contextmanager
def paused() -> Iterator[None]:
    """Run something untraced inside a traced run (e.g. knowledge search over reports with real names)."""
    from langchain_core.tracers.context import tracing_v2_callback_var

    token = tracing_v2_callback_var.set(None)
    try:
        yield
    finally:
        tracing_v2_callback_var.reset(token)
