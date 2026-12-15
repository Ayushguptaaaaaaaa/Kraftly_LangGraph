"""Nodes of the insights graph: the supervisor (hub), its workers (spokes) and the code steps around them.

Every worker is one AI step run through `run_agent_step` (job progress, model fallback, retries, rule-based
fallback), so a run always finishes with exact numbers even when the AI is unavailable.
"""
from __future__ import annotations

import json
import logging
from datetime import date

from langgraph.runtime import Runtime
from langgraph.types import Send

from app.ai import fallbacks
from app.ai.agents.factory import run_agent
from app.ai.agents.registry import DEMAND_ANALYST, KNOWLEDGE_QUERIES, REPORT_WRITER, STOCK_ANALYST, STOCK_AUDITOR
from app.ai.analysis_pack import build_pack
from app.ai.graphs.insights.purchasing import TeamContext, purchasing_team_graph
from app.ai.graphs.insights.state import InsightsContext, InsightsState
from app.ai.guardrails import pii
from app.ai.outputs import AnomalyOutput, BudgetOutput, ReorderOutput
from app.ai.runner import run_agent_step
from app.core.clock import now_utc
from app.core.database import SessionLocal
from app.models import InsightRun
from app.models.enums import RunStatus
from app.rag import get_kb
from app.rag.ingest import report_document
from app.services import costing_service, job_service, period_service, purchase_plan_service

log = logging.getLogger("app.ai.insights")
ANALYSTS = ("stock_analyst", "demand_analyst", "stock_auditor")


def _j(obj) -> str:
    return json.dumps(obj, default=str, separators=(",", ":"), ensure_ascii=False)


def _period(state: InsightsState, db):
    return period_service.resolve(db, state["period_type"], date.fromisoformat(state["anchor"]))


def _base_inputs(state: InsightsState) -> dict:
    p = state["pack"]
    return {"shop_name": p["shop"]["name"], "period_label": p["period"]["label"],
            "upcoming_season": p.get("upcoming_season", "")}


def _lean_pack(state: InsightsState) -> str:
    return _j({k: v for k, v in state["pack"].items() if k not in ("_facts", "reorder_baseline", "anomaly_candidates")})


def _skip(job_id: str, step: str, note: str) -> None:
    job_service.update_step(job_id, step, "RUNNING")
    job_service.update_step(job_id, step, "DONE", model_used="system", note=note)


def _strings(x) -> list[str]:
    if isinstance(x, str):
        return [x]
    if isinstance(x, dict):
        return [s for v in x.values() for s in _strings(v)]
    if isinstance(x, list | tuple):
        return [s for v in x for s in _strings(v)]
    return []


def _guarded(state: InsightsState, outputs: dict) -> dict:
    """Customer placeholders back to names, then the grounded-number check over everything the agents wrote
    (the result rides along in report.checks)."""
    from app.ai.guardrails import grounding, pii, record
    from app.core.config import get_settings

    vault = pii.current()
    out = vault.unmask_obj(outputs) if vault else dict(outputs)
    if get_settings().GUARD_GROUNDING and out.get("report"):
        # the purchase plan's costs are worked out by code after the pack was built (the AI only picks quantities),
        # so they are exact evidence too; its notes are AI-written and are left out
        plan = {k: v for k, v in (out.get("budget") or {}).items() if k != "notes"}
        evidence = grounding.evidence_numbers(state["pack"], plan, vault.evidence if vault else [])
        result = grounding.check(" | ".join(_strings(out)), evidence)
        if result.unverified:
            record("unverified_figures", count=len(result.unverified), where="insights")
        out["report"] = {**out["report"], "checks": {"numbers": result.as_dict()}}
    return out


async def _single(spec, inputs, llm, callbacks, knowledge=None):
    return [await run_agent(spec, inputs, llm, knowledge=knowledge, callbacks=callbacks)]


# ---------------------------------------------------------------- code steps
def prepare(state: InsightsState, runtime: Runtime[InsightsContext]) -> dict:
    """Exact facts pack (code, not AI) + knowledge retrieved for each specialist (RAG)."""
    ctx = runtime.context
    job_service.update_step(ctx.job_id, "prepare", "RUNNING")
    with SessionLocal() as db:
        pack = build_pack(db, _period(state, db))
        run = db.get(InsightRun, ctx.run_id)
        run.analysis_pack = {k: v for k, v in pack.items() if k != "_facts"} | {"_facts": pack["_facts"]}
        db.commit()
    kb = get_kb()
    season = pack.get("upcoming_season", "")
    knowledge = {role: kb.context(q.format(upcoming_season=season), k=3, kinds=["knowledge"])
                 for role, q in KNOWLEDGE_QUERIES.items()}
    job_service.update_step(ctx.job_id, "prepare", "DONE", model_used="system")
    # the stored run keeps real names; the graph state (what agents and traces see) gets placeholders,
    # and save() turns them back in everything the agents wrote
    vault = pii.current()
    return {"pack": vault.mask_obj(pack) if vault else pack, "knowledge": knowledge}


