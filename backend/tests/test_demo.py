"""The live demo: a private, ready-filled demo shop per visitor, cleaned up later, and the demo checkout."""
from __future__ import annotations

import time
from datetime import timedelta

import pytest
from openpyxl import Workbook

from app.core import email as mailer
from tests.conftest import Api
from tests.test_accounts import bearer

CATALOGUE = [
    ("category", "subcategory", "label", "name", "metal", "purity", "weight_g", "cost_price", "selling_price",
     "min_stock", "opening_stock", "dealer", "dealer_city", "dealer_state"),
    ("Earrings", "Hoops", "PER-101", "Gold Hoop Earrings", "GOLD", "9K", None, 2400, 4200, 3, 12,
     "Surat Lab Diamonds", "Surat", "Gujarat"),
    ("Earrings", "Studs", "PER-102", "Pearl Studs", "SILVER", "925", None, 700, 1500, 3, 15,
     "Hyderabad Pearl House", "Hyderabad", "Telangana"),
    ("Men's jewellery", "Chains", "PMJ-201", "Cuban Chain", "IMITATION", None, None, 600, 1300, 4, 20,
     "Mumbai Demifine Co.", "Mumbai", "Maharashtra"),
]


@pytest.fixture()
def demo_on(monkeypatch, tmp_path):
    wb = Workbook()
    ws = wb.active
    ws.title = "Designs"
    for row in CATALOGUE:
        ws.append(row)
    path = tmp_path / "catalogue.xlsx"
    wb.save(path)
    monkeypatch.setenv("DEMO_SHOP_ENABLED", "true")
    monkeypatch.setenv("DEMO_CATALOGUE", str(path))
    yield
    # no demo shop may still be filling when the next test starts (it would become that test's "other shop")
    from app.core import config as config_module

    monkeypatch.setenv("DEMO_SHOP_ENABLED", "false")
    config_module.get_settings.cache_clear()
    for _ in range(2):
        time.sleep(0.5)
        _idle()


