"""Plan & billing for the signed-in shop: status and usage, plans, how to pay, submit a payment, receipts."""
from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, Response
from pydantic import Field
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.deps import CurrentUser, NotDemo, OwnerOnly
from app.models import User
from app.models.enums import BillingPeriod, PaymentMethod
from app.schemas.common import In
from app.services import checkout_service, subscription_service

router = APIRouter(prefix="/billing", tags=["billing"])


class PaymentIn(In):
    plan_id: int
    period: BillingPeriod
    method: PaymentMethod
    reference: str = Field(min_length=1, max_length=60)
    paid_on: date


@router.get("")
def overview(db: Session = Depends(get_db), _: User = CurrentUser):
    """Status, limits and usage (everyone in the shop sees whether the plan is running out)."""
    return subscription_service.overview(db)


@router.get("/pay-info")
def pay_info(plan_id: int, period: BillingPeriod, db: Session = Depends(get_db), _: User = OwnerOnly):
    return subscription_service.pay_info(db, plan_id, period)


@router.post("/payments", status_code=201)
def submit_payment(body: PaymentIn, db: Session = Depends(get_db), user: User = OwnerOnly, _: User = NotDemo):
    return subscription_service.submit_payment(db, user, body.plan_id, body.period, body.method, body.reference,
                                               body.paid_on)


class CheckoutIn(In):
    plan_id: int
    period: BillingPeriod
    email: str = Field(min_length=3, max_length=254)
    method: str = Field(max_length=20)


class CheckoutPayIn(In):
    order_id: str = Field(min_length=10, max_length=2000)
    details: dict = Field(default_factory=dict)


@router.get("/checkout/methods")
def checkout_methods(db: Session = Depends(get_db), _: User = OwnerOnly):
    """Payment methods for online checkout (the live demo's gateway, or a connected one)."""
    return checkout_service.methods(db)


@router.post("/checkout", status_code=201)
def start_checkout(body: CheckoutIn, db: Session = Depends(get_db), user: User = OwnerOnly):
    """Create an order: the amount comes from the plan in the database."""
    return checkout_service.create_order(db, user, body.plan_id, body.period, body.email, body.method)


@router.post("/checkout/pay")
def pay_checkout(body: CheckoutPayIn, db: Session = Depends(get_db), user: User = OwnerOnly):
    """Pay an order. Card numbers never reach Kraftly: only the brand, the last 4 digits and debit / credit."""
    return checkout_service.confirm(db, user, body.order_id, body.details)


@router.get("/payments/{payment_id}/receipt")
def receipt(payment_id: int, db: Session = Depends(get_db), _: User = OwnerOnly):
    name, data = subscription_service.receipt_pdf(db, payment_id)
    return Response(data, media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="{name}"'})
