"""The live demo (DEMO_SHOP_ENABLED): "Try the live demo" on the landing page, no account needed.

Every visitor gets a private demo shop of their own (a "sandbox"): the demo catalogue with 12 months of
purchases, sales and bills, plus an AI insights report. What one visitor changes, imports or deletes nobody else
sees, and every visitor starts from the same data.

* A few shops (DEMO_POOL_SIZE) are filled in the background ahead of time, so the demo opens at once.
* A visitor's shop is deleted DEMO_SANDBOX_HOURS after they open it; a ready shop nobody opened is refilled
  after a day, so its dates stay current. At most DEMO_MAX_SHOPS demo shops exist at a time; when they are all
  taken, the one opened longest ago (over RECYCLE_AFTER) makes room for the new visitor.
* The visitor's device keeps a signed come-back key: opening the demo again (new tab, closed browser, signed
  out) returns to the same shop instead of using up another one. The login lasts as long as the shop.
* No scheduler is needed: the pool is topped up at start-up, whenever someone opens the demo, and by the daily
  task (python -m app.tasks daily).

Visitors can do everything a shop owner can (import, reset, settings, the purchase screens), except account
changes, staff invites and real payments (see NotDemo in app/core/deps.py and checkout_service).
"""
from __future__ import annotations

import logging
import secrets
import threading
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete

from app.core.clock import now_utc
from app.core.config import get_settings
from app.core.database import Base, SessionLocal, refresh_stats, system_session
from app.core.errors import AppError
from app.core.security import create_demo_resume_key, read_demo_resume_key
from app.core.tenant import shop_scope, start_thread, system_scope
from app.models import Job, Shop, User
from app.models.enums import JobStatus, Role
from app.services.shop_service import NewUser, ShopDetails, create_shop

log = logging.getLogger("kraftly.demo")
DEMO_SHOP_NAME = "Kraftly Demo Jewellers"
DEMO_DETAILS = dict(phone="9876543210", address="14 Johari Bazaar", city="Jaipur", state="Rajasthan",
                    pincode="302003")
UNCLAIMED_MAX_AGE = timedelta(hours=20)    # a ready shop nobody took is refilled, so "today" stays today
BROKEN_BUILD_AGE = timedelta(minutes=30)   # a shop still not ready after this was left half-built
AI_REPORT_WAIT_SECONDS = 600
RECYCLE_AFTER = timedelta(hours=2)    # when the demo is full, shops opened longer ago than this make room
_build_lock = threading.Lock()


def enabled() -> bool:
    return get_settings().DEMO_SHOP_ENABLED


# ---------------------------------------------------------------- opening the demo
@dataclass
class DemoVisit:
    owner: User
    ends_at: datetime    # when this demo shop is deleted: the login lasts exactly as long
    resume_key: str      # the device keeps it and sends it back to return to this same shop


def open_demo(db, resume: str | None = None) -> DemoVisit:
    """Give the visitor their demo shop and its owner (the caller signs them in). A device that already has a
    demo shop (it sends its come-back key) gets the same shop back: a new tab or a closed browser on a phone
    must not use up another shop, or the demo fills up with abandoned shops and turns visitors away."""
    if not enabled():
        raise AppError("NOT_FOUND", "The demo is not available.", 404)
    claimed = _resume(resume) if resume else None
    if claimed:
        log.info("Demo shop %s reopened by its visitor", claimed[0])
    else:
        claimed = _claim()
        # full: wait for a shop already being filled, else free the oldest one; only if neither, the demo is busy
        if (not claimed and _count() >= get_settings().DEMO_MAX_SHOPS and not _count(building=True)
                and not _recycle_oldest()):
            maintain_in_background()
            raise AppError("DEMO_BUSY", "The demo is very busy right now. Please try again in a few minutes.", 503)
        maintain_in_background()                   # top the pool up again (and fill the place just freed)
        if not claimed:
            raise AppError("DEMO_NOT_READY", "Your demo shop is being prepared. This takes about a minute.", 503,
                           {"retry_after": 10})
    shop_id, owner_id, claimed_at = claimed
    ends_at = (claimed_at + timedelta(hours=get_settings().DEMO_SANDBOX_HOURS)).astimezone(UTC)
    with shop_scope(shop_id):
        owner = db.get(User, owner_id)
    return DemoVisit(owner, ends_at, create_demo_resume_key(shop_id, owner_id, ends_at))


