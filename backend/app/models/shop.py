"""A shop (tenant): one jewellery business. Every other table's rows belong to exactly one shop."""
from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import Boolean, Date, DateTime, ForeignKey, Index, String, false
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.models._base import TimestampMixin


class Shop(TimestampMixin, Base):
    __tablename__ = "shops"
    __table_args__ = (Index("ix_shops_demo_pool", "is_demo", "demo_claimed_at"),)   # finding a free demo shop

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    # the business, as given at sign-up (the GSTIN identifies it: one account per GSTIN)
    gstin: Mapped[str | None] = mapped_column(String(15), unique=True, nullable=True)
    email: Mapped[str | None] = mapped_column(String(254), nullable=True)
    phone: Mapped[str | None] = mapped_column(String(20), nullable=True)
    address: Mapped[str | None] = mapped_column(String(200), nullable=True)
    city: Mapped[str | None] = mapped_column(String(80), nullable=True)
    state: Mapped[str | None] = mapped_column(String(60), nullable=True)
    pincode: Mapped[str | None] = mapped_column(String(6), nullable=True)
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    # demo sandboxes (app/services/demo_shop_service.py): filled and ready / taken by a visitor
    demo_ready_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    demo_claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # subscription (app/services/subscription_service.py)
    plan_id: Mapped[int | None] = mapped_column(ForeignKey("plans.id"), nullable=True)
    trial_ends_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    paid_until: Mapped[date | None] = mapped_column(Date, nullable=True)
