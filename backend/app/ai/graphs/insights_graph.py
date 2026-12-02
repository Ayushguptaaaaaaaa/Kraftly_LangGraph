"""Insights: a LangGraph supervisor that orchestrates the specialist agents.

    prepare ──► supervisor ──┬──► stock_analyst ──┐
    (facts +    (plans the   ├──► demand_analyst ─┼──► purchasing_team ──► report_writer ──► save
     RAG)        run)        └──► stock_auditor ──┘    (planner → cost       (writes the       (stores the run,
                                   (only if needed)     accountant sub-graph) owner's report)   adds it to RAG memory)

* prepare     builds the exact facts pack (code, not AI) and retrieves knowledge for each specialist (RAG).
* supervisor  decides which specialists to dispatch and runs the independent ones in parallel; specialists
              with nothing to do are skipped with a note (e.g. no unusual entries → no auditor).
* specialists are LangGraph ReAct agents with MCP tools (see agents/teams.py). Each step degrades to the
              rule-based fallback, so a run always finishes.
"""
from __future__ import annotations

import json
import logging
import operator
from datetime import date
from typing import Annotated, Any, TypedDict

from langgraph.graph import END, START, StateGraph

from app.ai import fallbacks
from app.ai.agents.base import run_agent
from app.ai.agents.teams import (
    COST_ACCOUNTANT,
    DEMAND_ANALYST,
    KNOWLEDGE_QUERIES,
    PROCUREMENT_PLANNER,
    REPORT_WRITER,
    STOCK_ANALYST,
    STOCK_AUDITOR,
)
from app.ai.analysis_pack import build_pack
from app.ai.outputs import AnomalyOutput, BudgetOutput, ReorderOutput
from app.ai.runner import run_agent_step
from app.core.clock import now_utc
from app.core.database import SessionLocal
from app.models import InsightRun
from app.models.enums import RunStatus
from app.rag.knowledge import get_kb, report_doc
from app.services import costing_service, job_service, period_service, purchase_plan_service

log = logging.getLogger("app.ai.insights")

STEPS = [
    ("prepare", "Preparing your shop data and knowledge"),
    ("stock", "Analysing stock levels"),
    ("demand", "Understanding demand and trends"),
    ("audit", "Checking records for anything unusual"),
    ("plan", "Planning purchases and budget"),
    ("report", "Writing the accountant's conclusion"),
    ("save", "Saving insights"),
]


def _j(obj) -> str:
    return json.dumps(obj, default=str, separators=(",", ":"), ensure_ascii=False)


def _merge(a: dict | None, b: dict | None) -> dict:
    return {**(a or {}), **(b or {})}


class InsightsState(TypedDict, total=False):
    run_id: int
    job_id: str
    user_id: int | None
    period_type: str
    anchor: str
    pack: dict[str, Any]
    knowledge: dict[str, str]
    dispatch: list[str]
    outputs: Annotated[dict[str, Any], _merge]      # parallel specialists each add their part
    models: Annotated[list[str], operator.add]
    plan_id: int | None
    plan_total: float | None


def _period(state: InsightsState, db):
    return period_service.resolve(db, state["period_type"], date.fromisoformat(state["anchor"]))


def _base_inputs(state: InsightsState) -> dict:
    p = state["pack"]
    return {"shop_name": p["shop"]["name"], "period_label": p["period"]["label"],
            "upcoming_season": p.get("upcoming_season", "")}


def _skip(job_id: str, step: str, note: str) -> None:
    job_service.update_step(job_id, step, "RUNNING")
    job_service.update_step(job_id, step, "DONE", model_used="system", note=note)


# ---------------------------------------------------------------- nodes
def prepare(state: InsightsState) -> dict:
    job_service.update_step(state["job_id"], "prepare", "RUNNING")
    with SessionLocal() as db:
        pack = build_pack(db, _period(state, db))
        run = db.get(InsightRun, state["run_id"])
        run.analysis_pack = {k: v for k, v in pack.items() if k != "_facts"} | {"_facts": pack["_facts"]}
        db.commit()
    kb = get_kb()
    season = pack.get("upcoming_season", "")
    knowledge = {role: kb.context(q.format(upcoming_season=season), k=3, kinds=["knowledge"])
                 for role, q in KNOWLEDGE_QUERIES.items()}
    job_service.update_step(state["job_id"], "prepare", "DONE", model_used="system")
    return {"pack": pack, "knowledge": knowledge}


def supervisor(state: InsightsState) -> dict:
    """The orchestrating agent: decides which specialists to call for this run (cheap, deterministic routing
    from the facts, so the free LLM quota is spent on the specialists' analysis)."""
    pack = state["pack"]
    dispatch = ["stock_analyst", "demand_analyst"]
    if pack["anomaly_candidates"]:
        dispatch.append("stock_auditor")
    else:
        _skip(state["job_id"], "audit", "Nothing unusual to review")
    log.info("Insights supervisor dispatch: %s", dispatch)
    return {"dispatch": dispatch,
            "outputs": {} if pack["anomaly_candidates"] else
            {"anomalies": AnomalyOutput(summary="No unusual entries found.", items=[]).model_dump()}}


