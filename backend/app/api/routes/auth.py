"""Sign-in, self-serve sign-up, email links, passwords, the demo shop, and the shop's team (staff invites)."""
from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core import gstin as gst
from app.core.config import get_settings
from app.core.database import get_db
from app.core.deps import CurrentUser, NotDemo, OwnerOnly
from app.core.ratelimit import limit
from app.models import User
from app.models.enums import Role
from app.schemas.common import In
from app.services import account_service, auth_service, demo_shop_service

router = APIRouter(prefix="/auth", tags=["auth"])
team_router = APIRouter(prefix="/team", tags=["team"])


# ---------------------------------------------------------------- schemas
class LoginIn(In):
    username: str = Field(min_length=1, max_length=254, description="Email address or username")
    password: str = Field(min_length=1, max_length=200)
    role: Role


class ShopRef(BaseModel):
    id: int
    name: str
    is_demo: bool
    gstin: str | None


class UserOut(BaseModel):
    id: int
    username: str
    display_name: str
    role: Role
    email: str | None
    is_platform_admin: bool
    shop: ShopRef


class LoginOut(BaseModel):
    access_token: str
    token_type: str
    expires_at: str
    user: UserOut
    demo_resume: str | None = None   # demo only: kept by the device so it comes back to the same demo shop


class DemoIn(In):
    resume: str | None = Field(default=None, max_length=2000)


class SignupIn(In):
    shop_name: str = Field(min_length=1, max_length=120)
    owner_name: str = Field(min_length=1, max_length=100)
    email: str = Field(min_length=3, max_length=254)
    phone: str = Field(min_length=10, max_length=20)
    password: str = Field(min_length=1, max_length=128)
    gstin: str = Field(min_length=15, max_length=20)
    address: str = Field(min_length=1, max_length=200)
    city: str = Field(min_length=1, max_length=80)
    pincode: str = Field(min_length=6, max_length=6)
    state: str | None = Field(default=None, max_length=60)
    accept_terms: bool = False          # the Terms of Service and Privacy Policy (required)


class TokenIn(In):
    token: str = Field(min_length=10, max_length=200)


class EmailIn(In):
    email: str = Field(min_length=3, max_length=254)


class ResetIn(In):
    token: str = Field(min_length=10, max_length=200)
    password: str = Field(min_length=1, max_length=128)


class AcceptInviteIn(ResetIn):
    display_name: str | None = Field(default=None, max_length=100)


class ChangePasswordIn(In):
    current_password: str = Field(min_length=1, max_length=200)
    new_password: str = Field(min_length=1, max_length=128)


class InviteIn(In):
    email: str = Field(min_length=3, max_length=254)
    display_name: str = Field(min_length=1, max_length=100)


class MemberPatch(In):
    is_active: bool


class Ok(BaseModel):
    ok: bool = True
    message: str = ""


# ---------------------------------------------------------------- public
@router.get("/options")
def options():
    """What the landing page may offer."""
    s = get_settings()
    return {"signup_enabled": s.SIGNUP_ENABLED, "demo_enabled": s.DEMO_SHOP_ENABLED}


@router.get("/legal")
def legal():
    """Who runs Kraftly, for the Terms, Privacy and Refund pages (public)."""
    from app.core.legal import details

    return details()


@router.get("/gstin-check")
def gstin_check(gstin: str, _: None = Depends(limit("gstin"))):
    """Live check while typing a GSTIN on the sign-up form: format, check digit and the state it belongs to."""
    problem = gst.problem(gstin)
    return {"valid": problem is None, "message": problem, "state": None if problem else gst.state_of(gstin),
            "pan": None if problem else gst.pan_of(gstin)}


@router.post("/login", response_model=LoginOut)
def login(body: LoginIn, db: Session = Depends(get_db), _: None = Depends(limit("login"))):
    user = auth_service.authenticate(db, body.username, body.password, body.role)
    return auth_service.issue_token(db, user)


@router.post("/signup", status_code=201, response_model=Ok)
def signup(body: SignupIn, db: Session = Depends(get_db), _: None = Depends(limit("signup"))):
    out = account_service.signup(db, account_service.Signup(**body.model_dump()))
    return Ok(message=f"We sent a confirmation link to {out['email']}. Open it to start using Kraftly.")