def _open_demo(client, seconds: float = 120, resume: str | None = None, full: bool = False):
    """Open the demo the way the landing page does: retry while the shop is being prepared.
    Returns (api, user), or with full=True the whole sign-in response as well."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        r = client.post("/api/v1/auth/demo", json={"resume": resume} if resume else None)
        if r.status_code == 200:
            signed_in = Api(client, bearer(r.json()["access_token"]))
            return (signed_in, r.json()["user"], r.json()) if full else (signed_in, r.json()["user"])
        assert r.status_code == 503 and r.json()["error"]["code"] == "DEMO_NOT_READY", r.text
        time.sleep(0.5)
    raise AssertionError("the demo shop was not ready in time")


def _idle(seconds: float = 120) -> None:
    from app.services import demo_shop_service

    end = time.monotonic() + seconds
    while demo_shop_service._build_lock.locked() and time.monotonic() < end:  # noqa: SLF001
        time.sleep(0.3)


def _assert_planner_knows_the_row_counts():
    """A filled demo shop is ANALYZEd: with "never analyzed" estimates its history list took 20 s instead of 30 ms."""
    from sqlalchemy import text

    from app.core.database import system_session

    with system_session() as s:
        rows = s.execute(text("SELECT count(*) FROM stock_movements")).scalar()
        estimate = s.execute(text("SELECT reltuples FROM pg_class WHERE oid = 'stock_movements'::regclass")).scalar()
    assert rows > 0 and estimate == rows


def test_each_visitor_gets_a_private_filled_demo_shop(demo_on, client):
    assert client.get("/api/v1/auth/options").json() == {"signup_enabled": True, "demo_enabled": True}
    one, user = _open_demo(client)
    assert user["shop"]["is_demo"] is True and user["role"] == "OWNER"

    designs = one.get("/designs", params={"limit": 50}).json()
    assert designs["total"] == 3
    assert {d["label"] for d in designs["items"]} == {"PER-101", "PER-102", "PMJ-201"}
    assert {c["name"] for c in one.get("/categories").json()} == {"Earrings", "Men's jewellery"}
    assert one.get("/bills").json()["total"] > 0                      # a year of sales with bills
    assert {d["name"] for d in one.get("/dealers").json()} >= {"Surat Lab Diamonds", "Mumbai Demifine Co."}
    _idle()
    _assert_planner_knows_the_row_counts()
    report = one.get("/insights/latest").json()                       # the AI report is waiting
    assert report and report["status"] in ("COMPLETE", "PARTIAL")

    two, user2 = _open_demo(client)
    assert user2["shop"]["id"] != user["shop"]["id"]
    # the first visitor empties their shop (e.g. to import their own Excel); the second one keeps everything
    assert one.post("/admin/reset", {"confirm": "RESET"}).status_code == 200
    assert one.get("/designs").json()["total"] == 0
    assert two.get("/designs").json()["total"] == 3
    assert two.patch("/settings", {"shop_name": "Meera Jewels"}).status_code == 200

    # account changes and invites stay off in the demo
    for res in (two.post("/auth/change-password", {"current_password": "x", "new_password": "Y-123456789"}),
                two.post("/team/invites", {"email": "a@example.com", "display_name": "A"})):
        assert res.status_code == 403 and res.json()["error"]["code"] == "DEMO_SHOP", res.text
    mailer.outbox.clear()
    assert client.post("/api/v1/auth/forgot-password", json={"email": "demo-owner"}).status_code == 200
    assert not mailer.outbox
    _idle()


def test_a_device_comes_back_to_its_own_demo_shop(demo_on, client):
    """A new tab, a closed phone browser or signing out must not use up another demo shop."""
    from datetime import datetime

    from app.core.clock import now_utc
    from app.core.database import system_session
    from app.models import Shop

    one, user, first = _open_demo(client, full=True)
    key = first["demo_resume"]
    assert key and key != first["access_token"]
    # the login lasts as long as the demo shop (24 hours), not the usual 12
    left = datetime.fromisoformat(first["expires_at"]) - now_utc()
    assert timedelta(hours=23, minutes=55) < left <= timedelta(hours=24)
    assert one.get("/designs").status_code == 200
    _idle()

    again, user2, second = _open_demo(client, resume=key, full=True)
    assert user2["shop"]["id"] == user["shop"]["id"]                       # same shop, same data
    assert second["expires_at"] == first["expires_at"]                     # its 24 hours do not restart
    assert again.get("/designs").json()["total"] == 3
    with system_session() as s:
        in_use = s.query(Shop).filter(Shop.is_demo.is_(True), Shop.demo_claimed_at.is_not(None)).count()
    assert in_use == 1                                                    # nothing else was taken

    # a come-back key is not a login, and a forged or stale one just opens a fresh shop
    assert client.get("/api/v1/auth/me", headers=bearer(key)).status_code == 401
    _, other = _open_demo(client, resume=key[:-4] + "abcd")
    assert other["shop"]["id"] != user["shop"]["id"]
    with system_session() as s:
        s.get(Shop, user["shop"]["id"]).demo_claimed_at = now_utc() - timedelta(hours=25)
        s.commit()
    _, after = _open_demo(client, resume=key)
    assert after["shop"]["id"] != user["shop"]["id"]
    _idle()


def test_a_full_demo_makes_room_instead_of_turning_visitors_away(demo_on, client, monkeypatch):
    from app.core import config as config_module
    from app.core.clock import now_utc
    from app.core.database import system_session
    from app.models import Shop

    _, first = _open_demo(client)
    _idle()
    with system_session() as s:
        total = s.query(Shop).filter(Shop.is_demo.is_(True)).count()
    monkeypatch.setenv("DEMO_MAX_SHOPS", str(total))                      # every place is now taken
    config_module.get_settings.cache_clear()
    with system_session() as s:            # every shop, the pool's ready ones too, was opened 10 minutes ago
        for shop in s.query(Shop).filter(Shop.is_demo.is_(True)):
            shop.demo_ready_at = shop.demo_ready_at or now_utc()
            shop.demo_claimed_at = now_utc() - timedelta(minutes=10)
        s.commit()
    r = client.post("/api/v1/auth/demo")
    assert r.status_code == 503 and r.json()["error"]["code"] == "DEMO_BUSY"   # all opened just now: wait

    with system_session() as s:
        s.get(Shop, first["shop"]["id"]).demo_claimed_at = now_utc() - timedelta(hours=3)
        s.commit()
    _, newcomer = _open_demo(client)       # the oldest makes room, and the visitor waits while it is refilled
    with system_session() as s:
        assert s.get(Shop, first["shop"]["id"]) is None
        assert s.query(Shop).filter(Shop.is_demo.is_(True)).count() == total   # exactly one shop was freed
    assert newcomer["shop"]["id"] != first["shop"]["id"]
    _idle()


def test_demo_shops_are_deleted_when_their_time_is_up(demo_on, client):
    from app.core.clock import now_utc
    from app.core.database import system_session
    from app.models import Bill, Design, Shop
    from app.services import demo_shop_service

    _, user = _open_demo(client)
    _idle()
    shop_id = user["shop"]["id"]
    with system_session() as s:
        s.get(Shop, shop_id).demo_claimed_at = now_utc() - timedelta(hours=25)
        s.commit()
    assert demo_shop_service.cleanup() >= 1
    with system_session() as s:
        assert s.get(Shop, shop_id) is None
        assert s.query(Design).filter(Design.shop_id == shop_id).count() == 0
        assert s.query(Bill).filter(Bill.shop_id == shop_id).count() == 0
        ready = s.query(Shop).filter(Shop.is_demo.is_(True)).count()
    assert ready >= 1                                                    # the ready pool shop is kept
    assert demo_shop_service.stats()["in_use"] == 0


def test_demo_checkout_runs_every_step_and_refuses_the_payment(demo_on, client):
    demo, _ = _open_demo(client)
    two, _ = _open_demo(client)
    _idle()
    m = demo.get("/billing/checkout/methods").json()
    assert m["demo"] is True and [x["code"] for x in m["methods"]] == ["upi", "card", "netbanking", "razorpay", "paypal"]
    plan = next(p for p in demo.get("/billing").json()["plans"] if float(p["price_monthly"]) > 0)

    r = demo.post("/billing/checkout", {"plan_id": plan["id"], "period": "MONTHLY", "email": "not-an-email",
                                        "method": "upi"})
    assert r.status_code == 422
    r = demo.post("/billing/checkout", {"plan_id": plan["id"], "period": "MONTHLY", "email": "Recruiter@Example.com",
                                        "method": "upi"})
    assert r.status_code == 201, r.text
    order = r.json()
    assert float(order["amount"]) == float(plan["price_monthly"]) and order["email"] == "recruiter@example.com"
    assert order["instructions"]["upi_id"].endswith("@nopay") and order["instructions"]["qr_svg"].startswith("data:")

    pay = lambda d: demo.post("/billing/checkout/pay", {"order_id": order["order_id"], "details": d})  # noqa: E731
    assert pay({"upi_mode": "id", "upi_id": "bad id"}).status_code == 422
    r = pay({"upi_mode": "id", "upi_id": "meera@okhdfcbank"})
    assert r.status_code == 402 and r.json()["error"]["code"] == "DEMO_PAYMENT"
    assert "demo" in r.json()["error"]["message"].lower()

    for method, details in (("card", {"card_brand": "VISA", "card_last4": "1111", "card_type": "credit"}),
                            ("netbanking", {"bank": "HDFC"}), ("razorpay", {}), ("paypal", {})):
        o = demo.post("/billing/checkout", {"plan_id": plan["id"], "period": "YEARLY", "email": "a@b.co",
                                            "method": method}).json()
        r = demo.post("/billing/checkout/pay", {"order_id": o["order_id"], "details": details})
        assert r.status_code == 402 and r.json()["error"]["code"] == "DEMO_PAYMENT", (method, r.text)
    bad = demo.post("/billing/checkout", {"plan_id": plan["id"], "period": "YEARLY", "email": "a@b.co",
                                          "method": "card"}).json()
    assert demo.post("/billing/checkout/pay", {"order_id": bad["order_id"],
                                               "details": {"card_brand": "VISA", "card_last4": "41111111"}}).status_code == 422

    # an order belongs to its shop, and is never a sign-in token
    assert two.post("/billing/checkout/pay", {"order_id": order["order_id"], "details": {}}).status_code == 400
    assert client.get("/api/v1/auth/me", headers=bearer(order["order_id"])).status_code == 401
    from app.core.database import system_session
    from app.models import AuditLog

    with system_session() as s:
        actions = {a for (a,) in s.query(AuditLog.action).filter(AuditLog.action.like("CHECKOUT_%"))}
        logged = [x for (x,) in s.query(AuditLog.after).filter(AuditLog.action == "CHECKOUT_PAY")]
    assert actions == {"CHECKOUT_STARTED", "CHECKOUT_PAY"}
    assert all("41111111" not in str(x) and "card_number" not in str(x) for x in logged)


def test_real_shops_have_no_online_checkout_yet(api):
    assert api.get("/billing/checkout/methods").json()["methods"] == []
    plan = api.get("/billing").json()["plans"][0]
    r = api.post("/billing/checkout", {"plan_id": plan["id"], "period": "MONTHLY", "email": "o@shop.in", "method": "upi"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "CHECKOUT_UNAVAILABLE"
