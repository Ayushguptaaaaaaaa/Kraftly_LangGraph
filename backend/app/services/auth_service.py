from __future__ import annotations

from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.core.clock import now_utc
from app.core.database import system_session
from app.core.errors import AppError
from app.core.security import create_access_token, verify_password
from app.core.tenant import shop_scope
from app.models import Shop, User
from app.models.enums import Role
from app.services import audit_service

ROLE_WORD = {Role.OWNER: "Owner", Role.ADMIN: "Admin"}


def authenticate(db: Session, identifier: str, password: str, role: Role) -> User:
    """Sign in with an email address or a username. Errors never say which of the two was wrong."""
    ident = identifier.strip().lower()
    with system_session() as s:     # the shop is not known until we find the user
        user = s.query(User).filter(or_(User.username == ident, User.email == ident)).first()
        shop = s.get(Shop, user.shop_id) if user else None
        found = None if not user else (user.id, user.shop_id, user.is_active, user.password_hash, user.role,
                                       bool(user.email) and user.email_verified_at is None, user.email)
        shop_active = bool(shop and shop.is_active)
    if not found or not found[2] or not verify_password(password, found[3]):
        raise AppError("INVALID_CREDENTIALS", "Incorrect email/username or password.", 401)
    user_id, shop_id, _, _, user_role, unverified, email = found
    if not shop_active:
        raise AppError("SHOP_DISABLED", "This shop's account is not active. Please contact support.", 403)
    if unverified:
        raise AppError("EMAIL_NOT_VERIFIED", "Please confirm your email first: open the link we sent you.", 403,
                       {"email": email})
    if user_role != role:
        raise AppError(
            "ROLE_MISMATCH",
            f"This account is not an {ROLE_WORD[role]} account. Go back and choose the right login.",
            403,
            {"account_role": user_role.value},
        )
    with shop_scope(shop_id):
        user = db.get(User, user_id)
        user.last_login_at = now_utc()
        audit_service.log(db, user, "LOGIN", "user", user.id)
        db.commit()
        return user


def issue_token(db: Session, user: User, expires_at=None, **extra) -> dict:
    token, exp = create_access_token(user.id, user.role.value, user.shop_id, user.token_version, expires_at)
    return {
        **extra,
        "access_token": token,
        "token_type": "bearer",
        "expires_at": exp.isoformat(),
        "user": user_out(db, user),
    }


def user_out(db: Session, user: User) -> dict:
    with shop_scope(user.shop_id):
        shop = db.get(Shop, user.shop_id)
        return {
            "id": user.id, "username": user.username, "display_name": user.display_name, "role": user.role.value,
            "email": user.email, "is_platform_admin": user.is_platform_admin,
            "shop": {"id": shop.id, "name": shop.name, "is_demo": shop.is_demo, "gstin": shop.gstin},
        }