def save(state: InsightsState, runtime: Runtime[InsightsContext]) -> dict:
    """Store the run and add its report to the knowledge base (long-term memory for chat and later runs)."""
    ctx = runtime.context
    job_service.update_step(ctx.job_id, "save", "RUNNING")
    models = list(dict.fromkeys(state.get("models", [])))
    o = _guarded(state, state.get("outputs", {}))
    with SessionLocal() as db:
        run = db.get(InsightRun, ctx.run_id)
        run.stock_position, run.demand, run.anomalies = o.get("stock_position"), o.get("demand"), o.get("anomalies")
        run.reorder, run.budget, run.report = o.get("reorder"), o.get("budget"), o.get("report")
        run.purchase_plan_id = state.get("plan_id")
        run.models_used = models
        run.status = RunStatus.PARTIAL if "rule-based" in models else RunStatus.COMPLETE
        run.finished_at = now_utc()
        db.commit()
        doc = report_document(run)
    get_kb().add_documents([doc])
    job_service.update_step(ctx.job_id, "save", "DONE", model_used="system")
    return {}


# ---------------------------------------------------------------- the hub
def supervisor(state: InsightsState, runtime: Runtime[InsightsContext]) -> dict:
    """Decides what happens next from what is already done. Every worker reports back here.

    1. analysis  - stock analyst + demand analyst (+ stock auditor only when there are unusual entries), in parallel
    2. planning  - the purchasing team (needs the demand analysis)
    3. reporting - the report writer (needs everything above)
    4. done      - save

    The routing is rule-based on purpose: the data already decides it, so the free-tier LLM budget goes to the
    workers' analysis rather than to choosing a route.
    """
    o, pack, job_id = state.get("outputs", {}), state["pack"], runtime.context.job_id
    if "stock_position" not in o:
        nxt = ["stock_analyst", "demand_analyst"]
        if pack["anomaly_candidates"]:
            nxt.append("stock_auditor")
        else:
            _skip(job_id, "audit", "Nothing unusual to review")
            log.info("Insights supervisor -> %s", nxt)
            return {"next": nxt, "outputs": {"anomalies": AnomalyOutput(summary="No unusual entries found.",
                                                                        items=[]).model_dump()}}
    elif "budget" not in o:
        nxt = ["purchasing_team"]
    elif "report" not in o:
        nxt = ["report_writer"]
    else:
        nxt = ["save"]
    log.info("Insights supervisor -> %s", nxt)
    return {"next": nxt}


def assign_workers(state: InsightsState) -> list[Send] | str:
    """Conditional edge out of the hub: Send each chosen worker the current state (parallel when several)."""
    if state["next"] == ["save"]:
        return "save"
    return [Send(worker, state) for worker in state["next"]]


# ---------------------------------------------------------------- the workers (spokes)
def stock_analyst(state: InsightsState, runtime: Runtime[InsightsContext]) -> dict:
    inputs = {**_base_inputs(state), "analysis_pack": _lean_pack(state)}
    outs, model = run_agent_step(
        job_id=runtime.context.job_id, step_keys=["stock"],
        work=lambda llm, cb: _single(STOCK_ANALYST, inputs, llm, cb, state["knowledge"].get("stock")),
        fallback=lambda: [fallbacks.stock_position(state["pack"])])
    return {"outputs": {"stock_position": outs[0].model_dump()}, "models": [model]}


def demand_analyst(state: InsightsState, runtime: Runtime[InsightsContext]) -> dict:
    inputs = {**_base_inputs(state), "analysis_pack": _lean_pack(state)}
    outs, model = run_agent_step(
        job_id=runtime.context.job_id, step_keys=["demand"],
        work=lambda llm, cb: _single(DEMAND_ANALYST, inputs, llm, cb, state["knowledge"].get("demand")),
        fallback=lambda: [fallbacks.demand(state["pack"])])
    return {"outputs": {"demand": outs[0].model_dump()}, "models": [model]}


