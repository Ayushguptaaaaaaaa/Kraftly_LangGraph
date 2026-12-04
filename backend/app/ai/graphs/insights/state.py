"""State, run context and progress steps of the insights graph."""
from __future__ import annotations

import operator
from dataclasses import dataclass
from typing import Annotated, Any, TypedDict

# progress steps shown in the UI (job steps), in order
STEPS = [
    ("prepare", "Preparing your shop data and knowledge"),
    ("stock", "Analysing stock levels"),
    ("demand", "Understanding demand and trends"),
    ("audit", "Checking records for anything unusual"),
    ("plan", "Planning purchases and budget"),
    ("report", "Writing the accountant's conclusion"),
    ("save", "Saving insights"),
]


def merge_dicts(a: dict | None, b: dict | None) -> dict:
    return {**(a or {}), **(b or {})}


@dataclass(frozen=True)
class InsightsContext:
    """Per-run dependencies, passed with `graph.invoke(..., context=...)` (not part of the state)."""
    run_id: int
    job_id: str
    user_id: int | None = None


class InsightsState(TypedDict, total=False):
    period_type: str                                       # day | month | quarter | year
    anchor: str                                            # a date inside the period (YYYY-MM-DD)
    pack: dict[str, Any]                                   # exact facts computed by code
    knowledge: dict[str, str]                              # retrieved knowledge (RAG) per specialist
    next: list[str]                                        # the supervisor's latest decision
    outputs: Annotated[dict[str, Any], merge_dicts]        # each worker adds its part (parallel-safe)
    models: Annotated[list[str], operator.add]             # model used by each AI step
    plan_id: int | None
    plan_total: float | None
