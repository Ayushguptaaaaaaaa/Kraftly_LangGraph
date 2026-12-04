from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import AppError
from app.models import Setting, User

PUBLIC_KEYS = [
    "shop_name",
    "owner_name",
    "inflation_pct_global",
    "default_min_stock",
    "dead_stock_days",
    "reorder_cover_months",
    "quarter_system",
    "monthly_purchase_budget",
    "max_stock_multiple",
    "shop_address",
    "shop_phone",
    "shop_gstin",
    "gst_pct",
]


def defaults() -> dict[str, Any]:
    s = get_settings()
    return {
        "shop_name": s.SHOP_NAME,
        "owner_name": s.OWNER_NAME,
        "inflation_pct_global": float(s.DEFAULT_INFLATION_PCT),
        "default_min_stock": int(s.DEFAULT_MIN_STOCK),
        "dead_stock_days": int(s.DEAD_STOCK_DAYS),
        "reorder_cover_months": float(s.REORDER_COVER_MONTHS),
        "quarter_system": s.QUARTER_SYSTEM,
        "monthly_purchase_budget": 0.0,   # 0 = no limit
        "max_stock_multiple": 1.5,        # never restock above this × the most stock a design has held
        "shop_address": "",
        "shop_phone": "",
        "shop_gstin": "",
        "gst_pct": 3.0,                   # GST on jewellery in India (gold, silver and imitation) is 3%
        "data_version": 0,
        "bill_seq": 0,                    # last invoice number used (per shop)
        "milestones": {},
    }


def _row(db: Session, key: str) -> Setting | None:
    return db.query(Setting).filter(Setting.key == key).first()   # the current shop's row (tenant filter)


def seed(db: Session, overrides: dict[str, Any] | None = None, commit: bool = True) -> None:
    """Add any missing default settings for the current shop."""
    existing = {row.key for row in db.query(Setting.key).all()}
    for key, value in {**defaults(), **(overrides or {})}.items():
        if key not in existing:
            db.add(Setting(key=key, value=value))
    if commit:
        db.commit()


def get(db: Session, key: str) -> Any:
    row = _row(db, key)
    if row is None:
        return defaults().get(key)
    return row.value


def get_all(db: Session) -> dict[str, Any]:
    rows = {r.key: r.value for r in db.query(Setting).all()}
    out = defaults()
    out.update(rows)
    return {k: out[k] for k in PUBLIC_KEYS}


def set_value(db: Session, key: str, value: Any, user: User | None = None) -> None:
    row = _row(db, key)
    if row is None:
        row = Setting(key=key, value=value)
        db.add(row)
    else:
        row.value = value
    if user is not None:
        row.updated_by = user.id


PROFILE_KEYS = {"shop_name", "shop_gstin"}

_RULES = {
    "inflation_pct_global": (0, 50),
    "default_min_stock": (0, 1000),
    "dead_stock_days": (15, 730),
    "reorder_cover_months": (0.5, 6),
    "monthly_purchase_budget": (0, 1e12),
    "max_stock_multiple": (1, 5),
    "gst_pct": (0, 28),
}


def update(db: Session, user: User, patch: dict[str, Any]) -> dict[str, Any]:
    for key, value in patch.items():
        if value is None:
            continue
        if key not in PUBLIC_KEYS:
            raise AppError("UNKNOWN_SETTING", f"Unknown setting {key}", 422)
        if key in _RULES:
            lo, hi = _RULES[key]
            if not (lo <= float(value) <= hi):
                raise AppError("VALIDATION_ERROR", f"{key} must be between {lo} and {hi}", 422, {"fields": {key: f"Between {lo} and {hi}"}})
        if key == "quarter_system" and value not in ("FINANCIAL", "CALENDAR"):
            raise AppError("VALIDATION_ERROR", "quarter_system must be FINANCIAL or CALENDAR", 422)
        if key in ("shop_name", "owner_name"):
            value = str(value).strip()[:80] or defaults()[key]
        if key in ("shop_address", "shop_phone"):
            value = str(value).strip()[:200]
        if key == "shop_gstin":
            value = _sync_gstin(db, str(value))
        if key == "shop_name":
            _shop(db).name = value
        set_value(db, key, value, user)
    return patch


def _shop(db: Session):
    from app.core.tenant import require_shop_id
    from app.models import Shop

    return db.get(Shop, require_shop_id())


def _sync_gstin(db: Session, value: str) -> str:
    """The GSTIN on bills is the shop's registered GSTIN: check it and keep both in step (unique per shop)."""
    from sqlalchemy.exc import IntegrityError

    from app.services.account_service import check_gstin

    value = value.strip()
    shop = _shop(db)
    if not value:
        if shop.gstin:
            raise AppError("VALIDATION_ERROR", "The GSTIN can't be removed.", 422,
                           {"fields": {"shop_gstin": "The GSTIN can't be removed."}})
        return ""
    gstin = check_gstin(value)
    if gstin != shop.gstin:
        shop.gstin = gstin
        try:
            with db.begin_nested():
                db.flush()
        except IntegrityError as e:
            raise AppError("GSTIN_TAKEN", "Another Kraftly shop is registered with this GSTIN.", 409,
                           {"fields": {"shop_gstin": "Another Kraftly shop is registered with this GSTIN."}}) from e
    return gstin
