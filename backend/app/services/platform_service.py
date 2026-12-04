"""Kraftly platform admin: every shop at a glance, suspend / re-activate a shop. (Payments approval joins in M4.)

Only users with `is_platform_admin` reach this (scripts/make_platform_admin.py). Reads across shops use a
separate system session; every change is written to the audit log of the admin's own shop.
"""
from __future__ import annotations

from datetime import timedelta

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.clock import now_utc
from app.core.database import system_session
from app.core.errors import AppError
from app.models import Bill, Design, Payment, Shop, User
from app.models.enums import PaymentStatus, Role
from app.services import audit_service, subscription_service


def shops(q: str | None = None) -> dict:
    with system_session() as s:
        users = (s.query(User.shop_id, func.count(User.id).label("users"),
                         func.max(User.last_login_at).label("last_login"))
                 .group_by(User.shop_id).subquery())
        designs = s.query(Design.shop_id, func.count(Design.id).label("designs")).group_by(Design.shop_id).subquery()
        bills = s.query(Bill.shop_id, func.count(Bill.id).label("bills")).group_by(Bill.shop_id).subquery()
        owners = (s.query(User.shop_id, func.min(User.id).label("owner_id")).filter(User.role == Role.OWNER)
                  .group_by(User.shop_id).subquery())
        query = (s.query(Shop, users.c.users, users.c.last_login, designs.c.designs, bills.c.bills, User)
                 .outerjoin(users, users.c.shop_id == Shop.id)
                 .outerjoin(designs, designs.c.shop_id == Shop.id)
                 .outerjoin(bills, bills.c.shop_id == Shop.id)
                 .outerjoin(owners, owners.c.shop_id == Shop.id)
                 .outerjoin(User, User.id == owners.c.owner_id)
                 .filter(Shop.is_demo.is_(False)))      # visitors' demo shops are counted in stats, not listed
        if q:
            like = f"%{q.strip()}%"
            query = query.filter(Shop.name.ilike(like) | Shop.gstin.ilike(like) | Shop.city.ilike(like)
                                 | Shop.email.ilike(like))
        rows = query.order_by(Shop.created_at.desc()).all()
        items = [{
            "id": shop.id, "name": shop.name, "gstin": shop.gstin, "city": shop.city, "state": shop.state,
            "phone": shop.phone, "email": shop.email, "is_active": shop.is_active, "is_demo": shop.is_demo,
            "created_at": shop.created_at, "users": n_users or 0, "last_login_at": last_login,
            "designs": n_designs or 0, "bills": n_bills or 0,
            "owner": {"name": owner.display_name, "email": owner.email,
                      "verified": owner.email is None or owner.email_verified_at is not None} if owner else None,
            "subscription": subscription_service.subscription_summary(s, shop),
        } for shop, n_users, last_login, n_designs, n_bills, owner in rows]
        week_ago = now_utc() - timedelta(days=7)
        stats = {
            "shops": s.query(func.count(Shop.id)).filter(Shop.is_demo.is_(False)).scalar() or 0,
            "active": s.query(func.count(Shop.id)).filter(Shop.is_active.is_(True), Shop.is_demo.is_(False))
            .scalar() or 0,
            "new_this_week": s.query(func.count(Shop.id)).filter(Shop.created_at >= week_ago,
                                                                 Shop.is_demo.is_(False)).scalar() or 0,
            "unverified": sum(1 for i in items if i["owner"] and not i["owner"]["verified"]),
            "paying": sum(1 for i in items if i["subscription"]["status"] == "ACTIVE"),
            "payments_to_check": s.query(func.count(Payment.id)).filter(Payment.status == PaymentStatus.PENDING)
            .scalar() or 0,
        }
    from app.ai import guardrails

    stats["guardrails"] = guardrails.stats()     # since the last start, all shops (platform admins only)
    from app.services import demo_shop_service

    stats["demo"] = demo_shop_service.stats()
    return {"items": items, "stats": stats}


def set_shop_active(db: Session, admin: User, shop_id: int, active: bool) -> dict:
    if shop_id == admin.shop_id and not active:
        raise AppError("FORBIDDEN", "You can't suspend your own shop.", 403)
    with system_session() as s:
        shop = s.get(Shop, shop_id)
        if not shop:
            raise AppError("NOT_FOUND", "Shop not found.", 404)
        before = shop.is_active
        shop.is_active = active
        s.commit()
    audit_service.log(db, admin, "SHOP_ACTIVE" if active else "SHOP_SUSPEND", "shop", shop_id,
                      before={"is_active": before}, after={"is_active": active})
    db.commit()
    return {"id": shop_id, "is_active": active}
