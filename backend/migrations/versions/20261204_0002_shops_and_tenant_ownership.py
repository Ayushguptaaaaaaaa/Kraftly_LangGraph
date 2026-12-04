"""Shops (tenants): every row belongs to a shop; PostgreSQL row-level security keeps shops apart.

Existing data (a database created before multi-tenancy) is moved into one shop, id 1.

Row-level security: each shop table gets one policy. A row is visible / writable when its shop_id equals the
transaction's `app.shop_id`, or when `app.bypass_rls` is 'on' (startup clean-up, login lookup, migrations).
FORCE makes the policies apply to the table owner as well, which is the role the app connects with.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-04
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: str | Sequence[str] | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SHOP_TABLES = [
    "users", "categories", "subcategories", "designs", "customers", "dealers", "bills", "stock_movements",
    "settings", "purchase_plans", "purchase_plan_items", "jobs", "insight_runs", "chat_sessions", "chat_messages",
    "audit_logs",
]

BYPASS = "current_setting('app.bypass_rls', true) = 'on'"
CURRENT_SHOP = "NULLIF(current_setting('app.shop_id', true), '')::int"


def _enable_rls(table: str, column: str) -> None:
    rule = f"{BYPASS} OR {column} = {CURRENT_SHOP}"
    op.execute(f'ALTER TABLE "{table}" ENABLE ROW LEVEL SECURITY')
    op.execute(f'ALTER TABLE "{table}" FORCE ROW LEVEL SECURITY')
    op.execute(f'CREATE POLICY shop_isolation ON "{table}" USING ({rule}) WITH CHECK ({rule})')


def _disable_rls(table: str) -> None:
    op.execute(f'DROP POLICY IF EXISTS shop_isolation ON "{table}"')
    op.execute(f'ALTER TABLE "{table}" NO FORCE ROW LEVEL SECURITY')
    op.execute(f'ALTER TABLE "{table}" DISABLE ROW LEVEL SECURITY')


def upgrade() -> None:
    op.create_table(
        "shops",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_shops")),
    )
    op.alter_column("shops", "is_active", server_default=None)

    # Data from before multi-tenancy becomes shop 1 (named after the old shop_name setting, if any).
    bind = op.get_bind()
    if bind.execute(sa.text("SELECT EXISTS (SELECT 1 FROM users)")).scalar():
        name = bind.execute(sa.text("SELECT value #>> '{}' FROM settings WHERE key = 'shop_name'")).scalar()
        bind.execute(sa.text("INSERT INTO shops (id, name, is_active) VALUES (1, :n, true)"),
                     {"n": name or "My Jewellers"})
        bind.execute(sa.text("SELECT setval(pg_get_serial_sequence('shops', 'id'), 1)"))

    for table in SHOP_TABLES:
        op.add_column(table, sa.Column("shop_id", sa.Integer(), nullable=True))
        op.execute(f'UPDATE "{table}" SET shop_id = 1')
        op.alter_column(table, "shop_id", nullable=False)
        op.create_foreign_key(op.f(f"fk_{table}_shop_id_shops"), table, "shops", ["shop_id"], ["id"],
                              ondelete="CASCADE")
        if table != "settings":
            op.create_index(op.f(f"ix_{table}_shop_id"), table, ["shop_id"])

    # settings: one row per (shop, key)
    op.drop_constraint("pk_settings", "settings", type_="primary")
    op.create_primary_key("pk_settings", "settings", ["shop_id", "key"])

    # business keys are unique per shop, not across all shops
    op.drop_constraint("uq_categories_name_key", "categories", type_="unique")
    op.drop_constraint("uq_categories_label_prefix", "categories", type_="unique")
    op.create_unique_constraint(op.f("uq_categories_shop_id_name_key"), "categories", ["shop_id", "name_key"])
    op.create_unique_constraint(op.f("uq_categories_shop_id_label_prefix"), "categories", ["shop_id", "label_prefix"])
    op.drop_index("ix_designs_label", table_name="designs")
    op.create_index(op.f("ix_designs_label"), "designs", ["label"])
    op.create_unique_constraint(op.f("uq_designs_shop_id_label"), "designs", ["shop_id", "label"])
    op.drop_constraint("uq_bills_number", "bills", type_="unique")
    op.create_unique_constraint(op.f("uq_bills_shop_id_number"), "bills", ["shop_id", "number"])

    for table in SHOP_TABLES:
        _enable_rls(table, "shop_id")
    _enable_rls("shops", "id")


def downgrade() -> None:
    for table in [*SHOP_TABLES, "shops"]:
        _disable_rls(table)
    op.drop_constraint("uq_bills_shop_id_number", "bills", type_="unique")
    op.create_unique_constraint("uq_bills_number", "bills", ["number"])
    op.drop_constraint("uq_designs_shop_id_label", "designs", type_="unique")
    op.drop_index("ix_designs_label", table_name="designs")
    op.create_index("ix_designs_label", "designs", ["label"], unique=True)
    op.drop_constraint("uq_categories_shop_id_label_prefix", "categories", type_="unique")
    op.drop_constraint("uq_categories_shop_id_name_key", "categories", type_="unique")
    op.create_unique_constraint("uq_categories_label_prefix", "categories", ["label_prefix"])
    op.create_unique_constraint("uq_categories_name_key", "categories", ["name_key"])
    op.drop_constraint("pk_settings", "settings", type_="primary")
    op.create_primary_key("pk_settings", "settings", ["key"])
    for table in SHOP_TABLES:
        op.drop_constraint(f"fk_{table}_shop_id_shops", table, type_="foreignkey")
        if table != "settings":
            op.drop_index(f"ix_{table}_shop_id", table_name=table)
        op.drop_column(table, "shop_id")
    op.drop_table("shops")