@router.post("/verify-email", response_model=LoginOut)
def verify_email(body: TokenIn, db: Session = Depends(get_db), _: None = Depends(limit("link"))):
    return auth_service.issue_token(db, account_service.verify_email(db, body.token))


@router.post("/resend-verification", response_model=Ok)
def resend_verification(body: EmailIn, db: Session = Depends(get_db), _: None = Depends(limit("email"))):
    account_service.resend_verification(db, body.email)
    return Ok(message="If this email has an account waiting for confirmation, we sent a new link.")


@router.post("/forgot-password", response_model=Ok)
def forgot_password(body: EmailIn, db: Session = Depends(get_db), _: None = Depends(limit("email"))):
    account_service.forgot_password(db, body.email)
    return Ok(message="If this email has a Kraftly account, we sent a link to reset the password.")


@router.post("/reset-password", response_model=LoginOut)
def reset_password(body: ResetIn, db: Session = Depends(get_db), _: None = Depends(limit("link"))):
    return auth_service.issue_token(db, account_service.reset_password(db, body.token, body.password))


@router.get("/invite")
def invite_info(token: str, db: Session = Depends(get_db), _: None = Depends(limit("link"))):
    return account_service.invite_info(db, token)


@router.post("/accept-invite", response_model=LoginOut)
def accept_invite(body: AcceptInviteIn, db: Session = Depends(get_db), _: None = Depends(limit("link"))):
    return auth_service.issue_token(db, account_service.accept_invite(db, body.token, body.password,
                                                                      body.display_name))


@router.post("/demo", response_model=LoginOut)
def open_demo(body: DemoIn | None = None, db: Session = Depends(get_db), _: None = Depends(limit("demo"))):
    """Opens a private demo shop. A device that sends back its `demo_resume` key returns to the shop it already
    has (new tab, closed browser, signed out), instead of taking another one."""
    visit = demo_shop_service.open_demo(db, body.resume if body else None)
    return auth_service.issue_token(db, visit.owner, visit.ends_at, demo_resume=visit.resume_key)


# ---------------------------------------------------------------- signed in
@router.get("/me", response_model=UserOut)
def me(db: Session = Depends(get_db), user: User = CurrentUser):
    return auth_service.user_out(db, user)


@router.post("/change-password", response_model=LoginOut)
def change_password(body: ChangePasswordIn, db: Session = Depends(get_db), user: User = NotDemo):
    """Signs out every other session; this one gets a new token."""
    user = account_service.change_password(db, user, body.current_password, body.new_password)
    return auth_service.issue_token(db, user)


@router.post("/logout", status_code=204)
def logout(_: User = CurrentUser):
    return Response(status_code=204)


@router.post("/logout-everywhere", status_code=204)
def logout_everywhere(db: Session = Depends(get_db), user: User = NotDemo):
    user.token_version += 1
    db.commit()
    return Response(status_code=204)


# ---------------------------------------------------------------- team (owner)
class MemberOut(BaseModel):
    id: int
    display_name: str
    username: str
    email: str | None
    role: Role
    is_active: bool
    last_login_at: datetime | None


class InviteOut(BaseModel):
    id: int
    email: str
    display_name: str | None
    role: Role
    expires_at: datetime
    created_at: datetime


class TeamOut(BaseModel):
    members: list[MemberOut]
    invites: list[InviteOut]


@team_router.get("", response_model=TeamOut)
def team(db: Session = Depends(get_db), _: User = OwnerOnly):
    return account_service.team(db)


@team_router.post("/invites", status_code=201, response_model=Ok)
def invite(body: InviteIn, db: Session = Depends(get_db), user: User = OwnerOnly, _: User = NotDemo,
           __: None = Depends(limit("invite"))):
    account_service.invite(db, user, body.email, body.display_name)
    return Ok(message=f"Invite sent to {body.email.strip().lower()}.")


@team_router.delete("/invites/{invite_id}", status_code=204)
def revoke_invite(invite_id: int, db: Session = Depends(get_db), user: User = OwnerOnly, _: User = NotDemo):
    account_service.revoke_invite(db, user, invite_id)
    return Response(status_code=204)


@team_router.patch("/members/{user_id}")
def set_member(user_id: int, body: MemberPatch, db: Session = Depends(get_db), user: User = OwnerOnly,
               _: User = NotDemo):
    return account_service.set_member_active(db, user, user_id, body.is_active)
