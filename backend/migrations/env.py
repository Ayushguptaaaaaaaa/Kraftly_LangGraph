"""Alembic environment: uses Kraftly's own engine and model metadata.

Two ways in:
- the `alembic` command line (developers): builds the engine from DATABASE_URL in backend/.env;
- `app.core.database.migrate()` (app startup): passes an open connection that already holds the
  migration advisory lock, in `config.attributes["connection"]`.
"""
from __future__ import annotations

from logging.config import fileConfig

from alembic import context
from sqlalchemy import text

import app.models  # noqa: F401  (registers every table on Base.metadata)
from app.core.database import Base, get_engine, include_object

config = context.config
target_metadata = Base.metadata


def run_migrations_offline() -> None:
    """`alembic upgrade head --sql`: print the SQL instead of running it."""
    from app.core.config import get_settings

    context.configure(url=get_settings().DATABASE_URL, target_metadata=target_metadata,
                      literal_binds=True, dialect_opts={"paramstyle": "named"}, compare_type=True,
                      include_object=include_object)
    with context.begin_transaction():
        context.run_migrations()


def _run(connection) -> None:
    context.configure(connection=connection, target_metadata=target_metadata, compare_type=True,
                      include_object=include_object)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connection = config.attributes.get("connection")
    if connection is not None:          # called from the app: keep the app's logging setup
        _run(connection)
        return
    if config.config_file_name is not None:
        fileConfig(config.config_file_name)
    with get_engine().connect() as conn:
        conn.execute(text("SELECT set_config('app.bypass_rls', 'on', true)"))   # data steps see every shop
        _run(conn)
        conn.commit()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
