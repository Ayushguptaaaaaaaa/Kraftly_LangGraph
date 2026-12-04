"""Accounts (M3): GSTIN sign-up, email verification, password reset and change, staff invites, rate limits,
the platform admin and the public demo shop. Emails go to the console backend's outbox."""
from __future__ import annotations

import re
import time
from datetime import timedelta

import pytest

from app.core import email as mailer
from app.core import gstin as gst
from tests.conftest import Api

PASSWORD = "Sona-Chandi-2026"


def make_gstin(n: int, state: str = "27") -> str:
    first14 = f"{state}ABCDE{n:04d}F1Z"
    return first14 + gst.check_char(first14)


def signup_body(n: int = 1, **over) -> dict:
    return {"shop_name": f"Lakshmi Jewellers {n}", "owner_name": "Ramesh Soni", "email": f"owner{n}@example.com",
            "phone": "98765 43210", "password": PASSWORD, "gstin": make_gstin(n), "address": "12 Johari Bazaar",
            "city": "jaipur", "pincode": "302003", "accept_terms": True, **over}


def last_link(path: str) -> str:
    mail = mailer.outbox[-1]
    m = re.search(rf"/{path}\?token=([A-Za-z0-9_-]+)", mail.text)
    assert m, mail.text
    return m.group(1)


def login(client, who: str, password: str = PASSWORD, role: str = "OWNER"):
    return client.post("/api/v1/auth/login", json={"username": who, "password": password, "role": role})


def bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture(autouse=True)
def _clear_outbox():
    mailer.outbox.clear()


@pytest.fixture()
def shop_owner(client):
    """A signed-up, verified shop owner: (api, login response)."""
    assert client.post("/api/v1/auth/signup", json=signup_body()).status_code == 201
    r = client.post("/api/v1/auth/verify-email", json={"token": last_link("verify-email")})
    assert r.status_code == 200, r.text
    return Api(client, bearer(r.json()["access_token"])), r.json()


# ---------------------------------------------------------------- GSTIN
def test_gstin_checks():
    assert gst.problem("27AAPFU0939F1ZV") is None and gst.state_of("27aapfu0939f1zv") == "Maharashtra"
    assert gst.pan_of("27AAPFU0939F1ZV") == "AAPFU0939F"
    assert "last character" in gst.problem("27AAPFU0939F1ZA")
    assert "state code" in gst.problem("00AAPFU0939F1Z" + gst.check_char("00AAPFU0939F1Z"))
    assert "15 characters" in gst.problem("27AAPFU0939")
    assert "look like" in gst.problem("27AAPFU0939F1XV")


def test_gstin_check_endpoint(client):
    ok = client.get("/api/v1/auth/gstin-check", params={"gstin": make_gstin(5, "08")}).json()
    assert ok["valid"] and ok["state"] == "Rajasthan"
    bad = client.get("/api/v1/auth/gstin-check", params={"gstin": "27AAPFU0939F1ZA"}).json()
    assert not bad["valid"] and bad["message"]


# ---------------------------------------------------------------- sign-up and verification
def test_signup_verify_then_sign_in_with_email(client):
    r = client.post("/api/v1/auth/signup", json=signup_body())
    assert r.status_code == 201, r.text
    assert len(mailer.outbox) == 1 and mailer.outbox[0].to == "owner1@example.com"

    blocked = login(client, "OWNER1@example.com")
    assert blocked.status_code == 403 and blocked.json()["error"]["code"] == "EMAIL_NOT_VERIFIED"

    token = last_link("verify-email")
    verified = client.post("/api/v1/auth/verify-email", json={"token": token})
    assert verified.status_code == 200
    user = verified.json()["user"]
    assert user["role"] == "OWNER" and user["shop"]["name"] == "Lakshmi Jewellers 1"
    assert user["shop"]["gstin"] == make_gstin(1) and user["shop"]["is_demo"] is False

    again = client.post("/api/v1/auth/verify-email", json={"token": token})
    assert again.status_code == 400 and again.json()["error"]["code"] == "LINK_USED"

    r = login(client, "owner1@example.com")
    assert r.status_code == 200
    api = Api(client, bearer(r.json()["access_token"]))
    s = api.get("/settings").json()
    assert s["shop_name"] == "Lakshmi Jewellers 1" and s["owner_name"] == "Ramesh Soni"
    assert s["shop_gstin"] == make_gstin(1) and s["shop_phone"] == "9876543210"
    assert s["shop_address"] == "12 Johari Bazaar, Jaipur, Maharashtra 302003"   # state comes from the GSTIN
    assert api.get("/designs").json()["total"] == 0                               # a fresh, empty shop


