"""Accounts: self-serve sign-up with GSTIN, email verification, password reset and change, staff invites.

Email links carry a random token; only its SHA-256 hash is stored (app/models/auth_token.py). Links are single-use
and expire. Answers to "forgot password" and "resend email" never reveal whether an address has an account.

Lookups by link or email happen before the shop is known, so they run in a separate `system_session()`; every
change is then made in the shop's own scope.
"""
from __future__ import annotations

import re
import secrets
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core import email as mailer
from app.core import gstin as gst
from app.core.clock import now_utc
from app.core.config import get_settings
from app.core.database import system_session
from app.core.errors import AppError
from app.core.legal import LEGAL_VERSION
from app.core.security import hash_link_token, hash_password, new_link_token, verify_password
from app.core.tenant import current_shop_id, shop_scope
from app.models import AuthToken, Shop, User
from app.models.enums import Role, TokenPurpose
from app.services import audit_service
from app.services.shop_service import NewUser, ShopDetails, create_shop

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$")
PHONE_RE = re.compile(r"^[6-9][0-9]{9}$")            # Indian mobile number
PINCODE_RE = re.compile(r"^[1-9][0-9]{5}$")
COMMON_PASSWORDS = {"password", "password1", "12345678", "123456789", "1234567890", "qwerty123", "11111111",
                    "iloveyou", "admin123", "welcome1", "abcd1234", "password123", "kraftly1", "jewellers"}


# ---------------------------------------------------------------- checks
def normalize_email(value: str) -> str:
    return (value or "").strip().lower()


def _field_error(field: str, message: str, code: str = "VALIDATION_ERROR", status: int = 422) -> AppError:
    return AppError(code, message, status, {"fields": {field: message}})


def check_email(value: str, field: str = "email") -> str:
    e = normalize_email(value)
    if len(e) > 254 or not EMAIL_RE.match(e):
        raise _field_error(field, "Please enter a valid email address.")
    return e


def check_password(password: str, *avoid: str, field: str = "password") -> None:
    if len(password) < 8:
        raise _field_error(field, "Use at least 8 characters.")
    if len(password) > 128:
        raise _field_error(field, "Use at most 128 characters.")
    low = password.lower()
    if low in COMMON_PASSWORDS or low.isdigit() and len(set(low)) <= 2:
        raise _field_error(field, "This password is too easy to guess. Please choose another.")
    if any(a and low == a.lower() for a in avoid):
        raise _field_error(field, "Don't use your email or username as the password.")


def check_phone(value: str) -> str:
    digits = re.sub(r"\D", "", value or "")
    if digits.startswith("91") and len(digits) == 12:
        digits = digits[2:]
    if not PHONE_RE.match(digits):
        raise _field_error("phone", "Enter a 10-digit mobile number.")
    return digits


def check_gstin(value: str) -> str:
    g = gst.normalize(value)
    problem = gst.problem(g)
    if problem:
        raise _field_error("gstin", problem)
    return g


def _username_for(db: Session, email: str) -> str:
    base = re.sub(r"[^a-z0-9._-]", "", email.split("@")[0])[:30] or "user"
    with system_session() as s:
        taken = {u for (u,) in s.query(User.username).filter(User.username.like(f"{base}%")).all()}
    if base not in taken:
        return base
    while True:
        name = f"{base}{secrets.randbelow(9000) + 1000}"
        if name not in taken:
            return name


def _email_taken(email: str) -> bool:
    with system_session() as s:
        return s.query(User.id).filter(User.email == email).first() is not None


def _link(path: str, token: str) -> str:
    return f"{get_settings().APP_BASE_URL.rstrip('/')}/{path}?token={token}"


def _new_link(db: Session, purpose: TokenPurpose, email: str, *, user: User | None = None, hours: float = 0,
              role: Role | None = None, display_name: str | None = None, created_by: User | None = None) -> str:
    s = get_settings()
    ttl = timedelta(hours=hours) if hours else (
        timedelta(minutes=s.RESET_TOKEN_MINUTES) if purpose == TokenPurpose.RESET_PASSWORD
        else timedelta(hours=s.EMAIL_TOKEN_HOURS))
    token, digest = new_link_token()
    db.add(AuthToken(purpose=purpose, token_hash=digest, email=email, user_id=user.id if user else None, role=role,
                     display_name=display_name, created_by=created_by.id if created_by else None,
                     expires_at=now_utc() + ttl))
    return token


@dataclass
class LinkRef:
    id: int
    shop_id: int
    user_id: int | None
    email: str


