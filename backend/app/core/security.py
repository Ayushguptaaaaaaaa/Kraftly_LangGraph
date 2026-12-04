from __future__ import annotations

import hashlib
import secrets
from datetime import UTC, datetime, timedelta

import bcrypt
import jwt

from app.core.config import get_settings


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode("utf-8"), password_hash.encode("utf-8"))
    except ValueError:
        return False


def create_access_token(user_id: int, role: str, shop_id: int, version: int = 0) -> tuple[str, datetime]:
    """A login token. `ver` must match the user's token_version (bumped on password reset / deactivation)."""
    s = get_settings()
    now = datetime.now(UTC)
    exp = now + timedelta(minutes=s.ACCESS_TOKEN_EXPIRE_MINUTES)
    claims = {"sub": str(user_id), "role": role, "shop": shop_id, "ver": version, "iat": now, "exp": exp}
    return jwt.encode(claims, s.JWT_SECRET.get_secret_value(), algorithm=s.JWT_ALGORITHM), exp


def new_link_token() -> tuple[str, str]:
    """A random token for an email link, and the SHA-256 hash that is stored instead of it."""
    token = secrets.token_urlsafe(32)
    return token, hash_link_token(token)


def hash_link_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def decode_access_token(token: str) -> dict:
    s = get_settings()
    return jwt.decode(token, s.JWT_SECRET.get_secret_value(), algorithms=[s.JWT_ALGORITHM])
