"""Start insights runs in the background and read them back."""
from __future__ import annotations

import logging
from datetime import date

from sqlalchemy.orm import Session

from app.core.database import SessionLocal
from app.core.errors import AppError
from app.models import Design, InsightRun, Job, User
from app.models.enums import JobStatus, JobType, RunStatus
from app.services import data_version_service, job_service, period_service, purchase_plan_service

log = logging.getLogger("app.insights")


def start_run(db: Session, user: User, period_type: str, anchor: date | None) -> dict:
    from app.ai.graphs.insights import STEPS

    if not db.query(Design.id).filter(Design.is_active.is_(True)).first():
        raise AppError("NO_DATA", "Add some designs and stock first. The AI needs something to analyse.", 422)
    busy = (db.query(Job).filter(Job.type == JobType.INSIGHTS_RUN,
                                 Job.status.in_([JobStatus.QUEUED, JobStatus.RUNNING])).first())
    if busy:
        raise AppError("AI_BUSY", "Insights are already being generated.", 409, {"job_id": busy.id})
    from app.services import subscription_service

    subscription_service.check_report_limit(db)
    p = period_service.resolve(db, period_type, anchor)
    job = job_service.create(db, JobType.INSIGHTS_RUN, user.id, STEPS)
    run = InsightRun(job_id=job.id, period_type=p.period_type.upper(), period_start=p.start, period_end=p.end,
                     period_label=p.label, data_version=data_version_service.current(db), status=RunStatus.RUNNING,
                     created_by=user.id)
    db.add(run)
    db.commit()
    args = (job.id, run.id, user.id, p.period_type, (anchor or p.start).isoformat())
    job_service.run_in_background(_run_insights, *args, name=f"insights-{run.id}")
    return {"job_id": job.id, "run_id": run.id}


def _run_insights(job_id: str, run_id: int, user_id: int, period_type: str, anchor: str,
                  resume: bool = False) -> None:
    from app.ai import tracing
    from app.ai.graphs.insights import run_insights
    from app.ai.guardrails import pii
    from app.ai.llm import AI_LOCK, model_manager
    from app.core.tenant import current_shop_id

    with AI_LOCK:
        try:
            job_service.start(job_id)
            model_manager.count("run")
            with SessionLocal() as db:
                names = pii.customer_names(db)
            # customer names stay out of every prompt, tool result and trace
            with pii.protect(names=names), tracing.trace("insights", shop_id=current_shop_id(),
                                                          tags=[f"period-{period_type.lower()}"]):
                # LangGraph supervisor + specialists (resume: continue from the last saved step)
                run_insights(run_id, job_id, user_id, period_type, anchor, resume=resume)
            job_service.finish(job_id, "insight_run", run_id, JobType.INSIGHTS_RUN.value)
        except Exception as e:  # noqa: BLE001
            log.exception("Insights run failed")
            with SessionLocal() as db:
                run = db.get(InsightRun, run_id)
                if run:
                    run.status = RunStatus.FAILED
                    db.commit()
            job_service.fail(job_id, f"Insights could not be generated: {str(e)[:200]}", JobType.INSIGHTS_RUN.value)


def resume_interrupted(db: Session) -> set[str]:
    """At start-up: insights runs a stopped server left half-done continue from their last saved step (one
    background thread each, in the run's shop). Returns their job ids so they are not marked failed."""
    from app.ai.graphs import checkpoints
    from app.core.tenant import shop_scope, system_scope

    if not checkpoints.enabled():
        return set()
    resumed: set[str] = set()
    with system_scope():
        runs = db.query(InsightRun).filter(InsightRun.status == RunStatus.RUNNING).all()
        todo = [(r.shop_id, r.id, r.job_id, r.created_by, r.period_type.lower(), r.period_start.isoformat())
                for r in runs]
    for shop_id, run_id, job_id, user_id, period_type, anchor in todo:
        try:
            if not checkpoints.pending(run_id):
                continue
        except Exception as e:  # noqa: BLE001
            log.warning("Could not read checkpoints of run %s: %s", run_id, e)
            continue
        log.info("Resuming insights run %s (shop %s) from its last saved step", run_id, shop_id)
        with shop_scope(shop_id):
            job_service.run_in_background(_run_insights, job_id, run_id, user_id, period_type, anchor, True,
                                          name=f"insights-{run_id}-resume")
        resumed.add(job_id)
    return resumed


def run_out(db: Session, run: InsightRun) -> dict:
    dv = data_version_service.current(db)
    pack = run.analysis_pack or {}
    facts = pack.get("_facts", {})
    plan = None
    if run.purchase_plan_id:
        try:
            plan = purchase_plan_service.summary(purchase_plan_service._get(db, run.purchase_plan_id))  # noqa: SLF001
        except AppError:
            plan = None
    return {
        "id": run.id, "job_id": run.job_id, "status": run.status.value, "period_type": run.period_type,
        "period_label": run.period_label, "period_start": run.period_start, "period_end": run.period_end,
        "created_at": run.created_at, "finished_at": run.finished_at, "models_used": run.models_used or [],
        "is_stale": dv > run.data_version, "changes_since": max(dv - run.data_version, 0),
        "data_sufficiency": (pack.get("data_sufficiency") or {}).get("level", "LOW"),
        "report": run.report, "stock_position": run.stock_position, "demand": run.demand,
        "anomalies": run.anomalies, "reorder": run.reorder, "budget": run.budget, "purchase_plan": plan,
        "facts": facts,
        "evidence": {"designs_of_interest": (pack.get("designs_of_interest") or [])[:40],
                     "categories": pack.get("categories") or [],
                     "anomaly_candidates": pack.get("anomaly_candidates") or [],
                     "reorder_baseline": (pack.get("reorder_baseline") or [])[:20]},
    }


def latest(db: Session) -> dict | None:
    run = (db.query(InsightRun).filter(InsightRun.status.in_([RunStatus.COMPLETE, RunStatus.PARTIAL]))
           .order_by(InsightRun.id.desc()).first())
    return run_out(db, run) if run else None


def get(db: Session, run_id: int) -> dict:
    run = db.get(InsightRun, run_id)
    if not run:
        raise AppError("RUN_NOT_FOUND", "Insights run not found", 404)
    return run_out(db, run)


def list_runs(db: Session, limit: int = 20) -> list[dict]:
    rows = db.query(InsightRun).order_by(InsightRun.id.desc()).limit(max(1, min(limit, 50))).all()
    return [{"id": r.id, "period_label": r.period_label, "status": r.status.value, "created_at": r.created_at,
             "models_used": r.models_used or [], "headline": (r.report or {}).get("headline"), "job_id": r.job_id}
            for r in rows]


def running_job(db: Session) -> dict | None:
    job = (db.query(Job).filter(Job.type == JobType.INSIGHTS_RUN, Job.status.in_([JobStatus.QUEUED, JobStatus.RUNNING]))
           .order_by(Job.created_at.desc()).first())
    return job_service.job_out(job) if job else None
