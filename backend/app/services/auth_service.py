from __future__ import annotations

from sqlalchemy.orm import Session

from app.core.clock import now_utc
from app.core.errors import AppError
from app.core.security import create_access_token, verify_password
from app.core.tenant import shop_scope, system_scope
from app.models import Shop, User
from app.models.enums import Role
from app.services import audit_service

ROLE_WORD = {Role.OWNER: "Owner", Role.ADMIN: "Admin"}


def authenticate(db: Session, username: str, password: str, role: Role) -> User:
    with system_scope():   # the shop is not known until we find the user
        user = db.query(User).filter(User.username == username.strip().lower()).first()
        shop = db.get(Shop, user.shop_id) if user else None
    if not user or not user.is_active or not verify_password(password, user.password_hash):
        raise AppError("INVALID_CREDENTIALS", "Incorrect username or password.", 401)
    if not shop or not shop.is_active:
        raise AppError("SHOP_DISABLED", "This shop's account is not active. Please contact support.", 403)
    if user.role != role:
        raise AppError(
            "ROLE_MISMATCH",
            f"This account is not an {ROLE_WORD[role]} account. Go back and choose the right login.",
            403,
            {"account_role": user.role.value},
        )
    with shop_scope(user.shop_id):
        user.last_login_at = now_utc()
        audit_service.log(db, user, "LOGIN", "user", user.id)
        db.commit()
    return user


def issue_token(user: User) -> dict:
    token, exp = create_access_token(user.id, user.role.value, user.shop_id)
    return {
        "access_token": token,
        "token_type": "bearer",
        "expires_at": exp.isoformat(),
        "user": user_out(user),
    }


def user_out(user: User) -> dict:
    return {"id": user.id, "username": user.username, "display_name": user.display_name, "role": user.role.value}
