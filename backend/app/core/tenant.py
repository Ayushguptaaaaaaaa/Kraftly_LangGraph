"""Multi-tenancy: every shop's data lives in the same tables, and every row carries its shop's id.

Two independent walls keep shops apart:

1. **Application (SQLAlchemy).** The current shop lives in a context variable, set once per request by
   `TenantMiddleware` from the signed login token. Every ORM SELECT / UPDATE / DELETE gets
   `WHERE shop_id = <current shop>` added automatically (`with_loader_criteria`), and every new row is stamped
   with the current shop at flush. With no shop in context, touching shop data raises `TenantError` (fail closed).
2. **Database (PostgreSQL row-level security).** At the start of each transaction the session sets
   `app.shop_id` (transaction-local); the policies on every shop table only show and accept that shop's rows.
   A query that slipped past the ORM filter, or raw SQL, still cannot see another shop.

Code that legitimately works across shops (startup clean-up, login lookup, the platform admin) runs inside
`system_scope()`. Background threads inherit the shop of the request that started them (`start_thread`), and
LangGraph / anyio worker threads copy the context on their own.
"""
from __future__ import annotations

import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar, copy_context
from typing import Any

from sqlalchemy import ForeignKey, event, inspect
from sqlalchemy.orm import Mapped, Session, declared_attr, mapped_column, with_loader_criteria

_shop: ContextVar[int | None] = ContextVar("shop_id", default=None)
_system: ContextVar[bool] = ContextVar("system_scope", default=False)


class TenantError(RuntimeError):
    """Shop data was touched without a shop in context, or a row was written to another shop."""


class TenantMixin:
    """Columns for a table that belongs to one shop."""

    @declared_attr
    def shop_id(cls) -> Mapped[int]:  # noqa: N805
        return mapped_column(ForeignKey("shops.id", ondelete="CASCADE"), index=True)


# ---------------------------------------------------------------- context
def current_shop_id() -> int | None:
    return _shop.get()


def in_system_scope() -> bool:
    return _system.get()


def require_shop_id() -> int:
    shop = _shop.get()
    if shop is None:
        raise TenantError("No shop in context")
    return shop


@contextmanager
def shop_scope(shop_id: int) -> Iterator[int]:
    """Run the block as `shop_id` (and not as the system)."""
    t1, t2 = _shop.set(int(shop_id)), _system.set(False)
    try:
        yield int(shop_id)
    finally:
        _system.reset(t2)
        _shop.reset(t1)


@contextmanager
def system_scope() -> Iterator[None]:
    """Run the block across all shops (no automatic filter, row-level security bypassed). Use sparingly."""
    t1, t2 = _shop.set(None), _system.set(True)
    try:
        yield
    finally:
        _system.reset(t2)
        _shop.reset(t1)


def start_thread(target: Callable[..., Any], *args: Any, name: str | None = None) -> threading.Thread:
    """threading.Thread that keeps the caller's shop (plain threads start with an empty context)."""
    ctx = copy_context()
    t = threading.Thread(target=ctx.run, args=(target, *args), daemon=True, name=name)
    t.start()
    return t


# ---------------------------------------------------------------- SQLAlchemy wiring
def _touches_shop_data(state) -> bool:
    return any(issubclass(m.class_, TenantMixin) for m in state.all_mappers)


def install(session_factory) -> None:
    """Attach the tenant filter, row stamping and the Postgres session variables to a sessionmaker."""

    @event.listens_for(session_factory, "do_orm_execute")
    def _filter(state) -> None:
        if _system.get() or state.is_column_load or state.is_relationship_load:
            return   # relationship / column loads inherit the criteria of the statement that loaded the parent
        if not (state.is_select or state.is_update or state.is_delete) or not _touches_shop_data(state):
            return
        shop = _shop.get()
        if shop is None:
            raise TenantError("Shop data queried without a shop in context")
        state.statement = state.statement.options(
            with_loader_criteria(TenantMixin, lambda cls: cls.shop_id == shop, include_aliases=True))

    @event.listens_for(session_factory, "before_flush")
    def _stamp(session: Session, _ctx, _instances) -> None:
        shop, system = _shop.get(), _system.get()
        for obj in session.new:
            if not isinstance(obj, TenantMixin):
                continue
            if obj.shop_id is None:
                if shop is None:
                    raise TenantError(f"New {type(obj).__name__} without a shop in context")
                obj.shop_id = shop
            elif not system and obj.shop_id != shop:
                raise TenantError(f"{type(obj).__name__} belongs to another shop")
        if not system:
            for obj in session.dirty:
                if isinstance(obj, TenantMixin) and inspect(obj).attrs.shop_id.history.has_changes():
                    raise TenantError("A row cannot move to another shop")

    @event.listens_for(session_factory, "after_begin")
    def _set_db_context(_session, _transaction, connection) -> None:
        # Transaction-local, so a pooled connection never carries a shop into the next transaction.
        connection.exec_driver_sql(
            "SELECT set_config('app.shop_id', %(shop)s, true), set_config('app.bypass_rls', %(bypass)s, true)",
            {"shop": str(_shop.get() or ""), "bypass": "on" if _system.get() else "off"},
        )


# ---------------------------------------------------------------- HTTP
class TenantMiddleware:
    """Pure ASGI middleware: reads the shop from the signed login token, for the whole request.

    Only a valid signature is checked here; `get_current_user` still loads the user and confirms the user
    belongs to that shop. Requests without a token (login, sign-up, health) have no shop.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        shop = _shop_from_headers(scope)
        if shop is None:
            return await self.app(scope, receive, send)
        with shop_scope(shop):
            await self.app(scope, receive, send)


def _shop_from_headers(scope) -> int | None:
    from app.core.security import decode_access_token

    auth = ""
    for k, v in scope.get("headers") or []:
        if k == b"authorization":
            auth = v.decode("latin-1")
            break
    if not auth.lower().startswith("bearer "):
        return None
    try:
        shop = decode_access_token(auth[7:].strip()).get("shop")
    except Exception:  # noqa: BLE001 - not a login token (e.g. the MCP API key): no shop
        return None
    return int(shop) if isinstance(shop, int | str) and str(shop).isdigit() else None