def _find_link(token: str, purpose: TokenPurpose) -> LinkRef:
    """The link's row ids (looked up across shops), or a clear error."""
    with system_session() as s:
        row = s.query(AuthToken).filter(AuthToken.token_hash == hash_link_token(token or "")).first()
        ref = LinkRef(row.id, row.shop_id, row.user_id, row.email) if row else None
        state = None if not row else ("used" if row.used_at else "expired" if row.expires_at < now_utc()
                                      else "wrong" if row.purpose != purpose else "ok")
    if state in (None, "wrong"):
        raise AppError("LINK_INVALID", "This link is not valid. Please ask for a new one.", 400)
    if state == "used":
        raise AppError("LINK_USED", "This link was already used. Please ask for a new one if you still need it.",
                       400)
    if state == "expired":
        raise AppError("LINK_EXPIRED", "This link has expired. Please ask for a new one.", 400)
    return ref


def _user_by_email(email: str) -> tuple[int, int] | None:
    """(user id, shop id) of an active user of an active shop, looked up across shops."""
    with system_session() as s:
        row = (s.query(User.id, User.shop_id).join(Shop, Shop.id == User.shop_id)
               .filter(User.email == email, User.is_active.is_(True), Shop.is_active.is_(True)).first())
    return (row[0], row[1]) if row else None


# ---------------------------------------------------------------- sign-up
@dataclass
class Signup:
    shop_name: str
    owner_name: str
    email: str
    phone: str
    password: str
    gstin: str
    address: str
    city: str
    pincode: str
    state: str | None = None
    accept_terms: bool = False


def signup(db: Session, data: Signup) -> dict:
    if not get_settings().SIGNUP_ENABLED:
        raise AppError("SIGNUP_CLOSED", "New sign-ups are paused right now. Please try again later.", 403)
    if not data.accept_terms:
        raise _field_error("accept_terms", "Please agree to the Terms of Service and Privacy Policy to continue.")
    email = check_email(data.email)
    gstin = check_gstin(data.gstin)
    phone = check_phone(data.phone)
    check_password(data.password, email, email.split("@")[0])
    pincode = (data.pincode or "").strip()
    if not PINCODE_RE.match(pincode):
        raise _field_error("pincode", "Enter the 6-digit PIN code.")
    for field, value, limit in (("shop_name", data.shop_name, 120), ("owner_name", data.owner_name, 100),
                                ("address", data.address, 200), ("city", data.city, 80)):
        if not (value or "").strip():
            raise _field_error(field, "This is required.")
        if len(value.strip()) > limit:
            raise _field_error(field, f"Use at most {limit} characters.")
    with system_session() as s:
        gstin_taken = s.query(Shop.id).filter(Shop.gstin == gstin).first() is not None
    if gstin_taken:
        raise _field_error("gstin", "A shop with this GSTIN already has a Kraftly account. Sign in, or reset "
                               "the owner's password.", "GSTIN_TAKEN", 409)
    if _email_taken(email):
        raise _field_error("email", "This email already has a Kraftly account. Sign in or reset your password.",
                           "EMAIL_TAKEN", 409)
    details = ShopDetails(gstin=gstin, email=email, phone=phone, address=data.address.strip(),
                          city=data.city.strip().title(), state=gst.state_of(gstin) or (data.state or "").strip(),
                          pincode=pincode)
    owner = NewUser(_username_for(db, email), data.password, Role.OWNER, data.owner_name.strip(), email=email)
    try:
        shop = create_shop(db, data.shop_name, [owner], details, commit=False)
        with shop_scope(shop.id):
            user = db.query(User).filter(User.email == email).one()
            user.terms_version, user.terms_accepted_at = LEGAL_VERSION, now_utc()
            token = _new_link(db, TokenPurpose.VERIFY_EMAIL, email, user=user)
            audit_service.log(db, user, "SIGNUP", "shop", shop.id, after={"terms_version": LEGAL_VERSION})
            db.commit()
    except IntegrityError as e:            # someone signed up with the same GSTIN / email a moment ago
        db.rollback()
        raise AppError("ALREADY_REGISTERED", "This GSTIN or email was just registered. Please sign in.", 409) from e
    _send_verification(email, data.owner_name.strip(), shop.name, token)
    return {"email": email, "shop_id": shop.id}


