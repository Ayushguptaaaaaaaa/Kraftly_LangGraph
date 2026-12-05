"""Multi-tenancy: every shop sees only its own data, through the API, the ORM, raw SQL (row-level security),
the MCP server, bill numbers, photos and live events."""
from __future__ import annotations

import json
from datetime import date, timedelta

import pytest
from sqlalchemy import text

from app.core.clock import today as shop_today  # the shop's day (IST), as the app counts it
from tests.conftest import Api, _login

MCP_HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}


@pytest.fixture()
def shop_b(client):
    """A second shop with its own owner login (owner2 / owner2)."""
    from app.core.database import SessionLocal
    from app.models.enums import Role
    from app.services.shop_service import NewUser, create_shop

    with SessionLocal() as db:
        shop = create_shop(db, "Shop B", [NewUser("owner2", "owner2", Role.OWNER, "Owner B")])
    return shop.id


@pytest.fixture()
def api_b(client, shop_b):
    return Api(client, _login(client, "owner2", "OWNER"))


def _stock(api, label="NL-1"):
    cat = api.category("Necklaces", label_prefix="NL", icon="necklace")
    opened = str(shop_today() - timedelta(days=10))
    design = api.designs(cat["id"], [{"label": label, "cost_price": 1000, "selling_price": 1500,
                                      "opening_stock": 5}], opening_date=opened)[0]
    return cat, design


def _bill(api, design_id):
    r = api.post("/bills", {"customer": {"name": "Walk-in"}, "items": [{"design_id": design_id, "quantity": 1}],
                            "payment_mode": "CASH"})
    assert r.status_code == 201, r.text
    return r.json()


def test_a_shop_cannot_see_or_touch_another_shops_data(api, api_b):
    cat, design = _stock(api)
    bill = _bill(api, design["id"])

    assert api_b.get("/designs").json()["total"] == 0
    assert api_b.get("/categories").json() == []
    assert api_b.get("/bills").json()["total"] == 0
    assert api_b.get("/customers").json() in ([], {"items": [], "total": 0})
    for url in (f"/designs/{design['id']}", f"/categories/{cat['id']}", f"/bills/{bill['id']}",
                f"/bills/{bill['id']}/pdf", f"/designs/by-label/{design['label']}"):
        assert api_b.get(url).status_code == 404, url
    assert api_b.post(f"/bills/{bill['id']}/void", {"reason": "x"}).status_code == 404
    assert api_b.move(design["id"], "SALE", 1).status_code == 404
    # shop A still has everything
    assert api.get(f"/designs/{design['id']}").json()["current_stock"] == 4


def test_business_keys_are_unique_per_shop_not_globally(api, api_b):
    _, a = _stock(api)
    _, b = _stock(api_b)                       # same category name, prefix and label in the other shop
    assert a["label"] == b["label"] == "NL-1" and a["id"] != b["id"]
    bill_a, bill_b = _bill(api, a["id"]), _bill(api_b, b["id"])
    year = shop_today().year
    assert bill_a["number"] == bill_b["number"] == f"INV-{year}-00001"   # each shop has its own bill series
    assert _bill(api, a["id"])["number"] == f"INV-{year}-00002"


def test_batch_bill_numbers_continue_the_shops_series_and_skip_used_numbers(api, api_b, shop_b):
    """next_bill_numbers (the demo shop's year of bills in one go) gives what next_bill_number would, one by one."""
    from app.core.database import SessionLocal
    from app.core.tenant import shop_scope
    from app.models import Setting
    from app.services import billing_service

    _, a = _stock(api)
    _bill(api, a["id"]), _bill(api, a["id"])          # INV-<year>-00001 and -00002 are taken
    year = shop_today().year
    with shop_scope(1), SessionLocal() as db:
        db.query(Setting).filter(Setting.key == "bill_seq").one().value = 0   # as if the counter were older
        numbers = billing_service.next_bill_numbers(db, [date(year, 1, 5), date(year, 1, 5), date(year - 1, 12, 9)])
        assert numbers == [f"INV-{year}-00003", f"INV-{year}-00004", f"INV-{year - 1}-00005"]
        assert billing_service.next_bill_number(db, date(year, 2, 1)) == f"INV-{year}-00006"   # counter moved on
        db.rollback()
    with shop_scope(shop_b), SessionLocal() as db:   # the other shop's series is untouched
        assert billing_service.next_bill_numbers(db, [date(year, 3, 1)]) == [f"INV-{year}-00001"]
        db.rollback()


def test_row_level_security_hides_other_shops_rows_from_raw_sql(api, api_b, shop_b):
    from app.core.database import SessionLocal
    from app.core.tenant import shop_scope, system_scope

    _stock(api)
    _stock(api_b, "NL-1")
    count = text("SELECT count(*) FROM designs")
    with shop_scope(1), SessionLocal() as db:
        assert db.execute(count).scalar() == 1
    with shop_scope(shop_b), SessionLocal() as db:
        assert db.execute(count).scalar() == 1
        assert db.execute(text("SELECT count(*) FROM designs WHERE shop_id = 1")).scalar() == 0
        assert db.execute(text("SELECT count(*) FROM shops")).scalar() == 1
    with system_scope(), SessionLocal() as db:
        assert db.execute(count).scalar() == 2
    with SessionLocal() as db:               # no shop at all: the database itself returns nothing
        assert db.execute(count).scalar() == 0


