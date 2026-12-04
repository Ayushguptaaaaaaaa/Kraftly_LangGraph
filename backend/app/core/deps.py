from __future__ import annotations

from collections.abc import Callable

import jwt
from fastapi import Depends, Request
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.errors import AppError
from app.core.security import decode_access_token
from app.models import Shop, User
from app.models.enums import Role


def _token_from_request(request: Request) -> str | None:
    auth = request.headers.get("Authorization") or ""
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return None


def get_current_user(request: Request, db: Session = Depends(get_db)) -> User:
    token = _token_from_request(request)
    if not token:
        raise AppError("UNAUTHORIZED", "Please log in to continue.", 401)
    try:
        claims = decode_access_token(token)
    except jwt.ExpiredSignatureError as e:
        raise AppError("TOKEN_EXPIRED", "Your session has expired. Please log in again.", 401) from e
    except jwt.PyJWTError as e:
        raise AppError("UNAUTHORIZED", "Invalid session. Please log in again.", 401) from e
    if not isinstance(claims.get("shop"), int):      # a token from before shops existed, or a forged one
        raise AppError("UNAUTHORIZED", "Invalid session. Please log in again.", 401)
    user = db.get(User, int(claims.get("sub", 0)))   # filtered to the token's shop (TenantMiddleware)
    if not user or not user.is_active or user.shop_id != claims.get("shop"):
        raise AppError("UNAUTHORIZED", "Account not found or disabled.", 401)
    if claims.get("ver", 0) != user.token_version:   # password reset or sign-out everywhere since this login
        raise AppError("UNAUTHORIZED", "Your session has ended. Please log in again.", 401)
    shop = db.get(Shop, user.shop_id)
    if not shop or not shop.is_active:
        raise AppError("SHOP_DISABLED", "This shop's account is not active. Please contact support.", 403)
    request.state.shop = shop
    from app.services import subscription_service

    subscription_service.check_write_allowed(db, shop, request.method, request.url.path)
    return user


def require_roles(*roles: Role) -> Callable[..., User]:
    def _dep(user: User = Depends(get_current_user)) -> User:
        if user.role not in roles:
            raise AppError("FORBIDDEN", "Only the shop owner can do this.", 403)
        return user

    return _dep


def require_not_demo(request: Request, user: User = Depends(get_current_user)) -> User:
    """Account and destructive actions are switched off in the public demo shop."""
    if request.state.shop.is_demo:
        raise AppError("DEMO_SHOP", "This isn't available in the demo shop. Create your own free account to use it.",
                       403)
    return user


def require_platform_admin(user: User = Depends(get_current_user)) -> User:
    if not user.is_platform_admin:
        raise AppError("FORBIDDEN", "Only Kraftly platform admins can do this.", 403)
    return user


CurrentUser = Depends(get_current_user)
OwnerOnly = Depends(require_roles(Role.OWNER))
NotDemo = Depends(require_not_demo)
PlatformAdmin = Depends(require_platform_admin)