def _send_verification(email: str, name: str, shop_name: str, token: str) -> None:
    hours = get_settings().EMAIL_TOKEN_HOURS
    text, page = mailer.render(
        "Confirm your email",
        [f"Namaste {name},", f"Welcome to Kraftly! Please confirm your email to open {shop_name}'s account."],
        ("Confirm email", _link("verify-email", token)),
        f"This link works for {hours} hours. If you didn't sign up for Kraftly, you can ignore this email.")
    mailer.send(email, "Confirm your email for Kraftly", text, page)


def verify_email(db: Session, token: str) -> User:
    ref = _find_link(token, TokenPurpose.VERIFY_EMAIL)
    with shop_scope(ref.shop_id):
        link = db.get(AuthToken, ref.id)
        user = db.get(User, ref.user_id) if ref.user_id else None
        if not user or user.email != link.email:
            raise AppError("LINK_INVALID", "This link is not valid. Please ask for a new one.", 400)
        now = now_utc()
        link.used_at = now
        user.email_verified_at = user.email_verified_at or now
        user.last_login_at = now
        audit_service.log(db, user, "VERIFY_EMAIL", "user", user.id)
        db.commit()
        return user


def resend_verification(db: Session, email: str) -> None:
    email = normalize_email(email)
    found = _user_by_email(email)
    if not found:
        return
    user_id, shop_id = found
    with shop_scope(shop_id):
        user = db.get(User, user_id)
        if user.email_verified_at:
            return
        token = _new_link(db, TokenPurpose.VERIFY_EMAIL, email, user=user)
        shop_name = db.get(Shop, shop_id).name
        db.commit()
    _send_verification(email, user.display_name, shop_name, token)


# ---------------------------------------------------------------- passwords
def forgot_password(db: Session, email: str) -> None:
    email = normalize_email(email)
    found = _user_by_email(email)
    if not found:
        return
    user_id, shop_id = found
    with shop_scope(shop_id):
        if db.get(Shop, shop_id).is_demo:
            return
        user = db.get(User, user_id)
        token = _new_link(db, TokenPurpose.RESET_PASSWORD, email, user=user)
        db.commit()
    minutes = get_settings().RESET_TOKEN_MINUTES
    text, page = mailer.render(
        "Reset your password",
        [f"Namaste {user.display_name},", "We got a request to reset your Kraftly password."],
        ("Choose a new password", _link("reset-password", token)),
        f"This link works for {minutes} minutes and only once. If you didn't ask for it, ignore this email: "
        "your password stays the same.")
    mailer.send(email, "Reset your Kraftly password", text, page)


def reset_password(db: Session, token: str, password: str) -> User:
    ref = _find_link(token, TokenPurpose.RESET_PASSWORD)
    with shop_scope(ref.shop_id):
        link = db.get(AuthToken, ref.id)
        user = db.get(User, ref.user_id) if ref.user_id else None
        if not user or not user.is_active:
            raise AppError("LINK_INVALID", "This link is not valid. Please ask for a new one.", 400)
        check_password(password, user.email or "", user.username)
        now = now_utc()
        user.password_hash = hash_password(password)
        user.token_version += 1                       # signs out every other session
        user.email_verified_at = user.email_verified_at or now   # they opened a link sent to this address
        link.used_at = now
        for other in db.query(AuthToken).filter(AuthToken.user_id == user.id, AuthToken.used_at.is_(None),
                                                AuthToken.purpose == TokenPurpose.RESET_PASSWORD).all():
            other.used_at = now
        audit_service.log(db, user, "RESET_PASSWORD", "user", user.id)
        db.commit()
        return user


def change_password(db: Session, user: User, current: str, new: str) -> User:
    if not verify_password(current, user.password_hash):
        raise _field_error("current_password", "Your current password is not correct.", "INVALID_CREDENTIALS", 400)
    check_password(new, user.email or "", user.username, field="new_password")
    user.password_hash = hash_password(new)
    user.token_version += 1
    audit_service.log(db, user, "CHANGE_PASSWORD", "user", user.id)
    db.commit()
    return user


# ---------------------------------------------------------------- team (staff invites)
def team(db: Session) -> dict:
    users = db.query(User).order_by(User.role.desc(), User.created_at).all()
    invites = (db.query(AuthToken).filter(AuthToken.purpose == TokenPurpose.INVITE, AuthToken.used_at.is_(None),
                                          AuthToken.expires_at > now_utc())
               .order_by(AuthToken.created_at.desc()).all())
    return {
        "members": [{"id": u.id, "display_name": u.display_name, "username": u.username, "email": u.email,
                     "role": u.role.value, "is_active": u.is_active, "last_login_at": u.last_login_at}
                    for u in users],
        "invites": [{"id": i.id, "email": i.email, "display_name": i.display_name, "role": i.role.value if i.role
                     else Role.ADMIN.value, "expires_at": i.expires_at, "created_at": i.created_at}
                    for i in invites],
    }


