"""run_agent_step: one AI step with primary model → fallback model → rule-based fallback. Never raises.

`work(llm, callbacks)` is an async function that runs one or more LangGraph agents with the given LangChain chat
model and returns the step's output models. The runner handles job progress, model fallback, retries on bad
JSON, cooldowns on quota / overload errors, and the final rule-based fallback (exact numbers, simple wording).
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import Awaitable, Callable
from typing import Any

from langchain_core.callbacks import BaseCallbackHandler
from pydantic import BaseModel, ValidationError

from app.ai.llm import model_manager
from app.ai.tools import FRIENDLY
from app.services import job_service

log = logging.getLogger("app.ai.runner")
FRIENDLY.setdefault("search_knowledge", "Searching the jewellery knowledge base…")


class ToolEvents(BaseCallbackHandler):
    """Shows "Looking up design details…" style progress in the UI whenever an agent calls an MCP tool."""

    def __init__(self, job_id: str | None) -> None:
        self.job_id = job_id

    def on_tool_start(self, serialized: dict[str, Any] | None, input_str: str, **kwargs: Any) -> None:
        if not self.job_id:
            return
        name = (serialized or {}).get("name") or kwargs.get("name") or ""
        try:
            job_service.tool_event(self.job_id, FRIENDLY.get(str(name), "Looking up data…"))
        except Exception:  # pragma: no cover
            pass


def root_cause(e: BaseException) -> BaseException:
    """First leaf exception of an ExceptionGroup (anyio task groups wrap errors raised inside MCP sessions)."""
    while isinstance(e, BaseExceptionGroup) and e.exceptions:
        e = e.exceptions[0]
    return e


def run_agent_step(
    *,
    job_id: str | None,
    step_keys: list[str],
    work: Callable[[Any, list], Awaitable[list[BaseModel]]],
    fallback: Callable[[], list[BaseModel]],
    kinds: list[str] | None = None,
    retries: int = 2,
) -> tuple[list[BaseModel], str]:
    """Returns (outputs, model_used). model_used is the model name or "rule-based"."""
    for k in step_keys[:1]:
        if job_id:
            job_service.update_step(job_id, k, "RUNNING")

    def finish(outputs, model_used, note=None):
        if job_id:
            for k in step_keys:
                job_service.update_step(job_id, k, "DONE", model_used=model_used, note=note)
        return outputs, model_used

    callbacks = [ToolEvents(job_id)]
    for kind in (kinds if kinds is not None else model_manager.usable_kinds()):
        if not model_manager.available(kind):
            continue
        model_name = model_manager.model_name(kind)
        for attempt in range(max(1, retries)):
            t0 = time.time()
            try:
                outputs = asyncio.run(work(model_manager.get_llm(kind), callbacks))
                log.info("AI step %s ok with %s in %.1fs", step_keys, model_name, time.time() - t0)
                return finish(outputs, model_name)
            except Exception as e:  # noqa: BLE001
                inner = root_cause(e)  # MCP sessions run in task groups: unwrap ExceptionGroup to the real error
                if isinstance(inner, (ValidationError, json.JSONDecodeError)) or type(inner) is ValueError:
                    log.warning("AI step %s parse problem (%s attempt %d): %s", step_keys, model_name, attempt + 1,
                                inner)
                    if attempt < retries - 1:
                        continue
                    break
                cls = model_manager.report_failure(kind, inner)
                if cls in ("quota", "quota_daily", "overload", "auth") or attempt >= retries - 1:
                    break
    outputs = fallback()
    return finish(outputs, "rule-based", "Automatic (AI unavailable)")