def _resume(key: str) -> tuple[int, int, datetime] | None:
    """The shop a come-back key points to, if that demo shop still exists and is still the visitor's."""
    found = read_demo_resume_key(key)
    if not found:
        return None
    shop_id, owner_id = found
    with system_session() as s:
        shop = s.get(Shop, shop_id)
        if not shop or not shop.is_demo or shop.demo_claimed_at is None:
            return None
        if now_utc() - shop.demo_claimed_at > timedelta(hours=get_settings().DEMO_SANDBOX_HOURS):
            return None                                # its time is up (clean-up has not run yet)
        owner_ok = s.query(User.id).filter(User.id == owner_id, User.shop_id == shop_id, User.is_active.is_(True),
                                           User.role == Role.OWNER).scalar()
        return (shop_id, owner_id, shop.demo_claimed_at) if owner_ok else None


def _recycle_oldest() -> bool:
    """All demo places are taken: free the one opened longest ago (at least RECYCLE_AFTER ago), so a new visitor
    is never turned away just because earlier visitors left their shops behind."""
    with system_session() as s:
        oldest = (s.query(Shop.id).filter(Shop.is_demo.is_(True), Shop.demo_claimed_at.is_not(None),
                                          Shop.demo_claimed_at < now_utc() - RECYCLE_AFTER)
                  .order_by(Shop.demo_claimed_at).limit(1).scalar())
    if oldest is None:
        return False
    log.info("Demo is full: removing the oldest opened demo shop %s to make room", oldest)
    delete_shop(oldest)
    return True


def _claim() -> tuple[int, int, datetime] | None:
    with system_session() as s:
        shop = (s.query(Shop).filter(Shop.is_demo.is_(True), Shop.demo_ready_at.is_not(None),
                                     Shop.demo_claimed_at.is_(None))
                .order_by(Shop.demo_ready_at.desc()).with_for_update(skip_locked=True).first())
        if not shop:
            return None
        claimed_at = shop.demo_claimed_at = now_utc()
        shop_id = shop.id
        owner_id = s.query(User.id).filter(User.shop_id == shop_id, User.role == Role.OWNER).scalar()
        s.commit()
    log.info("Demo shop %s opened by a visitor", shop_id)
    return shop_id, owner_id, claimed_at


# ---------------------------------------------------------------- keeping the pool filled
def ensure(db=None) -> None:  # noqa: ARG001 - called at start-up with the start-up session
    if enabled():
        maintain_in_background()


def maintain_in_background() -> None:
    with system_scope():
        start_thread(maintain, name="demo-pool")


def maintain() -> dict:
    """Delete expired demo shops, then fill new ones until DEMO_POOL_SIZE are ready. One run at a time."""
    if not enabled() or not _build_lock.acquire(blocking=False):
        return {"skipped": True}
    try:
        removed = cleanup()
        built = 0
        s = get_settings()
        while enabled() and _count(ready_unclaimed=True) < s.DEMO_POOL_SIZE and _count() < s.DEMO_MAX_SHOPS:
            if build_one() is None:
                break
            built += 1
        return {"removed": removed, "built": built}
    except Exception:  # noqa: BLE001 - the demo must never take the app down
        log.exception("Demo pool upkeep failed")
        return {"error": True}
    finally:
        _build_lock.release()


def _count(ready_unclaimed: bool = False, building: bool = False) -> int:
    with system_session() as s:
        q = s.query(Shop.id).filter(Shop.is_demo.is_(True))
        if building:                                   # being filled right now (not stuck half-built)
            q = q.filter(Shop.demo_ready_at.is_(None), Shop.created_at > now_utc() - BROKEN_BUILD_AGE)
        if ready_unclaimed:
            q = q.filter(Shop.demo_ready_at.is_not(None), Shop.demo_claimed_at.is_(None))
        return q.count()