def invite(db: Session, owner: User, email: str, display_name: str) -> dict:
    email = check_email(email)
    name = (display_name or "").strip()
    if not name or len(name) > 100:
        raise _field_error("display_name", "Enter the person's name (up to 100 characters).")
    if _email_taken(email):
        raise _field_error("email", "This email already has a Kraftly account.", "EMAIL_TAKEN", 409)
    from app.services import subscription_service

    now = now_utc()
    for old in db.query(AuthToken).filter(AuthToken.purpose == TokenPurpose.INVITE, AuthToken.email == email,
                                          AuthToken.used_at.is_(None)).all():
        old.used_at = now                              # one live invite per address
    db.flush()
    subscription_service.check_staff_limit(db)
    token = _new_link(db, TokenPurpose.INVITE, email, role=Role.ADMIN, display_name=name, created_by=owner)
    shop_name = db.get(Shop, current_shop_id()).name
    audit_service.log(db, owner, "INVITE", "user", None, after={"email": email, "role": Role.ADMIN.value})
    db.commit()
    text, page = mailer.render(
        f"Join {shop_name} on Kraftly",
        [f"Namaste {name},", f"{owner.display_name} has invited you to help manage stock, bills and reports for "
         f"{shop_name} on Kraftly."],
        ("Accept invite", _link("invite", token)),
        f"This invite works for {get_settings().EMAIL_TOKEN_HOURS} hours.")
    mailer.send(email, f"{owner.display_name} invited you to {shop_name} on Kraftly", text, page)
    return {"ok": True}


def revoke_invite(db: Session, owner: User, invite_id: int) -> None:
    row = db.get(AuthToken, invite_id)
    if not row or row.purpose != TokenPurpose.INVITE or row.used_at:
        raise AppError("NOT_FOUND", "Invite not found.", 404)
    row.used_at = now_utc()
    audit_service.log(db, owner, "REVOKE_INVITE", "user", None, before={"email": row.email})
    db.commit()


def invite_info(db: Session, token: str) -> dict:
    ref = _find_link(token, TokenPurpose.INVITE)
    with shop_scope(ref.shop_id):
        link = db.get(AuthToken, ref.id)
        return {"shop_name": db.get(Shop, ref.shop_id).name, "email": link.email,
                "display_name": link.display_name or "", "role": (link.role or Role.ADMIN).value}


def accept_invite(db: Session, token: str, password: str, display_name: str | None) -> User:
    ref = _find_link(token, TokenPurpose.INVITE)
    email = ref.email
    check_password(password, email, email.split("@")[0])
    if _email_taken(email):
        raise _field_error("email", "This email already has a Kraftly account. Please sign in.", "EMAIL_TAKEN", 409)
    with shop_scope(ref.shop_id):
        link = db.get(AuthToken, ref.id)
        name = (display_name or link.display_name or "").strip()[:100] or email.split("@")[0]
        now = now_utc()
        user = User(username=_username_for(db, email), password_hash=hash_password(password),
                    role=link.role or Role.ADMIN, display_name=name, email=email, email_verified_at=now,
                    last_login_at=now)
        db.add(user)
        link.used_at = now
        try:
            db.flush()
            audit_service.log(db, user, "ACCEPT_INVITE", "user", user.id)
            db.commit()
        except IntegrityError as e:
            db.rollback()
            raise AppError("EMAIL_TAKEN", "This email already has a Kraftly account. Please sign in.", 409) from e
        return user


def set_member_active(db: Session, owner: User, user_id: int, active: bool) -> dict:
    member = db.get(User, user_id)
    if not member:
        raise AppError("NOT_FOUND", "Team member not found.", 404)
    if member.id == owner.id or member.role == Role.OWNER:
        raise AppError("FORBIDDEN", "Owners can't be switched off here.", 403)
    if member.is_active != active:
        if active:
            from app.services import subscription_service

            subscription_service.check_staff_limit(db)
        member.is_active = active
        if not active:
            member.token_version += 1                 # signs them out now
        audit_service.log(db, owner, "ACTIVATE" if active else "DEACTIVATE", "user", member.id)
        db.commit()
    return {"id": member.id, "is_active": member.is_active}


def count_staff(db: Session) -> int:
    return db.query(func.count(User.id)).filter(User.role == Role.ADMIN, User.is_active.is_(True)).scalar() or 0
