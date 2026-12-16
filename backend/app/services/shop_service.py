"""Shops (tenants): creating a shop with its first users and settings, and startup housekeeping."""
from __future__ import annotations

import logging
from dataclasses import dataclass

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.clock import now_utc
from app.core.config import get_settings
from app.core.security import hash_password
from app.core.tenant import shop_scope, system_scope
from app.models import Shop, User
from app.models.enums import Role

log = logging.getLogger(__name__)


@dataclass
class NewUser:
    username: str
    password: str
    role: Role
    display_name: str
    email: str | None = None
    email_verified: bool = False


@dataclass
class ShopDetails:
    gstin: str | None = None
    email: str | None = None
    phone: str | None = None
    address: str | None = None
    city: str | None = None
    state: str | None = None
    pincode: str | None = None
    is_demo: bool = False

    def bill_address(self) -> str:
        place = ", ".join(p for p in (self.city, self.state) if p)
        if place and self.pincode:
            place = f"{place} {self.pincode}"
        return ", ".join(p for p in (self.address, place) if p)


def create_shop(db: Session, name: str, users: list[NewUser], details: ShopDetails | None = None,
                commit: bool = True) -> Shop:
    """Create a shop, its users and default settings in the caller's transaction."""
    from app.services import settings_service, subscription_service

    d = details or ShopDetails()
    with system_scope():
        shop = Shop(name=name.strip(), is_active=True, gstin=d.gstin, email=d.email, phone=d.phone, address=d.address,
                    city=d.city, state=d.state, pincode=d.pincode, is_demo=d.is_demo)
        if not d.is_demo:
            subscription_service.start_trial(shop)
        db.add(shop)
        db.flush()
    with shop_scope(shop.id):
        for u in users:
            db.add(User(username=u.username.strip().lower(), password_hash=hash_password(u.password), role=u.role,
                        display_name=u.display_name, email=u.email,
                        email_verified_at=now_utc() if u.email_verified else None))
        overrides = {"shop_name": shop.name, "shop_address": d.bill_address(), "shop_phone": d.phone or "",
                     "shop_gstin": d.gstin or ""}
        owner = next((u for u in users if u.role == Role.OWNER), None)
        if owner:
            overrides["owner_name"] = owner.display_name
        settings_service.seed(db, overrides=overrides, commit=False)
        db.flush()
    if commit:
        db.commit()
    return shop


def ensure_default_shop(db: Session) -> Shop | None:
    """First start: create the shop from SHOP_NAME with the SEED_* owner and admin logins (SEED_DEFAULT_SHOP)."""
    s = get_settings()
    if not s.SEED_DEFAULT_SHOP:
        return None
    with system_scope():
        if db.query(Shop.id).first():
            return None
    return create_shop(db, s.SHOP_NAME, [
        NewUser(s.SEED_OWNER_USERNAME, s.SEED_OWNER_PASSWORD, Role.OWNER, s.OWNER_NAME or "Owner"),
        NewUser(s.SEED_ADMIN_USERNAME, s.SEED_ADMIN_PASSWORD, Role.ADMIN, "Admin"),
    ])


def all_shop_ids(db: Session) -> list[int]:
    with system_scope():
        return [i for (i,) in db.query(Shop.id).order_by(Shop.id).all()]


def startup(db: Session) -> None:
    """Default shop on first start, new default settings for every shop, then clear jobs a restart killed."""
    from app.services import demo_shop_service, job_service, settings_service, subscription_service

    with system_scope():
        subscription_service.ensure_plans(db)
    ensure_default_shop(db)
    for shop_id in all_shop_ids(db):
        with shop_scope(shop_id):
            try:
                settings_service.seed(db)
            except IntegrityError:
                # The shop was deleted after we listed it: another replica's demo-pool upkeep removed an
                # expired demo shop. Nothing to seed; never let that crash the start-up.
                db.rollback()
                log.info("Shop %s was removed during start-up; skipped its default settings", shop_id)
    demo_shop_service.ensure(db)   # after seeding: its background upkeep deletes expired demo shops
    from app.services import insights_service

    resumed = insights_service.resume_interrupted(db)
    with system_scope():
        job_service.fail_orphans(db, keep=resumed)
