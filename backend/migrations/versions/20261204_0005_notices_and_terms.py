"""Ops: reminders the daily task has sent (shop_notices, a shop table with row-level security) and the terms
version each user accepted at sign-up.

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-04
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005"
down_revision: str | Sequence[str] | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table("shop_notices",
    sa.Column("id", sa.Integer(), nullable=False),
    sa.Column("kind", sa.String(length=30), nullable=False),
    sa.Column("period_key", sa.String(length=20), nullable=False),
    sa.Column("sent_to", sa.Integer(), nullable=False),
    sa.Column("sent_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
    sa.Column("shop_id", sa.Integer(), nullable=False),
    sa.ForeignKeyConstraint(["shop_id"], ["shops.id"], name=op.f("fk_shop_notices_shop_id_shops"), ondelete="CASCADE"),
    sa.PrimaryKeyConstraint("id", name=op.f("pk_shop_notices")),
    )
    op.create_index(op.f("ix_shop_notices_shop_id"), "shop_notices", ["shop_id"], unique=False)
    op.create_index("uq_shop_notices_once", "shop_notices", ["shop_id", "kind", "period_key"], unique=True)
    op.add_column("users", sa.Column("terms_version", sa.String(length=20), nullable=True))
    op.add_column("users", sa.Column("terms_accepted_at", sa.DateTime(timezone=True), nullable=True))
    rule = ("current_setting('app.bypass_rls', true) = 'on' OR "
            "shop_id = NULLIF(current_setting('app.shop_id', true), '')::int")
    op.execute("ALTER TABLE shop_notices ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE shop_notices FORCE ROW LEVEL SECURITY")
    op.execute(f"CREATE POLICY shop_isolation ON shop_notices USING ({rule}) WITH CHECK ({rule})")


def downgrade() -> None:
    op.execute("DROP POLICY IF EXISTS shop_isolation ON shop_notices")
    op.drop_column("users", "terms_accepted_at")
    op.drop_column("users", "terms_version")
    op.drop_index("uq_shop_notices_once", table_name="shop_notices")
    op.drop_index(op.f("ix_shop_notices_shop_id"), table_name="shop_notices")
    op.drop_table("shop_notices")
