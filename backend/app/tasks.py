"""Scheduled work, run as a separate short-lived process (an Azure Container Apps Job on a cron schedule):

    python -m app.tasks daily            # e.g. every day at 09:00 IST ("30 3 * * *" in UTC)
    python -m app.tasks daily --dry-run  # what it would do, nothing sent or deleted

The web app scales to zero, so it cannot keep its own timer. Every step is idempotent: running it twice the
same day sends nothing twice.

1. Plan reminders to shop owners: 7, 3 and 1 day(s) before the trial or paid period ends, when the grace days
   start, and once when the shop turns read-only. Each goes out once per period (table shop_notices).
2. Checkpoint clean-up: LangGraph checkpoints of insights runs that are no longer running.
3. Demo clean-up: visitors' demo shops older than DEMO_SANDBOX_HOURS are deleted.
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
from dataclasses import dataclass, field

from sqlalchemy.exc import IntegrityError

log = logging.getLogger("kraftly.tasks")

# days before the end -> notice kind (the most urgent one that applies is sent)
BEFORE_END = [(1, "ends_1d"), (3, "ends_3d"), (7, "ends_7d")]


@dataclass
class Summary:
    reminders: dict[str, int] = field(default_factory=dict)
    checkpoints_removed: int = 0
    demo_shops_removed: int = 0
    errors: list[str] = field(default_factory=list)


def notice_for(status: str, days_left: int | None) -> str | None:
    """Which reminder a shop is due, from its subscription state."""
    if days_left is None:
        return None
    if status in ("TRIAL", "ACTIVE"):
        return next((kind for days, kind in BEFORE_END if days_left <= days), None)
    if status == "GRACE":
        return "grace"
    if status == "EXPIRED" and days_left >= -30:      # only the recent ones; older shops have been told
        return "expired"
    return None


def _message(kind: str, status: str, shop_name: str, name: str, ends_on, plan_name: str) -> tuple[str, list[str]]:
    from app.core.config import get_settings

    what = "free trial" if status == "TRIAL" else f"{plan_name} plan"
    end = f"{ends_on:%d %b %Y}"
    if kind.startswith("ends_"):
        days = int(kind[5])
        when = "tomorrow" if days == 1 else f"in {days} days"
        return (f"Your Kraftly {what} ends {when}",
                [f"Namaste {name},", f"The {what} for {shop_name} ends on {end}.",
                 "Renew in Plan & billing to keep adding bills and stock without a break. Your data stays safe."])
    if kind == "grace":
        return ("Your Kraftly plan has ended",
                [f"Namaste {name},", f"The {what} for {shop_name} ended on {end}.",
                 f"You can keep working for {get_settings().GRACE_DAYS} more days. After that the shop turns "
                 "read-only until a payment is confirmed. Nothing is deleted."])
    return ("Your Kraftly shop is now read-only",
            [f"Namaste {name},", f"The plan for {shop_name} ended on {end} and the grace days are over.",
             "You can still see all your data and download reports. Renew in Plan & billing to add bills "
             "and stock again."])


def send_plan_reminders(dry_run: bool = False) -> dict[str, int]:
    from app.core import email as mailer
    from app.core.config import get_settings
    from app.core.database import SessionLocal
    from app.core.tenant import shop_scope, system_scope
    from app.models import Plan, Shop, ShopNotice, User
    from app.models.enums import Role
    from app.services import subscription_service

    counts: dict[str, int] = {}
    if not get_settings().BILLING_ENABLED:
        return counts
    with SessionLocal() as db, system_scope():
        shop_ids = [i for (i,) in db.query(Shop.id).filter(Shop.is_active.is_(True), Shop.is_demo.is_(False))
                    .order_by(Shop.id).all()]
    base = get_settings().APP_BASE_URL.rstrip("/")
    for shop_id in shop_ids:
        with shop_scope(shop_id), SessionLocal() as db:
            shop = db.get(Shop, shop_id)
            st = subscription_service.state(db, shop)
            kind = notice_for(st.status, st.days_left)
            if not kind or st.ends_on is None:
                continue
            key = st.ends_on.isoformat()
            if db.query(ShopNotice.id).filter(ShopNotice.kind == kind, ShopNotice.period_key == key).first():
                continue
            owners = db.query(User).filter(User.role == Role.OWNER, User.is_active.is_(True),
                                           User.email.is_not(None)).all()
            to = sorted({u.email for u in owners} | ({shop.email} if shop.email else set()))
            if not to:
                continue
            if dry_run:
                counts[kind] = counts.get(kind, 0) + 1
                continue
            db.add(ShopNotice(kind=kind, period_key=key, sent_to=len(to)))
            try:
                db.commit()                     # claim it first: a second run at the same time sends nothing
            except IntegrityError:
                db.rollback()
                continue
            plan = db.get(Plan, shop.plan_id) if shop.plan_id else st.plan
            name = owners[0].display_name if owners else "there"
            subject, lines = _message(kind, st.status, shop.name, name, st.ends_on, plan.name if plan else "Kraftly")
            text, page = mailer.render(subject, lines, ("Open Plan & billing", f"{base}/app/billing"))
            for address in to:
                mailer.send(address, subject, text, page)
            counts[kind] = counts.get(kind, 0) + 1
            log.info("Sent %s reminder to shop %s", kind, shop_id)
    return counts


def prune_checkpoints(dry_run: bool = False) -> int:
    """Checkpoint threads whose insights run is finished, failed or gone."""
    from sqlalchemy import text

    from app.ai.graphs import checkpoints
    from app.core.database import SessionLocal
    from app.core.tenant import system_scope
    from app.models import InsightRun
    from app.models.enums import RunStatus

    if not checkpoints.enabled():
        return 0
    checkpoints.saver()                                   # makes sure the tables exist
    with SessionLocal() as db, system_scope():
        threads = [t for (t,) in db.execute(text("SELECT DISTINCT thread_id FROM checkpoints")).all()]
        running = {f"insights-{i}" for (i,) in db.query(InsightRun.id)
                   .filter(InsightRun.status == RunStatus.RUNNING).all()}
    stale = [t for t in threads if t.startswith("insights-") and t not in running]
    if not dry_run:
        for t in stale:
            checkpoints.saver().delete_thread(t)
    return len(stale)


def demo_upkeep(dry_run: bool = False) -> int:
    """Delete visitors' demo shops whose time is up (the web app refills the pool when it next starts)."""
    from app.services import demo_shop_service

    if dry_run or not demo_shop_service.enabled():
        return 0
    return demo_shop_service.cleanup()


