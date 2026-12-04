"""The public demo shop (DEMO_SHOP_ENABLED): anyone can open it from the landing page without an account.

Visitors can try everything except account and destructive actions (see `NotDemo` in app/core/deps.py). It is
refilled with fresh demo data every DEMO_RESET_HOURS, checked when someone opens it, so no scheduler is needed.
"""
from __future__ import annotations

import logging
import secrets
import threading
from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from app.core.clock import now_utc
from app.core.config import get_settings
from app.core.database import SessionLocal, system_session
from app.core.errors import AppError
from app.core.tenant import shop_scope, start_thread
from app.models import Shop, User
from app.models.enums import Role
from app.services.shop_service import NewUser, ShopDetails, create_shop

log = logging.getLogger("kraftly.demo")
DEMO_SHOP_NAME = "Kraftly Demo Jewellers"
DEMO_USERNAME = "demo-owner"
LOADED_AT_KEY = "demo_loaded_at"
_reload_lock = threading.Lock()


def _demo_ids() -> tuple[int, int] | None:
    """(shop id, owner user id) of the demo shop."""
    with system_session() as s:
        row = (s.query(Shop.id, User.id).join(User, User.shop_id == Shop.id)
               .filter(Shop.is_demo.is_(True), User.role == Role.OWNER).order_by(Shop.id).first())
    return (row[0], row[1]) if row else None


def ensure(db: Session) -> None:
    """Startup: create the demo shop the first time, then fill it in the background."""
    if not get_settings().DEMO_SHOP_ENABLED or _demo_ids():
        return
    owner = NewUser(DEMO_USERNAME, secrets.token_urlsafe(24), Role.OWNER, "Demo Owner")   # nobody knows it
    shop = create_shop(db, DEMO_SHOP_NAME, [owner], ShopDetails(city="Jaipur", state="Rajasthan", is_demo=True))
    log.info("Demo shop created (id %s)", shop.id)
    reload_in_background()


def _needs_reload(db: Session) -> bool:
    from app.services import settings_service

    loaded = settings_service.get(db, LOADED_AT_KEY)
    if not loaded:
        return True
    hours = get_settings().DEMO_RESET_HOURS
    return now_utc() - datetime.fromisoformat(loaded) > timedelta(hours=hours)


def reload_in_background(force: bool = False) -> None:
    ids = _demo_ids()
    if ids:
        with shop_scope(ids[0]):
            start_thread(_reload, ids[1], force, name="demo-reload")


def _reload(owner_id: int, force: bool) -> None:
    from app.services import demo_data_service, settings_service

    if not _reload_lock.acquire(blocking=False):
        return                                  # another reload is running
    try:
        with SessionLocal() as db:
            if not force and not _needs_reload(db):
                return
            owner = db.get(User, owner_id)
            demo_data_service.load(db, owner, force=True)
            settings_service.set_value(db, LOADED_AT_KEY, now_utc().isoformat())
            db.commit()
            log.info("Demo shop refilled with fresh demo data")
    except Exception:  # noqa: BLE001 - a failed refill must not take the app down
        log.exception("Demo shop refill failed")
    finally:
        _reload_lock.release()


def open_demo(db: Session) -> User:
    """Sign a visitor in to the demo shop as its owner."""
    if not get_settings().DEMO_SHOP_ENABLED:
        raise AppError("NOT_FOUND", "The demo is not available.", 404)
    ids = _demo_ids()
    if not ids:
        raise AppError("DEMO_NOT_READY", "The demo is being set up. Please try again in a minute.", 503)
    shop_id, owner_id = ids
    with shop_scope(shop_id):
        stale = _needs_reload(db)
        user = db.get(User, owner_id)
        if stale:
            reload_in_background()
        return user
