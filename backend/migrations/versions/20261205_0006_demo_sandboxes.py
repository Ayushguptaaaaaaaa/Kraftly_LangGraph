"""Demo sandboxes: every visitor who opens the live demo gets a private copy of the demo shop. The shop row
records when the copy was ready and when a visitor took it (it is deleted DEMO_SANDBOX_HOURS later).

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-05
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006"
down_revision: str | Sequence[str] | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("shops", sa.Column("demo_ready_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("shops", sa.Column("demo_claimed_at", sa.DateTime(timezone=True), nullable=True))
    op.create_index("ix_shops_demo_pool", "shops", ["is_demo", "demo_claimed_at"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_shops_demo_pool", table_name="shops")
    op.drop_column("shops", "demo_claimed_at")
    op.drop_column("shops", "demo_ready_at")
