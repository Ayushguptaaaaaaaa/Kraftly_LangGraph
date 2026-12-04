"""Subscriptions: plans (shared by all shops) and the payments a shop submits for approval.

A shop's subscription lives on the shop row (plan, trial end, paid-until date); see subscription_service for
how its state (trial / active / grace / expired) is worked out.
"""
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import Boolean, Date, DateTime, ForeignKey, Index, Integer, Numeric, String, func, text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.core.tenant import TenantMixin
from app.models._base import TimestampMixin, enum_col
from app.models.enums import BillingPeriod, PaymentMethod, PaymentStatus


class Plan(TimestampMixin, Base):
    """A subscription plan. Not a shop table: every shop sees the same plans (a platform admin edits them)."""
    __tablename__ = "plans"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(30), unique=True)
    name: Mapped[str] = mapped_column(String(60))
    description: Mapped[str] = mapped_column(String(200), default="")
    price_monthly: Mapped[Decimal] = mapped_column(Numeric(10, 2))
    price_yearly: Mapped[Decimal] = mapped_column(Numeric(10, 2))
    max_staff: Mapped[int] = mapped_column(Integer)
    ai_reports_per_month: Mapped[int] = mapped_column(Integer)
    ai_chats_per_day: Mapped[int] = mapped_column(Integer)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)


class Payment(TenantMixin, Base):
    """A subscription payment the shop says it made (UPI / bank transfer), until a platform admin checks it."""
    __tablename__ = "payments"
    __table_args__ = (
        # the same bank reference can't pay for two subscriptions (rejected attempts don't count)
        Index("uq_payments_reference_live", "reference", unique=True, postgresql_where=text("status <> 'REJECTED'")),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    plan_id: Mapped[int] = mapped_column(ForeignKey("plans.id"))
    period: Mapped[BillingPeriod] = mapped_column(enum_col(BillingPeriod))
    amount: Mapped[Decimal] = mapped_column(Numeric(10, 2))
    method: Mapped[PaymentMethod] = mapped_column(enum_col(PaymentMethod))
    reference: Mapped[str] = mapped_column(String(40))          # UPI transaction id (UTR) or bank reference
    paid_on: Mapped[date] = mapped_column(Date)
    status: Mapped[PaymentStatus] = mapped_column(enum_col(PaymentStatus), default=PaymentStatus.PENDING)
    submitted_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    reviewed_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    review_note: Mapped[str | None] = mapped_column(String(300), nullable=True)
    receipt_number: Mapped[str | None] = mapped_column(String(20), unique=True, nullable=True)
    period_start: Mapped[date | None] = mapped_column(Date, nullable=True)
    period_end: Mapped[date | None] = mapped_column(Date, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ShopNotice(TenantMixin, Base):
    """A reminder the daily task has sent (plan ending soon, grace, expired): each one goes out once per period."""
    __tablename__ = "shop_notices"
    __table_args__ = (Index("uq_shop_notices_once", "shop_id", "kind", "period_key", unique=True),)

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(30))            # ends_7d / ends_3d / ends_1d / grace / expired
    period_key: Mapped[str] = mapped_column(String(20))      # the end date it is about (a new period resets it)
    sent_to: Mapped[int] = mapped_column(Integer, default=0)  # how many addresses it went to
    sent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