@pytest.mark.parametrize("override, field, code", [
    ({"gstin": "27AAPFU0939F1ZA"}, "gstin", "VALIDATION_ERROR"),
    ({"password": "12345678"}, "password", "VALIDATION_ERROR"),
    ({"password": "short"}, "password", "VALIDATION_ERROR"),
    ({"email": "not-an-email"}, "email", "VALIDATION_ERROR"),
    ({"phone": "12345"}, "phone", "VALIDATION_ERROR"),
    ({"pincode": "012345"}, "pincode", "VALIDATION_ERROR"),
    ({"accept_terms": False}, "accept_terms", "VALIDATION_ERROR"),
])
def test_signup_rejects_bad_details(client, override, field, code):
    r = client.post("/api/v1/auth/signup", json=signup_body(**override))
    assert r.status_code == 422, r.text
    assert r.json()["error"]["code"] == code and field in r.json()["error"]["details"]["fields"]
    assert not mailer.outbox


def test_one_account_per_gstin_and_per_email(client):
    assert client.post("/api/v1/auth/signup", json=signup_body(1)).status_code == 201
    same_gstin = client.post("/api/v1/auth/signup", json=signup_body(2, gstin=make_gstin(1)))
    assert same_gstin.status_code == 409 and same_gstin.json()["error"]["code"] == "GSTIN_TAKEN"
    same_email = client.post("/api/v1/auth/signup", json=signup_body(2, email="OWNER1@example.com"))
    assert same_email.status_code == 409 and same_email.json()["error"]["code"] == "EMAIL_TAKEN"


def test_expired_and_invalid_links(client):
    from app.core.database import system_session
    from app.models import AuthToken

    client.post("/api/v1/auth/signup", json=signup_body())
    token = last_link("verify-email")
    with system_session() as s:
        row = s.query(AuthToken).one()
        row.expires_at = row.expires_at - timedelta(days=30)
        s.commit()
    r = client.post("/api/v1/auth/verify-email", json={"token": token})
    assert r.status_code == 400 and r.json()["error"]["code"] == "LINK_EXPIRED"
    r = client.post("/api/v1/auth/verify-email", json={"token": "x" * 43})
    assert r.status_code == 400 and r.json()["error"]["code"] == "LINK_INVALID"
    # a fresh link can be requested; unknown addresses get the same answer and no email
    assert client.post("/api/v1/auth/resend-verification", json={"email": "owner1@example.com"}).status_code == 200
    assert len(mailer.outbox) == 2
    assert client.post("/api/v1/auth/verify-email", json={"token": last_link("verify-email")}).status_code == 200
    unknown = client.post("/api/v1/auth/resend-verification", json={"email": "nobody@example.com"})
    assert unknown.status_code == 200 and len(mailer.outbox) == 2


# ---------------------------------------------------------------- passwords
def test_forgot_and_reset_password_signs_out_old_sessions(client, shop_owner):
    api, first = shop_owner
    assert client.post("/api/v1/auth/forgot-password", json={"email": "nobody@example.com"}).status_code == 200
    assert len(mailer.outbox) == 1                                   # only the sign-up email so far
    assert client.post("/api/v1/auth/forgot-password", json={"email": "owner1@example.com"}).status_code == 200
    token = last_link("reset-password")

    weak = client.post("/api/v1/auth/reset-password", json={"token": token, "password": "owner1@example.com"})
    assert weak.status_code == 422
    r = client.post("/api/v1/auth/reset-password", json={"token": token, "password": "New-Password-99"})
    assert r.status_code == 200
    assert api.get("/designs").status_code == 401                    # the old session ended
    assert login(client, "owner1@example.com").status_code == 401
    assert login(client, "owner1@example.com", "New-Password-99").status_code == 200
    reuse = client.post("/api/v1/auth/reset-password", json={"token": token, "password": "Another-Pass-77"})
    assert reuse.json()["error"]["code"] == "LINK_USED"