def route_specialists(state: InsightsState) -> list[str]:
    return state["dispatch"]


def stock_analyst(state: InsightsState) -> dict:
    pack = state["pack"]
    lean = {k: v for k, v in pack.items() if k not in ("_facts", "reorder_baseline", "anomaly_candidates")}
    inputs = {**_base_inputs(state), "analysis_pack": _j(lean)}
    outs, model = run_agent_step(
        job_id=state["job_id"], step_keys=["stock"],
        work=lambda llm, cb: _one(STOCK_ANALYST, inputs, llm, cb, state["knowledge"].get("stock")),
        fallback=lambda: [fallbacks.stock_position(pack)])
    return {"outputs": {"stock_position": outs[0].model_dump()}, "models": [model]}


def demand_analyst(state: InsightsState) -> dict:
    pack = state["pack"]
    lean = {k: v for k, v in pack.items() if k not in ("_facts", "reorder_baseline", "anomaly_candidates")}
    inputs = {**_base_inputs(state), "analysis_pack": _j(lean)}
    outs, model = run_agent_step(
        job_id=state["job_id"], step_keys=["demand"],
        work=lambda llm, cb: _one(DEMAND_ANALYST, inputs, llm, cb, state["knowledge"].get("demand")),
        fallback=lambda: [fallbacks.demand(pack)])
    return {"outputs": {"demand": outs[0].model_dump()}, "models": [model]}


def stock_auditor(state: InsightsState) -> dict:
    pack = state["pack"]
    inputs = {**_base_inputs(state), "anomaly_candidates": _j(pack["anomaly_candidates"])}
    outs, model = run_agent_step(
        job_id=state["job_id"], step_keys=["audit"],
        work=lambda llm, cb: _one(STOCK_AUDITOR, inputs, llm, cb, state["knowledge"].get("audit")),
        fallback=lambda: [fallbacks.anomalies(pack)])
    return {"outputs": {"anomalies": outs[0].model_dump()}, "models": [model]}


async def _one(spec, inputs, llm, callbacks, knowledge):
    return [await run_agent(spec, inputs, llm, knowledge=knowledge, callbacks=callbacks)]


# ---------------------------------------------------------------- purchasing team (sub-graph)
class PurchasingState(TypedDict, total=False):
    inputs: dict
    knowledge: str | None
    reorder: dict
    budget: dict


def build_purchasing_team(llm, callbacks):
    """procurement_planner → cost_accountant, compiled as its own small graph."""

    async def planner(s: PurchasingState) -> dict:
        out = await run_agent(PROCUREMENT_PLANNER, s["inputs"], llm, knowledge=s.get("knowledge"),
                              callbacks=callbacks)
        return {"reorder": out.model_dump()}

    async def cost_accountant(s: PurchasingState) -> dict:
        lines = [{"label": i["label"], "quantity": i["suggested_qty"], "priority": i["priority"]}
                 for i in s["reorder"].get("items", [])]
        out = await run_agent(COST_ACCOUNTANT, {**s["inputs"], "reorder_lines": _j(lines)}, llm, callbacks=callbacks)
        return {"budget": out.model_dump()}

    g = StateGraph(PurchasingState)
    g.add_node("procurement_planner", planner)
    g.add_node("cost_accountant", cost_accountant)
    g.add_edge(START, "procurement_planner")
    g.add_edge("procurement_planner", "cost_accountant")
    g.add_edge("cost_accountant", END)
    return g.compile(name="purchasing_team")


def purchasing_team(state: InsightsState) -> dict:
    pack = state["pack"]
    if not pack["reorder_baseline"]:
        _skip(state["job_id"], "plan", "Nothing to restock")
        return {"outputs": {"reorder": ReorderOutput(summary="Nothing needs restocking right now.").model_dump(),
                            "budget": BudgetOutput(notes="No purchases needed.").model_dump()}}
    demand = state.get("outputs", {}).get("demand", {})
    inputs = {**_base_inputs(state), "reorder_baseline": _j(pack["reorder_baseline"]),
              "demand_summary": demand.get("summary", "")}

    async def work(llm, cb):
        res = await build_purchasing_team(llm, cb).ainvoke(
            {"inputs": inputs, "knowledge": state["knowledge"].get("plan")}, config={"callbacks": cb})
        return [ReorderOutput.model_validate(res["reorder"]), BudgetOutput.model_validate(res["budget"])]

    outs, model = run_agent_step(job_id=state["job_id"], step_keys=["plan"], work=work,
                                 fallback=lambda: [fallbacks.reorder(pack), fallbacks.budget(pack)])
    reorder, ai_budget = outs[0], outs[1]
    plan_id = plan_total = None
    with SessionLocal() as db:
        period = _period(state, db)
        plan = purchase_plan_service.create_from_ai(db, state["user_id"], state["run_id"], period,
                                                    reorder.model_dump(), ai_budget.notes or None)
        if plan is None:  # AI returned nothing usable → baseline lines
            plan = purchase_plan_service.create_from_ai(db, state["user_id"], state["run_id"], period,
                                                        fallbacks.reorder(pack).model_dump(), None)
        if plan:
            detail = purchase_plan_service.detail(db, plan.id)
            plan_id, plan_total = plan.id, float(detail["total_estimated"])
            by_cat = [{"category": b["category"], "amount": b["amount_estimated"]} for b in detail["by_category"]]
            budget = BudgetOutput(
                items=[{"label": i["design"]["label"], "quantity": i["final_qty"],
                        "expected_unit_cost": float(i["expected_unit_cost"]), "line_total": float(i["line_total"])}
                       for i in detail["items"]],
                total_budget=plan_total, by_category=by_cat,
                notes=ai_budget.notes or f"Cost = last purchase price + {pack['settings']['inflation_pct_global']}% inflation.")
        else:
            budget = BudgetOutput(notes="No purchases needed.")
    return {"outputs": {"reorder": reorder.model_dump(), "budget": budget.model_dump()}, "models": [model],
            "plan_id": plan_id, "plan_total": plan_total}


