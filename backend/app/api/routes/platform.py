"""Kraftly platform admin (all shops): /api/v1/platform/... Only for users with is_platform_admin."""
from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import get_db
from app.core.deps import PlatformAdmin
from app.core.errors import AppError
from app.models import User
from app.schemas.common import In
from app.services import demo_shop_service, platform_service

router = APIRouter(prefix="/platform", tags=["platform"])


class ShopPatch(In):
    is_active: bool


@router.get("/shops")
def shops(q: str | None = None, _: User = PlatformAdmin):
    return platform_service.shops(q)


@router.patch("/shops/{shop_id}")
def set_shop(shop_id: int, body: ShopPatch, db: Session = Depends(get_db), user: User = PlatformAdmin):
    return platform_service.set_shop_active(db, user, shop_id, body.is_active)


@router.post("/demo/reload", status_code=202)
def reload_demo(_: User = PlatformAdmin):
    if not get_settings().DEMO_SHOP_ENABLED:
        raise AppError("NOT_FOUND", "The demo shop is switched off (DEMO_SHOP_ENABLED).", 404)
    demo_shop_service.reload_in_background(force=True)
    return {"ok": True, "message": "The demo shop is being refilled with fresh demo data."}
