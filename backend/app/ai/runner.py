"""run_agent_step: one AI step with primary model → fallback model → rule-based fallback. Never raises.

`work(llm, callbacks)` is an async function that runs one or more agents with the given LangChain chat model and
returns the step's output models. The runner handles job progress, model fallback, a retry when an agent gives
no usable structured output, cooldowns on quota / overload errors, and the final rule-based fallback (exact
numbers, simple wording).
"""
from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from typing import Any

from langchain_core.callbacks import BaseCallbackHandler
from pydantic import BaseModel, ValidationError

from app.ai.llm import model_manager
from app.services import job_service

log = logging.getLogger("app.ai.runner")
MAX_WAIT_SECONDS = 75   # longest wait for a paused model in a background step (busy: 60 s, per-minute quota: 65 s)

# progress text shown in the UI while an agent calls a tool
FRIENDLY = {
    "get_shop_overview": "Reading the shop overview…",
    "search_designs": "Searching designs…",
    "get_label_details": "Looking up design details…",
    "get_period_stock": "Checking stock for the period…",
    "get_sales_summary": "Adding up sales…",
    "rank_designs_by_sales": "Ranking designs by sales…",
    "get_inventory_health": "Reviewing stock health…",
    "compare_periods": "Comparing periods…",
    "get_stock_alerts": "Checking stock levels…",
    "get_demand_classification": "Checking what's selling…",
    "get_reorder_baseline": "Working out what to restock…",
    "calculate_purchase_cost": "Calculating purchase cost…",
    "get_anomaly_candidates": "Looking for unusual entries…",
    "get_sales_trend": "Reading the sales trend…",
    "get_profitability": "Working out revenue and profit…",
    "get_sales_breakdown": "Looking at customers, regions and dealers…",
    "search_knowledge": "Searching the jewellery knowledge base…",
    "ask_inventory_agent": "Asking the inventory agent…",
    "ask_sales_agent": "Asking the sales agent…",
    "ask_purchasing_agent": "Asking the purchasing agent…",
    "ask_knowledge_agent": "Asking the knowledge agent…",
}


class ToolEvents(BaseCallbackHandler):
    """Shows "Looking up design details…" style progress in the UI whenever an agent calls an MCP tool."""

    def __init__(self, job_id: str | None) -> None:
        self.job_id = job_id

    def on_tool_start(self, serialized: dict[str, Any] | None, input_str: str, **kwargs: Any) -> None:
        if not self.job_id:
            return
        name = str((serialized or {}).get("name") or kwargs.get("name") or "")
        if name not in FRIENDLY:   # e.g. the structured-output tool: not a data lookup
            return
        try:
            job_service.tool_event(self.job_id, FRIENDLY[name])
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
    wait_if_paused: bool = True,
) -> tuple[list[BaseModel], str]:
    """Returns (outputs, model_used). model_used is the model name or "rule-based".

    wait_if_paused: background steps (insights) wait once for a briefly paused model; the chat, where a person is
    waiting, answers from the rule-based fallback at once instead."""
    for k in step_keys[:1]:
        if job_id:
            job_service.update_step(job_id, k, "RUNNING")

    def finish(outputs, model_used, note=None):
        if job_id:
            for k in step_keys:
                job_service.update_step(job_id, k, "DONE", model_used=model_used, note=note)
        return outputs, model_used

    callbacks = [ToolEvents(job_id)]
    usable = kinds if kinds is not None else model_manager.usable_kinds()
    for round_no in range(2):
        for kind in usable:
            if not model_manager.available(kind):
                continue
            model_name = model_manager.model_name(kind)
            for attempt in range(max(1, retries)):
                t0 = time.time()
                try:
                    outputs = asyncio.run(work(model_manager.get_llm(kind), callbacks))
                    log.info("AI step %s ok with %s in %.1fs", step_keys, model_name, time.time() - t0)
                    model_manager.report_success(kind)
                    return finish(outputs, model_name)
                except Exception as e:  # noqa: BLE001
                    inner = root_cause(e)  # MCP sessions run in task groups: unwrap ExceptionGroup to the real error
                    if isinstance(inner, ValidationError) or type(inner) is ValueError:
                        log.warning("AI step %s output problem (%s attempt %d): %s", step_keys, model_name,
                                    attempt + 1, inner)
                        if attempt < retries - 1:
                            continue
                        break
                    cls = model_manager.report_failure(kind, inner)
                    # the chat retries a 503/504 once at once (a person is waiting); reports switch model instead
                    if (cls in ("quota", "quota_daily", "auth") or (cls == "overload" and kind != "chat")
                            or attempt >= retries - 1):
                        break
        # Every model is on a short pause (Google busy, or the per-minute limit): a report runs in the background,
        # so wait once for the first model to come back rather than giving this step to the rule-based fallback.
        wait = model_manager.seconds_until_available(usable) if usable and round_no == 0 else None
        if not wait_if_paused or wait is None or wait <= 0 or wait > MAX_WAIT_SECONDS or job_id is None:
            break
        log.info("AI step %s: every model is paused, trying again in %.0fs", step_keys, wait)
        job_service.tool_event(job_id, "Google's AI is busy for a moment, trying again…")
        time.sleep(wait + 1)
    outputs = fallback()
    return finish(outputs, "rule-based", "Automatic (AI unavailable)")
