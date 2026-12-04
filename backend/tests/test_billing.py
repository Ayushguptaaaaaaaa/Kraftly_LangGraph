"""Subscriptions (M4): free trial, plans and limits, UPI payment with UTR, platform approval, receipts,
grace period and read-only mode once a plan ends."""
from __future__ import annotations

import re
import time
from datetime import date, timedelta

import pytest

from app.core import email as mailer
from app.core.clock import now_utc
from tests.conftest import Api, _login
from tests.test_accounts import PASSWORD, bearer, last_link, login, signup_body

UPI = "kraftly-test@okbank"


@pytest.fixture(autouse=True)
def _billing_env(monkeypatch):
    monkeypatch.setenv("UPI_ID", UPI)
    monkeypatch.setenv("BANK_ACCOUNT_NUMBER", "000111222333")
    monkeypatch.setenv("BANK_IFSC", "TEST0000001")
    mailer.outbox.clear()


def new_shop(client, n: int = 1) -> Api:
    assert client.post("/api/v1/auth/signup", json=signup_body(n)).status_code == 201
    r = client.post("/api/v1/auth/verify-email", json={"token": last_link("verify-email")})
    return Api(client, bearer(r.json()["access_token"]))


@pytest.fixture()
def platform(client):
    """The seeded first shop's owner, made a platform admin."""
    from app.core.database import system_session
    from app.models import User

    _login(client, "owner", "OWNER")              # first start has created the shop
    with system_session() as s:
        s.query(User).filter(User.username == "owner").one().is_platform_admin = True
        s.commit()
    return Api(client, _login(client, "owner", "OWNER"))


def plan_id(api, code: str) -> int:
    return next(p["id"] for p in api.get("/billing").json()["plans"] if p["name"].lower() == code)


def set_shop(shop_id: int, **values) -> None:
    from app.core.database import system_session
    from app.models import Shop

    with system_session() as s:
        shop = s.get(Shop, shop_id)
        for k, v in values.items():
            setattr(shop, k, v)
        s.commit()


def shop_id_of(api) -> int:
    return api.get("/auth/me").json()["shop"]["id"]


def pay(api, plan: str = "pro", period: str = "MONTHLY", reference: str = "412345678901", method: str = "UPI"):
    return api.post("/billing/payments", {"plan_id": plan_id(api, plan), "period": period, "method": method,
                                          "reference": reference, "paid_on": str(date.today())})


# ---------------------------------------------------------------- trial and plans
def test_new_shop_starts_a_free_trial_with_pro_limits(client):
    api = new_shop(client)
    b = api.get("/billing").json()
    assert b["status"] == "TRIAL" and b["days_left"] == 14 and not b["read_only"]
    assert b["limits_plan"]["name"] == "Pro" and b["plan"] is None
    assert [p["name"] for p in b["plans"]] == ["Basic", "Pro"]
    assert b["usage"] == {"staff": 0, "pending_invites": 0, "ai_reports_this_month": 0, "ai_chats_today": 0}
    assert b["can_pay"] is True


def test_pay_info_builds_the_upi_link_from_the_plan_price(client):
    api = new_shop(client)
    info = api.get("/billing/pay-info", params={"plan_id": plan_id(api, "basic"), "period": "YEARLY"}).json()
    assert float(info["amount"]) == 2990 and info["upi_id"] == UPI
    assert info["upi_uri"].startswith("upi://pay?pa=kraftly-test%40okbank") and "am=2990.00" in info["upi_uri"]
    assert "cu=INR" in info["upi_uri"] and info["qr_svg"].startswith("data:image/svg+xml")
    assert info["bank"]["account_number"] == "000111222333"