def test_change_password(client, shop_owner):
    api, _ = shop_owner
    wrong = api.post("/auth/change-password", {"current_password": "nope", "new_password": "Brand-New-2026"})
    assert wrong.status_code == 400 and "current_password" in wrong.json()["error"]["details"]["fields"]
    r = api.post("/auth/change-password", {"current_password": PASSWORD, "new_password": "Brand-New-2026"})
    assert r.status_code == 200
    assert api.get("/designs").status_code == 401                    # old token
    assert client.get("/api/v1/designs", headers=bearer(r.json()["access_token"])).status_code == 200


def test_login_attempts_are_limited(client):
    codes = [login(client, "someone", "wrong").status_code for _ in range(11)]
    assert codes[:10] == [401] * 10 and codes[10] == 429


# ---------------------------------------------------------------- team
def test_owner_invites_staff_who_can_then_sign_in(client, shop_owner):
    api, _ = shop_owner
    r = api.post("/team/invites", {"email": "Staff@Example.com", "display_name": "Meena"})
    assert r.status_code == 201, r.text
    token = last_link("invite")
    assert client.get("/api/v1/auth/invite", params={"token": token}).json() == {
        "shop_name": "Lakshmi Jewellers 1", "email": "staff@example.com", "display_name": "Meena", "role": "ADMIN"}
    team = api.get("/team").json()
    assert len(team["members"]) == 1 and team["invites"][0]["email"] == "staff@example.com"

    joined = client.post("/api/v1/auth/accept-invite", json={"token": token, "password": "Meena-Staff-01"})
    assert joined.status_code == 200, joined.text
    staff = Api(client, bearer(joined.json()["access_token"]))
    assert joined.json()["user"]["role"] == "ADMIN" and joined.json()["user"]["shop"]["name"] == "Lakshmi Jewellers 1"
    assert staff.get("/designs").status_code == 200
    assert staff.get("/team").status_code == 403                     # only the owner manages the team
    assert staff.post("/team/invites", {"email": "x@example.com", "display_name": "X"}).status_code == 403
    assert login(client, "staff@example.com", "Meena-Staff-01", "ADMIN").status_code == 200

    # the same address can't be invited twice; the owner can switch staff off
    dup = api.post("/team/invites", {"email": "staff@example.com", "display_name": "Meena"})
    assert dup.status_code == 409
    staff_id = joined.json()["user"]["id"]
    assert api.patch(f"/team/members/{staff_id}", {"is_active": False}).json()["is_active"] is False
    assert staff.get("/designs").status_code == 401
    assert login(client, "staff@example.com", "Meena-Staff-01", "ADMIN").status_code == 401
    me = api.get("/auth/me").json()["id"]
    assert api.patch(f"/team/members/{me}", {"is_active": False}).status_code == 403


def test_revoked_invite_link_stops_working(client, shop_owner):
    api, _ = shop_owner
    api.post("/team/invites", {"email": "late@example.com", "display_name": "Late"})
    token = last_link("invite")
    invite_id = api.get("/team").json()["invites"][0]["id"]
    assert api.delete(f"/team/invites/{invite_id}").status_code == 204
    r = client.post("/api/v1/auth/accept-invite", json={"token": token, "password": "Some-Password-1"})
    assert r.status_code == 400 and r.json()["error"]["code"] == "LINK_USED"


# ---------------------------------------------------------------- settings and GSTIN
def test_settings_gstin_is_checked_and_kept_unique(client, shop_owner, api):
    owner_b, _ = shop_owner                     # `api` is the seeded first shop (no GSTIN yet)
    bad = api.patch("/settings", {"shop_gstin": "27AAPFU0939F1ZA"})
    assert bad.status_code == 422
    taken = api.patch("/settings", {"shop_gstin": make_gstin(1)})
    assert taken.status_code == 409 and taken.json()["error"]["code"] == "GSTIN_TAKEN"
    ok = api.patch("/settings", {"shop_gstin": make_gstin(9).lower(), "shop_name": "Renamed Jewellers"})
    assert ok.status_code == 200 and ok.json()["shop_gstin"] == make_gstin(9)
    me = api.get("/auth/me").json()["shop"]
    assert me["gstin"] == make_gstin(9) and me["name"] == "Renamed Jewellers"
    assert owner_b.patch("/settings", {"shop_gstin": ""}).status_code == 422   # a registered GSTIN stays


