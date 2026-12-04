"""Shops (tenants): creating a shop with its first users and settings, and startup housekeeping."""
from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.security import hash_password
from app.core.tenant import shop_scope, system_scope
from app.models import Shop, User
from app.models.enums import Role


@dataclass
class NewUser:
    username: str
    password: str
    role: Role
    display_name: str


def create_shop(db: Session, name: str, users: list[NewUser]) -> Shop:
    """Create a shop, its users and default settings in the caller's transaction (commits)."""
    from app.services import settings_service

    with system_scope():
        shop = Shop(name=name.strip(), is_active=True)
        db.add(shop)
        db.flush()
    with shop_scope(shop.id):
        for u in users:
            db.add(User(username=u.username.strip().lower(), password_hash=hash_password(u.password), role=u.role,
                        display_name=u.display_name))
        settings_service.seed(db, overrides={"shop_name": shop.name})
    db.commit()
    return shop


def ensure_default_shop(db: Session) -> Shop | None:
    """First start: create the shop from SHOP_NAME with the SEED_* owner and admin logins."""
    s = get_settings()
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
    from app.services import job_service, settings_service

    ensure_default_shop(db)
    for shop_id in all_shop_ids(db):
        with shop_scope(shop_id):
            settings_service.seed(db)
    with system_scope():
        job_service.fail_orphans(db)