# ---------------------------------------------------------------- payments
def test_payment_details_are_checked(client):
    api = new_shop(client)
    assert pay(api, reference="12345").status_code == 422                       # UTR has 12 digits
    assert pay(api, reference="ABC123DEF456").status_code == 422                # UPI: digits only
    assert pay(api, method="NETBANKING", reference="N123456789").status_code == 201   # bank reference
    assert pay(api, reference="412345678901").json()["error"]["code"] == "PAYMENT_PENDING"
    future = api.post("/billing/payments", {"plan_id": plan_id(api, "pro"), "period": "MONTHLY", "method": "UPI",
                                            "reference": "512345678901", "paid_on": str(date.today() + timedelta(1))})
    assert future.status_code == 422


def test_approved_payment_starts_after_the_trial_and_gives_a_receipt(client, platform):
    api = new_shop(client)
    r = pay(api, reference="4123 4567 8901")
    assert r.status_code == 201 and r.json()["status"] == "PENDING" and r.json()["reference"] == "412345678901"
    assert api.get("/billing").json()["pending_payment"]["id"] == r.json()["id"]

    queue = platform.get("/platform/payments").json()
    assert queue[0]["status"] == "PENDING" and queue[0]["shop"]["name"] == "Lakshmi Jewellers 1"
    assert platform.get("/platform/shops").json()["stats"]["payments_to_check"] == 1
    done = platform.post(f"/platform/payments/{r.json()['id']}/review", {"approve": True})
    assert done.status_code == 200, done.text
    out = done.json()
    trial_end = date.today() + timedelta(days=14)
    assert out["status"] == "APPROVED" and re.fullmatch(r"KRF-\d{4}-\d{5}", out["receipt_number"])
    assert out["period_start"] == str(trial_end + timedelta(days=1))            # trial days are not lost
    assert mailer.outbox[-1].to == "owner1@example.com" and "Payment received" in mailer.outbox[-1].subject

    b = api.get("/billing").json()
    assert b["status"] == "ACTIVE" and b["plan"]["name"] == "Pro" and b["ends_on"] == out["period_end"]
    pdf = api.get(f"/billing/payments/{out['id']}/receipt")
    assert pdf.status_code == 200 and pdf.content[:4] == b"%PDF"
    again = platform.post(f"/platform/payments/{out['id']}/review", {"approve": False, "note": "x"})
    assert again.status_code == 409


def test_rejected_payment_can_be_sent_again(client, platform):
    api = new_shop(client)
    pid = pay(api).json()["id"]
    assert platform.post(f"/platform/payments/{pid}/review", {"approve": False}).status_code == 422   # reason needed
    r = platform.post(f"/platform/payments/{pid}/review", {"approve": False, "note": "No payment with this UTR"})
    assert r.json()["status"] == "REJECTED" and "couldn't confirm" in mailer.outbox[-1].subject
    assert api.get("/billing").json()["status"] == "TRIAL"
    assert pay(api).status_code == 201                                           # same reference, after a rejection


def test_a_reference_pays_only_once_across_shops(client):
    a, b = new_shop(client, 1), new_shop(client, 2)
    assert pay(a).status_code == 201
    used = pay(b)
    assert used.status_code == 409 and used.json()["error"]["code"] == "REFERENCE_USED"


def test_only_the_owner_pays_and_downloads_receipts(client):
    api = new_shop(client)
    api.post("/team/invites", {"email": "staff@example.com", "display_name": "Meena"})
    staff = client.post("/api/v1/auth/accept-invite", json={"token": last_link("invite"), "password": "Meena-Staff-01"})
    s = Api(client, bearer(staff.json()["access_token"]))
    assert s.get("/billing").json()["status"] == "TRIAL"                          # everyone sees the status
    assert pay(s).status_code == 403
    assert s.get("/billing/pay-info", params={"plan_id": 1, "period": "MONTHLY"}).status_code == 403