# ---------------------------------------------------------------- platform admin
def test_platform_admin_sees_all_shops_and_can_suspend_one(client, shop_owner, api):
    from app.core.database import system_session
    from app.models import User

    owner_b, signed = shop_owner
    assert api.get("/platform/shops").status_code == 403
    with system_session() as s:
        s.query(User).filter(User.username == "owner").one().is_platform_admin = True
        s.commit()
    admin = Api(client, bearer(login(client, "owner", "owner").json()["access_token"]))
    listing = admin.get("/platform/shops").json()
    names = {i["name"]: i for i in listing["items"]}
    assert set(names) == {"Demo Jewellers", "Lakshmi Jewellers 1"}
    b = names["Lakshmi Jewellers 1"]
    assert b["gstin"] == make_gstin(1) and b["owner"]["email"] == "owner1@example.com" and b["owner"]["verified"]
    assert listing["stats"]["shops"] == 2
    assert admin.get("/platform/shops", params={"q": "lakshmi"}).json()["items"][0]["id"] == b["id"]

    assert admin.patch(f"/platform/shops/{b['id']}", {"is_active": False}).json()["is_active"] is False
    r = owner_b.get("/designs")
    assert r.status_code == 403 and r.json()["error"]["code"] == "SHOP_DISABLED"
    assert login(client, "owner1@example.com").json()["error"]["code"] == "SHOP_DISABLED"
    assert admin.patch(f"/platform/shops/{signed['user']['shop']['id']}", {"is_active": True}).status_code == 200
    assert owner_b.get("/designs").status_code == 200
    own = admin.patch(f"/platform/shops/{admin.get('/auth/me').json()['shop']['id']}", {"is_active": False})
    assert own.status_code == 403


def test_mcp_refuses_a_login_that_was_signed_out(client, shop_owner):
    api, _ = shop_owner
    hdr = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
    assert client.post("/mcp", json=body, headers={**hdr, **api.h}).status_code == 200
    assert api.post("/auth/logout-everywhere").status_code == 204
    assert client.post("/mcp", json=body, headers={**hdr, **api.h}).status_code == 401


# ---------------------------------------------------------------- demo shop
@pytest.fixture()
def demo_on(monkeypatch):
    monkeypatch.setenv("DEMO_SHOP_ENABLED", "true")


def _wait_for_demo_data(api, seconds: float = 90) -> None:
    from app.services import demo_shop_service

    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if api.get("/designs").json()["total"] > 0 and not demo_shop_service._reload_lock.locked():
            return
        time.sleep(0.5)
    raise AssertionError("demo data did not load")


def test_public_demo_shop(demo_on, client):
    assert client.get("/api/v1/auth/options").json() == {"signup_enabled": True, "demo_enabled": True}
    r = client.post("/api/v1/auth/demo")
    assert r.status_code == 200, r.text
    user = r.json()["user"]
    assert user["shop"]["is_demo"] is True and user["role"] == "OWNER"
    demo = Api(client, bearer(r.json()["access_token"]))
    _wait_for_demo_data(demo)

    for call in (lambda: demo.post("/admin/reset", {"confirm": "RESET"}),
                 lambda: demo.post("/auth/change-password", {"current_password": "x", "new_password": "Y-123456789"}),
                 lambda: demo.post("/team/invites", {"email": "a@example.com", "display_name": "A"}),
                 lambda: demo.patch("/settings", {"shop_name": "Mine now"})):
        res = call()
        assert res.status_code == 403 and res.json()["error"]["code"] == "DEMO_SHOP", res.text
    assert demo.patch("/settings", {"dead_stock_days": 120}).status_code == 200   # business rules can be tried
    # the demo owner has no usable password and no reset link
    assert client.post("/api/v1/auth/forgot-password", json={"email": "demo-owner"}).status_code == 200
    assert not mailer.outbox


def test_demo_is_off_by_default(client):
    assert client.get("/api/v1/auth/options").json()["demo_enabled"] is False
    assert client.post("/api/v1/auth/demo").status_code == 404


def test_without_seeding_seed_passwords_are_not_checked():
    from pydantic import SecretStr

    from app.core.config import Settings
    from tests.test_platform import SAFE

    s = Settings(**{**SAFE, "SEED_DEFAULT_SHOP": False, "SEED_OWNER_PASSWORD": "owner", "JWT_SECRET": SecretStr("y" * 40)})
    assert s.production_problems() == []