def stock_auditor(state: InsightsState, runtime: Runtime[InsightsContext]) -> dict:
    inputs = {**_base_inputs(state), "anomaly_candidates": _j(state["pack"]["anomaly_candidates"])}
    outs, model = run_agent_step(
        job_id=runtime.context.job_id, step_keys=["audit"],
        work=lambda llm, cb: _single(STOCK_AUDITOR, inputs, llm, cb, state["knowledge"].get("audit")),
        fallback=lambda: [fallbacks.anomalies(state["pack"])])
    return {"outputs": {"anomalies": outs[0].model_dump()}, "models": [model]}


def purchasing_team(state: InsightsState, runtime: Runtime[InsightsContext]) -> dict:
    """Runs the purchasing sub-graph, then code turns its lines into a saved purchase plan with exact costs."""
    ctx, pack = runtime.context, state["pack"]
    if not pack["reorder_baseline"]:
        _skip(ctx.job_id, "plan", "Nothing to restock")
        return {"outputs": {"reorder": ReorderOutput(summary="Nothing needs restocking right now.").model_dump(),
                            "budget": BudgetOutput(notes="No purchases needed.").model_dump()}}
    inputs = {**_base_inputs(state), "reorder_baseline": _j(pack["reorder_baseline"]),
              "demand_summary": state.get("outputs", {}).get("demand", {}).get("summary", "")}

    async def work(llm, callbacks):
        res = await purchasing_team_graph.ainvoke({"inputs": inputs, "knowledge": state["knowledge"].get("plan")},
                                                  context=TeamContext(llm=llm), config={"callbacks": callbacks})
        return [ReorderOutput.model_validate(res["reorder"]), BudgetOutput.model_validate(res["budget"])]

    outs, model = run_agent_step(job_id=ctx.job_id, step_keys=["plan"], work=work,
                                 fallback=lambda: [fallbacks.reorder(pack), fallbacks.budget(pack)])
    reorder, ai_budget = outs
    plan_id = plan_total = None
    with SessionLocal() as db:
        period = _period(state, db)
        plan = purchase_plan_service.create_from_ai(db, ctx.user_id, ctx.run_id, period, reorder.model_dump(),
                                                    ai_budget.notes or None)
        if plan is None:  # the AI returned nothing usable: use the baseline lines
            plan = purchase_plan_service.create_from_ai(db, ctx.user_id, ctx.run_id, period,
                                                        fallbacks.reorder(pack).model_dump(), None)
        if plan:
            detail = purchase_plan_service.detail(db, plan.id)
            plan_id, plan_total = plan.id, float(detail["total_estimated"])
            budget = BudgetOutput(
                items=[{"label": i["design"]["label"], "quantity": i["final_qty"],
                        "expected_unit_cost": float(i["expected_unit_cost"]), "line_total": float(i["line_total"])}
                       for i in detail["items"]],
                total_budget=plan_total,
                by_category=[{"category": b["category"], "amount": b["amount_estimated"]} for b in detail["by_category"]],
                notes=ai_budget.notes or
                f"Cost = last purchase price + {pack['settings']['inflation_pct_global']}% inflation.")
        else:
            budget = BudgetOutput(notes="No purchases needed.")
    return {"outputs": {"reorder": reorder.model_dump(), "budget": budget.model_dump()}, "models": [model],
            "plan_id": plan_id, "plan_total": plan_total}


def report_writer(state: InsightsState, runtime: Runtime[InsightsContext]) -> dict:
    pack, o = state["pack"], state.get("outputs", {})
    budget, demand = o.get("budget", {}), o.get("demand", {})
    plan_summary = {"total_budget": costing_service.format_inr_compact(budget.get("total_budget", 0)),
                    "lines": len(budget.get("items", [])),
                    "top_lines": [{"label": i["label"], "qty": i["quantity"], "total": i["line_total"]}
                                  for i in budget.get("items", [])[:5]]}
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
        job_id=runtime.context.job_id, step_keys=["report"],
        work=lambda llm, cb: _single(REPORT_WRITER, inputs, llm, cb),
        fallback=lambda: [fallbacks.report(pack, state.get("plan_total"))])
    return {"outputs": {"report": outs[0].model_dump()}, "models": [model]}


WORKERS = {"stock_analyst": stock_analyst, "demand_analyst": demand_analyst, "stock_auditor": stock_auditor,
           "purchasing_team": purchasing_team, "report_writer": report_writer}