# ---------------------------------------------------------------- grace and read-only
def test_after_the_trial_a_grace_period_then_read_only(client, api):
    sid = shop_id_of(api)
    cat = api.category("Rings", label_prefix="RG", icon="ring")
    set_shop(sid, trial_ends_at=now_utc() - timedelta(days=2))
    b = api.get("/billing").json()
    assert b["status"] == "GRACE" and b["days_left"] == -2
    assert api.category("Chains", label_prefix="CH", icon="chain")["name"] == "Chains"   # still works

    set_shop(sid, trial_ends_at=now_utc() - timedelta(days=5))
    b = api.get("/billing").json()
    assert b["status"] == "EXPIRED" and b["read_only"]
    blocked = api.post("/categories", {"name": "Bangles", "icon": "bangle"})
    assert blocked.status_code == 402 and blocked.json()["error"]["code"] == "SUBSCRIPTION_EXPIRED"
    assert api.get(f"/categories/{cat['id']}").status_code == 200               # reading still works
    assert api.get("/explore/sales/export").status_code == 200                   # and exporting
    assert pay(api).status_code == 201                                           # and paying


def test_platform_admin_can_extend_a_shop(client, platform):
    api = new_shop(client)
    sid = shop_id_of(api)
    set_shop(sid, trial_ends_at=now_utc() - timedelta(days=30))
    assert api.get("/billing").json()["status"] == "EXPIRED"
    until = date.today() + timedelta(days=60)
    r = platform.put(f"/platform/shops/{sid}/subscription", {"plan_id": plan_id(api, "basic"), "paid_until": str(until)})
    assert r.status_code == 200 and r.json()["status"] == "ACTIVE"
    b = api.get("/billing").json()
    assert b["plan"]["name"] == "Basic" and b["ends_on"] == str(until)
    listed = {s["id"]: s for s in platform.get("/platform/shops").json()["items"]}
    assert listed[sid]["subscription"] == {"status": "ACTIVE", "ends_on": str(until), "plan": "Basic"}


# ---------------------------------------------------------------- limits
def test_plan_limits_staff_reports_and_ai_chat(client, platform, api):
    pro = plan_id(api, "pro")
    for field in ("max_staff", "ai_reports_per_month", "ai_chats_per_day"):
        assert platform.patch(f"/platform/plans/{pro}", {field: 0 if field != "max_staff" else 1}).status_code == 200

    owner = new_shop(client)                       # trial = Pro limits (now 1 staff, no AI)
    assert owner.post("/team/invites", {"email": "a@example.com", "display_name": "A"}).status_code == 201
    over = owner.post("/team/invites", {"email": "b@example.com", "display_name": "B"})
    assert over.status_code == 402 and over.json()["error"]["code"] == "PLAN_LIMIT" and "1 staff" in over.json()["error"]["message"]

    cat = owner.category("Necklaces", label_prefix="NL", icon="necklace")
    owner.designs(cat["id"], [{"label": "NL-1", "cost_price": 1000, "selling_price": 1500, "opening_stock": 3}])
    report = owner.post("/insights/runs", {"period_type": "month"})
    assert report.status_code == 402 and report.json()["error"]["code"] == "PLAN_LIMIT"

    sid = owner.post("/chat/sessions", {}).json()["id"]
    owner.post(f"/chat/sessions/{sid}/messages", {"text": "Why are my necklace sales slow and what should I change?"})
    for _ in range(200):
        last = owner.get(f"/chat/sessions/{sid}").json()["messages"][-1]
        if last["status"] != "PENDING":
            break
        time.sleep(0.1)
    assert last["status"] == "COMPLETE" and "daily AI answers used up" in last["payload"]["model_used"]


def test_billing_off_means_free_and_unlimited(monkeypatch, client):
    monkeypatch.setenv("BILLING_ENABLED", "false")
    from app.core.config import get_settings

    get_settings.cache_clear()
    api = new_shop(client)
    b = api.get("/billing").json()
    assert b["status"] == "FREE" and b["limits_plan"] is None and not b["read_only"]


def test_login_still_works_when_expired(client):
    api = new_shop(client)
    set_shop(shop_id_of(api), trial_ends_at=now_utc() - timedelta(days=30))
    assert login(client, "owner1@example.com", PASSWORD).status_code == 200