def daily(dry_run: bool = False) -> Summary:
    from app.core.config import get_settings
    from app.core.database import get_engine, migrate

    get_engine()
    if get_settings().DB_MIGRATE_ON_START:
        migrate()
    out = Summary()
    for name, step in (("reminders", send_plan_reminders), ("checkpoints", prune_checkpoints),
                       ("demo", demo_upkeep)):
        try:
            result = step(dry_run)
            if name == "reminders":
                out.reminders = result
            elif name == "checkpoints":
                out.checkpoints_removed = result
            else:
                out.demo_shops_removed = result
        except Exception as e:  # noqa: BLE001  (one failing step doesn't stop the others)
            log.exception("Daily task step %s failed", name)
            out.errors.append(f"{name}: {str(e)[:200]}")
    return out


def main(argv: list[str] | None = None) -> int:
    from app.core.config import get_settings
    from app.core.logging import setup_logging

    p = argparse.ArgumentParser(prog="python -m app.tasks")
    p.add_argument("task", choices=["daily"])
    p.add_argument("--dry-run", action="store_true")
    a = p.parse_args(argv)
    s = get_settings()
    setup_logging(s.LOG_LEVEL, s.LOG_FORMAT)
    summary = daily(a.dry_run)
    log.info("Daily task done: %s", json.dumps(summary.__dict__))
    if s.EMAIL_BACKEND == "acs":
        _wait_for_emails()
    return 1 if summary.errors else 0


def _wait_for_emails(timeout: float = 60) -> None:
    """ACS emails go out on background threads; let them finish before the job's process exits."""
    import threading
    import time

    end = time.time() + timeout
    for t in [t for t in threading.enumerate() if t.name == "email"]:
        t.join(max(0.0, end - time.time()))


if __name__ == "__main__":
    sys.exit(main())