def test_row_level_security_blocks_writes_into_another_shop(api, shop_b):
    from sqlalchemy.exc import ProgrammingError

    from app.core.database import SessionLocal
    from app.core.tenant import shop_scope

    cat, _ = _stock(api)
    with shop_scope(shop_b), SessionLocal() as db:
        with pytest.raises(ProgrammingError, match="row-level security"):
            db.execute(text("INSERT INTO subcategories (shop_id, category_id, name, created_at, updated_at) "
                            "VALUES (1, :c, 'Sneaky', now(), now())"), {"c": cat["id"]})
        db.rollback()
        updated = db.execute(text("UPDATE designs SET selling_price = 1 WHERE shop_id = 1")).rowcount
        assert updated == 0


def test_orm_fails_closed_without_a_shop_and_refuses_cross_shop_rows(api, shop_b):
    from app.core.database import SessionLocal
    from app.core.tenant import TenantError, shop_scope
    from app.models import Category, Design

    _stock(api)
    with SessionLocal() as db, pytest.raises(TenantError):
        db.query(Design).all()
    with shop_scope(shop_b), SessionLocal() as db:
        assert db.query(Design).all() == []
        db.add(Category(shop_id=1, name="Rings", name_key="rings", label_prefix="RG", icon="ring"))
        with pytest.raises(TenantError):
            db.flush()
        db.rollback()


def test_token_must_match_the_users_shop(client, api, shop_b):
    from app.core.security import create_access_token

    forged, _ = create_access_token(1, "OWNER", shop_b)   # user 1 belongs to shop 1
    r = client.get("/api/v1/designs", headers={"Authorization": f"Bearer {forged}"})
    assert r.status_code == 401
    # a token from before shops existed (no shop claim) asks the user to log in again
    import jwt

    from app.core.config import get_settings

    s = get_settings()
    old = jwt.encode({"sub": "1", "role": "OWNER", "exp": 4102444800}, s.JWT_SECRET.get_secret_value(),
                     algorithm=s.JWT_ALGORITHM)
    r = client.get("/api/v1/designs", headers={"Authorization": f"Bearer {old}"})
    assert r.status_code == 401 and r.json()["error"]["code"] == "UNAUTHORIZED"


def test_disabled_shop_cannot_log_in(client, shop_b):
    from app.core.database import SessionLocal
    from app.core.tenant import system_scope
    from app.models import Shop

    with system_scope(), SessionLocal() as db:
        db.get(Shop, shop_b).is_active = False
        db.commit()
    r = client.post("/api/v1/auth/login", json={"username": "owner2", "password": "owner2", "role": "OWNER"})
    assert r.status_code == 403 and r.json()["error"]["code"] == "SHOP_DISABLED"


def test_mcp_server_serves_only_the_callers_shop(client, api, api_b, monkeypatch):
    _stock(api)
    call = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": "get_label_details", "arguments": {"label": "NL-1"}}}
    mine = client.post("/mcp", json=call, headers={**MCP_HEADERS, **api.h}).json()["result"]
    assert mine.get("isError") is not True and json.loads(mine["content"][0]["text"])["design"]["label"] == "NL-1"
    theirs = client.post("/mcp", json=call, headers={**MCP_HEADERS, **api_b.h}).json()["result"]
    assert theirs["isError"] is True and "No design" in theirs["content"][0]["text"]

    # the static service key must name the shop
    from app.core import config

    monkeypatch.setenv("MCP_API_KEY", "service-key-for-tests-only")
    config.get_settings.cache_clear()
    key = {"Authorization": "Bearer service-key-for-tests-only"}
    assert client.post("/mcp", json=call, headers={**MCP_HEADERS, **key}).status_code == 401
    named = client.post("/mcp", json=call, headers={**MCP_HEADERS, **key, "X-Shop-Id": "1"})
    assert named.status_code == 200 and named.json()["result"].get("isError") is not True


def test_photos_are_stored_per_shop(api, api_b):
    _, design = _stock(api_b)
    png = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4"
           b"\x89\x00\x00\x00\rIDATx\x9cc\xf8\x0f\x00\x00\x01\x01\x00\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82")
    r = api_b.c.post(f"/api/v1/designs/{design['id']}/photo", headers=api_b.h,
                     files={"file": ("p.png", png, "image/png")})
    assert r.status_code == 200, r.text
    assert "/shop_2/" in r.json()["photo_url"]


def test_live_updates_go_only_to_the_shops_own_topic(api, api_b, monkeypatch):
    from app.core.events import bus

    seen: list[str] = []
    real = bus.publish
    monkeypatch.setattr(bus, "publish", lambda topic, event, data: (seen.append(topic), real(topic, event, data)))
    _stock(api)
    assert seen and set(seen) == {"shop:1"}
