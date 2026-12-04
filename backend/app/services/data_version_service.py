"""Monotonic data version used for staleness and live updates."""
from __future__ import annotations

from sqlalchemy.orm import Session

from app.core.clock import now_utc
from app.core.events import bus, shop_topic
from app.core.tenant import require_shop_id
from app.models import Setting


def _row(db: Session) -> Setting | None:
    return db.query(Setting).filter(Setting.key == "data_version").first()


def current(db: Session) -> int:
    row = _row(db)
    return int(row.value) if row else 0


def bump(db: Session, entity: str, action: str, entity_id: int | str | None = None) -> dict:
    """Increment inside the caller's transaction. Returns the event payload to publish after commit."""
    row = _row(db)
    if row is None:
        row = Setting(key="data_version", value=0)
        db.add(row)
    row.value = int(row.value or 0) + 1
    return {
        "shop_id": require_shop_id(),
        "data_version": row.value,
        "entity": entity,
        "action": action,
        "entity_id": entity_id,
        "at": now_utc().isoformat(),
    }


def notify(db: Session, entity: str, action: str, entity_id: int | str | None = None) -> dict:
    """Event payload for changes that don't affect stock/sales data (e.g. purchase plan edits)."""
    return {"shop_id": require_shop_id(), "data_version": current(db), "entity": entity, "action": action, "entity_id": entity_id,
            "at": now_utc().isoformat()}


def publish(event: dict | None) -> None:
    """Tell the shop's open browsers that data changed (after commit)."""
    if event:
        event = dict(event)
        bus.publish(shop_topic(event.pop("shop_id")), "data_changed", event)