def report_writer(state: InsightsState) -> dict:
    pack, o = state["pack"], state.get("outputs", {})
    budget = o.get("budget", {})
    plan_summary = {"total_budget": costing_service.format_inr_compact(budget.get("total_budget", 0)),
                    "lines": len(budget.get("items", [])),
                    "top_lines": [{"label": i["label"], "qty": i["quantity"], "total": i["line_total"]}
                                  for i in budget.get("items", [])[:5]]}
    demand = o.get("demand", {})
    inputs = {**_base_inputs(state), "kpis": _j(pack["kpis"]),
              "stock_summary": o.get("stock_position", {}).get("summary", ""),
              "demand_summary": _j({k: demand.get(k) for k in ("summary", "seasonal_notes", "trend_notes")}
                                   | {"high": [d["label"] for d in demand.get("high_demand", [])][:8],
                                      "low": [d["label"] for d in demand.get("low_demand", [])][:8]}),
              "anomaly_summary": o.get("anomalies", {}).get("summary", ""),
              "plan_summary": _j(plan_summary), "data_sufficiency": _j(pack["data_sufficiency"]),
              "who_summary": _j({k: (v[:3] if isinstance(v, list) else v)
                                 for k, v in pack.get("customers_regions_dealers", {}).items()})}
    outs, model = run_agent_step(
        job_id=state["job_id"], step_keys=["report"],
        work=lambda llm, cb: _one(REPORT_WRITER, inputs, llm, cb, None),
        fallback=lambda: [fallbacks.report(pack, state.get("plan_total"))])
    return {"outputs": {"report": outs[0].model_dump()}, "models": [model]}


def save(state: InsightsState) -> dict:
    job_service.update_step(state["job_id"], "save", "RUNNING")
    models = list(dict.fromkeys(state.get("models", [])))
    with SessionLocal() as db:
        run = db.get(InsightRun, state["run_id"])
        o = state.get("outputs", {})
        run.stock_position, run.demand, run.anomalies = o.get("stock_position"), o.get("demand"), o.get("anomalies")
        run.reorder, run.budget, run.report = o.get("reorder"), o.get("budget"), o.get("report")
        run.purchase_plan_id = state.get("plan_id")
        run.models_used = models
        run.status = RunStatus.PARTIAL if "rule-based" in models else RunStatus.COMPLETE
        run.finished_at = now_utc()
        db.commit()
        doc = report_doc(run)
    get_kb().add_documents([doc] if doc else [])   # long-term memory for chat and future runs (RAG)
    job_service.update_step(state["job_id"], "save", "DONE", model_used="system")
    return {}


# ---------------------------------------------------------------- graph
def build_insights_graph():
    g = StateGraph(InsightsState)
    g.add_node("prepare", prepare)
    g.add_node("supervisor", supervisor)
    g.add_node("stock_analyst", stock_analyst)
    g.add_node("demand_analyst", demand_analyst)
    g.add_node("stock_auditor", stock_auditor)
    g.add_node("purchasing_team", purchasing_team)
    g.add_node("report_writer", report_writer)
    g.add_node("save", save)
    g.add_edge(START, "prepare")
    g.add_edge("prepare", "supervisor")
    g.add_conditional_edges("supervisor", route_specialists, ["stock_analyst", "demand_analyst", "stock_auditor"])
    for n in ("stock_analyst", "demand_analyst", "stock_auditor"):
        g.add_edge(n, "purchasing_team")   # fan-in: waits for every dispatched specialist
    g.add_edge("purchasing_team", "report_writer")
    g.add_edge("report_writer", "save")
    g.add_edge("save", END)
    return g.compile(name="insights_supervisor")


def run_insights(run_id: int, job_id: str, user_id: int | None, period_type: str, anchor: str) -> int:
    build_insights_graph().invoke({"run_id": run_id, "job_id": job_id, "user_id": user_id,
                                   "period_type": period_type, "anchor": anchor, "outputs": {}, "models": []},
                                  config={"recursion_limit": 30})
    return run_id
