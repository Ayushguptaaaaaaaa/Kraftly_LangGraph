"""Kraftly platform admin (all shops): /api/v1/platform/... Only for users with is_platform_admin."""
from __future__ import annotations

from datetime import date
from decimal import Decimal

from fastapi import APIRouter, Depends
from pydantic import Field
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import get_db
from app.core.deps import PlatformAdmin
from app.core.errors import AppError
from app.models import User
from app.schemas.common import In
from app.services import demo_shop_service, platform_service, subscription_service

router = APIRouter(prefix="/platform", tags=["platform"])


class ShopPatch(In):
    is_active: bool


class ReviewIn(In):
    approve: bool
    note: str | None = Field(default=None, max_length=300)


class PlanPatch(In):
    name: str | None = Field(default=None, min_length=1, max_length=60)
    description: str | None = Field(default=None, max_length=200)
    price_monthly: Decimal | None = Field(default=None, ge=0, le=1_000_000)
    price_yearly: Decimal | None = Field(default=None, ge=0, le=10_000_000)
    max_staff: int | None = Field(default=None, ge=0, le=1000)
    ai_reports_per_month: int | None = Field(default=None, ge=0, le=100_000)
    ai_chats_per_day: int | None = Field(default=None, ge=0, le=100_000)
    is_active: bool | None = None
    sort_order: int | None = Field(default=None, ge=0, le=100)


class SubscriptionIn(In):
    plan_id: int | None = None
    paid_until: date | None = None
    trial_days: int | None = Field(default=None, ge=1, le=365)


@router.get("/shops")
def shops(q: str | None = None, _: User = PlatformAdmin):
    return platform_service.shops(q)


@router.patch("/shops/{shop_id}")
def set_shop(shop_id: int, body: ShopPatch, db: Session = Depends(get_db), user: User = PlatformAdmin):
    return platform_service.set_shop_active(db, user, shop_id, body.is_active)


@router.get("/payments")
def payments(_: User = PlatformAdmin):
    """Payments from every shop, the ones waiting for a check first."""
    return subscription_service.pending_payments()


@router.post("/payments/{payment_id}/review")
def review_payment(payment_id: int, body: ReviewIn, db: Session = Depends(get_db), user: User = PlatformAdmin):
    return subscription_service.review_payment(db, user, payment_id, body.approve, body.note)


@router.get("/plans")
def plans(db: Session = Depends(get_db), _: User = PlatformAdmin):
    return subscription_service.plans(db, include_inactive=True)


@router.patch("/plans/{plan_id}")
def update_plan(plan_id: int, body: PlanPatch, db: Session = Depends(get_db), user: User = PlatformAdmin):
    return subscription_service.update_plan(db, user, plan_id, body.model_dump(exclude_unset=True))


@router.put("/shops/{shop_id}/subscription")
def set_subscription(shop_id: int, body: SubscriptionIn, db: Session = Depends(get_db), user: User = PlatformAdmin):
    """Give a shop a plan until a date (a pilot customer, a payment made another way) or extend its trial."""
    return subscription_service.set_subscription(db, user, shop_id, body.plan_id, body.paid_until, body.trial_days)


@router.post("/demo/reload", status_code=202)
def reload_demo(_: User = PlatformAdmin):
    if not get_settings().DEMO_SHOP_ENABLED:
        raise AppError("NOT_FOUND", "The demo is switched off (DEMO_SHOP_ENABLED).", 404)
    demo_shop_service.rebuild()
    return {"ok": True, "message": "Fresh demo shops are being prepared. Demo shops visitors have open stay as they are."}
