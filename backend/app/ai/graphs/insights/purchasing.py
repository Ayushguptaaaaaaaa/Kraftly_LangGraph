"""The purchasing team: a sub-graph of two agents.

    START ─► procurement_planner ─► cost_accountant ─► END
             (what and how many)    (exact costs via the calculate_purchase_cost MCP tool)

Compiled once. The chat model is passed per call as runtime context, so the same compiled graph works with the
primary model, the fallback model or a test model.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime

from app.ai.agents.factory import run_agent
from app.ai.agents.registry import COST_ACCOUNTANT, PROCUREMENT_PLANNER


@dataclass(frozen=True)
class TeamContext:
    llm: Any


class PurchasingState(TypedDict, total=False):
    inputs: dict[str, Any]
    knowledge: str | None
    reorder: dict
    budget: dict


async def procurement_planner(state: PurchasingState, runtime: Runtime[TeamContext]) -> dict:
    out = await run_agent(PROCUREMENT_PLANNER, state["inputs"], runtime.context.llm, knowledge=state.get("knowledge"))
    return {"reorder": out.model_dump()}


async def cost_accountant(state: PurchasingState, runtime: Runtime[TeamContext]) -> dict:
    lines = [{"label": i["label"], "quantity": i["suggested_qty"], "priority": i["priority"]}
             for i in state["reorder"].get("items", [])]
    inputs = {**state["inputs"], "reorder_lines": json.dumps(lines, separators=(",", ":"))}
    out = await run_agent(COST_ACCOUNTANT, inputs, runtime.context.llm)
    return {"budget": out.model_dump()}


def build_purchasing_team():
    g = StateGraph(PurchasingState, context_schema=TeamContext)
    g.add_node("procurement_planner", procurement_planner)
    g.add_node("cost_accountant", cost_accountant)
    g.add_edge(START, "procurement_planner")
    g.add_edge("procurement_planner", "cost_accountant")
    g.add_edge("cost_accountant", END)
    # the whole team is one step of the insights graph: it is not checkpointed on its own
    return g.compile(name="purchasing_team", checkpointer=False)


purchasing_team_graph = build_purchasing_team()