def build_one() -> int | None:
    """Create a demo shop, fill it, write its AI report, and put it in the pool. Returns the shop id."""
    from app.services import demo_data_service

    started = time.monotonic()
    with system_scope(), SessionLocal() as db:
        owner = NewUser(f"demo-{secrets.token_hex(6)}", secrets.token_urlsafe(24), Role.OWNER, "Demo Owner")
        shop_id = create_shop(db, DEMO_SHOP_NAME, [owner], ShopDetails(is_demo=True, **DEMO_DETAILS)).id
    try:
        with shop_scope(shop_id), SessionLocal() as db:
            user = db.query(User).filter(User.role == Role.OWNER).one()
            result = demo_data_service.load(db, user)
            user_id = user.id
        with system_session() as s:
            s.get(Shop, shop_id).demo_ready_at = now_utc()      # usable now; the AI report follows
            s.commit()
        refresh_stats()   # ~10,000 new rows: without fresh statistics the shop's pages plan badly
        log.info("Demo shop %s filled: %s designs, %s entries in %.1fs", shop_id, result["designs"],
                 result["movements"], time.monotonic() - started)
    except Exception:  # noqa: BLE001
        log.exception("Filling demo shop %s failed; removing it", shop_id)
        delete_shop(shop_id)
        return None
    if get_settings().DEMO_AI_REPORT:
        _write_ai_report(shop_id, user_id)
    return shop_id


def _write_ai_report(shop_id: int, user_id: int) -> None:
    """Run the insights agents once for the month, so the visitor finds a report waiting. Waits for it (the AI
    runs one report at a time anyway). If Gemini is unavailable the agents' rule-based fallback still writes it."""
    from app.services import insights_service

    try:
        with shop_scope(shop_id), SessionLocal() as db:
            job_id = insights_service.start_run(db, db.get(User, user_id), "month", None)["job_id"]
    except AppError as e:
        log.warning("No AI report for demo shop %s: %s", shop_id, e.message)
        return
    deadline = time.monotonic() + AI_REPORT_WAIT_SECONDS
    while time.monotonic() < deadline:
        time.sleep(3)
        with shop_scope(shop_id), SessionLocal() as db:
            job = db.get(Job, job_id)
            if not job or job.status not in (JobStatus.QUEUED, JobStatus.RUNNING):
                return


# ---------------------------------------------------------------- clean-up
def cleanup() -> int:
    """Delete demo shops whose time is up, ready ones nobody opened for a day, and half-built ones."""
    s = get_settings()
    now = now_utc()
    with system_session() as db:
        rows = db.query(Shop.id, Shop.demo_ready_at, Shop.demo_claimed_at, Shop.created_at).filter(
            Shop.is_demo.is_(True)).all()
    doomed = []
    for shop_id, ready, claimed, created in rows:
        if claimed is not None:
            expired = now - claimed > timedelta(hours=s.DEMO_SANDBOX_HOURS)
        elif ready is not None:
            expired = now - ready > UNCLAIMED_MAX_AGE
        else:
            expired = created is None or now - created > BROKEN_BUILD_AGE
        if expired:
            doomed.append(shop_id)
    for shop_id in doomed:
        delete_shop(shop_id)
    if doomed:
        log.info("Removed %s expired demo shop(s)", len(doomed))
    return len(doomed)


def delete_shop(shop_id: int) -> None:
    """Remove a demo shop and everything in it (every shop table, then the shop, then its photos)."""
    with system_session() as db:
        shop = db.get(Shop, shop_id)
        if not shop or not shop.is_demo:
            return                                # never touches a real shop
        for table in reversed(Base.metadata.sorted_tables):
            if "shop_id" in table.c:
                db.execute(delete(table).where(table.c.shop_id == shop_id))
        db.execute(delete(Shop.__table__).where(Shop.__table__.c.id == shop_id))
        db.commit()
    try:
        from app.core.storage import photos

        photos().delete_prefix(f"shop_{shop_id}")
    except Exception:  # noqa: BLE001
        log.warning("Could not remove the photos of demo shop %s", shop_id)


def rebuild() -> None:
    """Platform admin: replace the ready (unopened) demo shops with freshly filled ones."""
    with system_session() as db:
        ids = [i for (i,) in db.query(Shop.id).filter(Shop.is_demo.is_(True), Shop.demo_claimed_at.is_(None))]
    for shop_id in ids:
        delete_shop(shop_id)
    maintain_in_background()


def stats() -> dict:
    with system_session() as db:
        base = db.query(Shop.id).filter(Shop.is_demo.is_(True))
        return {"ready": base.filter(Shop.demo_ready_at.is_not(None), Shop.demo_claimed_at.is_(None)).count(),
                "in_use": base.filter(Shop.demo_claimed_at.is_not(None)).count(),
                "opened_today": base.filter(Shop.demo_claimed_at >= now_utc() - timedelta(days=1)).count()}
