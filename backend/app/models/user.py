from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, Integer, String, false
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.core.tenant import TenantMixin
from app.models._base import TimestampMixin, enum_col
from app.models.enums import Role


class User(TenantMixin, TimestampMixin, Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(50), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(200))
    role: Mapped[Role] = mapped_column(enum_col(Role))
    display_name: Mapped[str] = mapped_column(String(100))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # sign-up accounts log in with their email; the first shop's seeded users only have a username
    email: Mapped[str | None] = mapped_column(String(254), unique=True, nullable=True)
    email_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # part of every login token: bumping it (password reset, deactivation) signs the user out everywhere
    token_version: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    # Kraftly staff who look after all shops (set with scripts/make_platform_admin.py)
    is_platform_admin: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    # the Terms / Privacy version the user agreed to at sign-up (frontend/src/pages/legal)
    terms_version: Mapped[str | None] = mapped_column(String(20), nullable=True)
    terms_accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
