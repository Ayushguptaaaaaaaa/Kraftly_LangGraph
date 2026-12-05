"""Database engine, sessions and migrations (PostgreSQL + Alembic).

Kraftly runs on PostgreSQL only. The schema is managed by Alembic (`backend/migrations`), and the
app applies pending migrations at startup under a Postgres advisory lock, so two replicas starting
at the same time cannot migrate twice.
"""
from __future__ import annotations

import json
import logging
import math
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from sqlalchemy import MetaData, create_engine, text
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.core import tenant
from app.core.config import BACKEND_DIR, get_settings

# Stable constraint names, so Alembic can find and change constraints in later migrations.
NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

MIGRATION_LOCK_KEY = 72_6164_7466   # any constant: one migration run at a time across replicas


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


_engine: Engine | None = None
SessionLocal = sessionmaker(autoflush=False, expire_on_commit=False)
tenant.install(SessionLocal)   # shop filter, row stamping, row-level-security session variables


def _clean(value: Any) -> Any:
    """JSON has no NaN/Infinity and Postgres rejects them: store them as null."""
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, dict):
        return {k: _clean(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [_clean(v) for v in value]
    return value


def json_dumps(value: Any) -> str:
    try:
        return json.dumps(value, allow_nan=False)
    except ValueError:
        return json.dumps(_clean(value), allow_nan=False)


def init_engine(url: str | None = None, schema: str | None = None) -> Engine:
    """(Re)create the engine. `schema` pins the search_path (tests use a private schema)."""
    global _engine
    settings = get_settings()
    url = url or settings.DATABASE_URL
    schema = settings.DATABASE_SCHEMA if schema is None else schema
    if make_url(url).get_backend_name() != "postgresql":
        raise RuntimeError("Kraftly needs PostgreSQL: set DATABASE_URL=postgresql+psycopg://user:pass@host:port/db")
    connect_args: dict[str, Any] = {"connect_timeout": 10}
    if schema:
        connect_args["options"] = f"-csearch_path={schema}"
    if _engine is not None:
        _engine.dispose()
    _engine = create_engine(
        url,
        connect_args=connect_args,
        pool_pre_ping=True,          # serverless Postgres (Neon) closes idle connections
        pool_recycle=300,
        pool_size=settings.DB_POOL_SIZE,
        max_overflow=settings.DB_POOL_SIZE,
        json_serializer=json_dumps,
    )
    if schema:
        with _engine.begin() as conn:
            conn.execute(text(f'CREATE SCHEMA IF NOT EXISTS "{schema}"'))
    SessionLocal.configure(bind=_engine)
    return _engine


def get_engine() -> Engine:
    return _engine or init_engine()


def alembic_config():
    from alembic.config import Config

    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    return cfg


def include_object(obj, name, type_, reflected, compare_to) -> bool:
    """What Alembic manages: not the LangGraph checkpointer's own tables (app/ai/graphs/checkpoints.py)."""
    return not (type_ == "table" and name.startswith("checkpoint"))


def migrate(revision: str = "head") -> None:
    """Apply pending Alembic migrations (idempotent; safe with several replicas)."""
    from alembic import command

    cfg = alembic_config()
    with get_engine().begin() as conn:
        conn.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": MIGRATION_LOCK_KEY})
        conn.execute(text("SELECT set_config('app.bypass_rls', 'on', true)"))   # data steps see every shop
        cfg.attributes["connection"] = conn
        command.upgrade(cfg, revision)


BULK_TABLES = ("stock_movements", "bills", "designs", "customers", "dealers", "subcategories", "categories")


def refresh_stats(tables: tuple[str, ...] = BULK_TABLES) -> None:
    """ANALYZE after a bulk load, so Postgres plans with real row counts. Until autovacuum gets round to it
    (minutes, or never for a small table) a fresh shop's pages can be 100x slower: with "1 row" estimates the
    history list nested-loops 10,000 entries against every design. Best effort: a busy table is skipped."""
    try:
        with get_engine().begin() as conn:
            conn.execute(text("SET LOCAL lock_timeout = '5s'"))
            conn.execute(text("ANALYZE " + ", ".join(tables)))
    except Exception:  # noqa: BLE001
        logging.getLogger("kraftly.db").warning("ANALYZE after bulk load skipped", exc_info=True)


def current_revision() -> str | None:
    from alembic.runtime.migration import MigrationContext

    with get_engine().connect() as conn:
        return MigrationContext.configure(conn).get_current_revision()


def head_revision() -> str | None:
    from alembic.script import ScriptDirectory

    return ScriptDirectory.from_config(alembic_config()).get_current_head()


@contextmanager
def system_session() -> Iterator[Session]:
    """A separate, short session that sees every shop: for lookups before the shop is known (login, email
    links, "is this GSTIN taken?"). Its own transaction, so the caller's shop transaction keeps its limits."""
    get_engine()
    with tenant.system_scope(), SessionLocal() as db:
        yield db


def get_db() -> Iterator[Session]:
    get_engine()
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
