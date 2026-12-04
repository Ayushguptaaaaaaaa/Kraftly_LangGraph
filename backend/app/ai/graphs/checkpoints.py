"""Durable insights runs: a LangGraph Postgres checkpointer.

Every finished step of an insights run is saved (thread "insights-<run_id>"). If the container stops mid-run
(scale to zero, a deploy, a crash) the run continues from its last finished step at the next start, instead of
failing and spending the shop's AI budget again. Checkpoints hold the graph state (facts pack and agent outputs,
customer names already masked) and are deleted as soon as the run is saved or given up.

Tables (checkpoints, checkpoint_blobs, checkpoint_writes, checkpoint_migrations) live next to the app's tables
and are created by the checkpointer's own migrations; they carry no shop data in clear and have no shop_id.
"""
from __future__ import annotations

import logging
import threading
from typing import Any

from sqlalchemy.engine import make_url

from app.core.config import get_settings

log = logging.getLogger("app.ai.checkpoints")
SETUP_LOCK_KEY = 7_242_031_118           # advisory lock while the checkpoint tables are created
_lock = threading.Lock()
_savers: dict[str, Any] = {}


def enabled() -> bool:
    return get_settings().GRAPH_CHECKPOINTS


def thread_id(run_id: int) -> str:
    return f"insights-{run_id}"


def _conninfo() -> tuple[str, dict]:
    s = get_settings()
    url = make_url(s.DATABASE_URL).set(drivername="postgresql")
    kwargs: dict[str, Any] = {"autocommit": True, "prepare_threshold": None}   # works through Neon's pooler
    if s.DATABASE_SCHEMA:
        kwargs["options"] = f"-csearch_path={s.DATABASE_SCHEMA}"
    return url.render_as_string(hide_password=False), kwargs


def saver():
    """The Postgres checkpointer for the current database (created and migrated on first use)."""
    from langgraph.checkpoint.postgres import PostgresSaver
    from psycopg.rows import dict_row
    from psycopg_pool import ConnectionPool

    conninfo, kwargs = _conninfo()
    key = f"{conninfo}|{kwargs.get('options', '')}"
    with _lock:
        if key not in _savers:
            pool = ConnectionPool(conninfo, min_size=0, max_size=2, open=True,
                                  kwargs={**kwargs, "row_factory": dict_row}, name="checkpoints")
            with pool.connection() as conn:
                conn.execute("SELECT pg_advisory_lock(%s)", (SETUP_LOCK_KEY,))
                try:
                    PostgresSaver(conn).setup()
                finally:
                    conn.execute("SELECT pg_advisory_unlock(%s)", (SETUP_LOCK_KEY,))
            _savers[key] = PostgresSaver(pool)
        return _savers[key]


def pending(run_id: int) -> bool:
    """A saved checkpoint with steps still to run."""
    from app.ai.graphs.insights.graph import durable_graph

    state = durable_graph().get_state({"configurable": {"thread_id": thread_id(run_id)}})
    return bool(state.values) and bool(state.next)


def forget(run_id: int) -> None:
    try:
        saver().delete_thread(thread_id(run_id))
    except Exception as e:  # noqa: BLE001  (cleanup never fails a run)
        log.warning("Could not delete checkpoints of run %s: %s", run_id, e)


def close_all() -> None:
    with _lock:
        for s in _savers.values():
            try:
                s.conn.close()
            except Exception:  # noqa: BLE001
                pass
        _savers.clear()
