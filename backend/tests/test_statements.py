"""Item statement (stock ledger) and customer / dealer statements."""
from datetime import timedelta

from app.core.clock import today as shop_today  # the shop's day (IST), as the app counts it
from tests.test_tenancy import _stock, api_b, shop_b  # noqa: F401, F811  (fixtures)


def _period(days_back: int = 3) -> dict:
    t = shop_today()
    return {"period_type": "custom", "start": str(t - timedelta(days=days_back)), "end": str(t)}


def test_item_statement_runs_a_balance_from_opening_to_closing(api):
    _, d = _stock(api, "NL-7")                          # 5 pieces, opened 10 days ago
    dealer = api.post("/dealers", {"name": "Shree Gems"}).json()
    assert api.post("/stock/movements", {"design_id": d["id"], "type": "PURCHASE", "quantity": 4, "unit_price": 900,
                                         "dealer_id": dealer["id"]}).status_code == 201
    cust = api.post("/customers", {"name": "Meera Shah"}).json()
    bill = api.post("/bills", {"customer_id": cust["id"], "items": [{"design_id": d["id"], "quantity": 3}]}).json()
    # a cancelled sale is not on the statement
    gone = api.post("/bills", {"items": [{"design_id": d["id"], "quantity": 1}]}).json()
    assert api.post(f"/bills/{gone['id']}/void", {"reason": "typo"}).status_code == 200

    s = api.get(f"/designs/{d['id']}/statement", params=_period()).json()
    assert s["design"]["label"] == "NL-7"
    assert s["opening"] == 5
    assert [r["type"] for r in s["rows"]] == ["PURCHASE", "SALE"]
    assert [r["balance"] for r in s["rows"]] == [9, 6]
    assert s["rows"][0]["reference"] == "Shree Gems" and s["rows"][0]["qty_in"] == 4
    assert s["rows"][1]["reference"].startswith(f"Bill {bill['number']}") and s["rows"][1]["qty_out"] == 3
    assert s["closing"] == 6 and s["totals"]["qty_in"] == 4 and s["totals"]["qty_out"] == 3
    assert s["closing"] == s["opening"] + s["totals"]["qty_in"] - s["totals"]["qty_out"]

    # a period that starts before the opening stock shows it as an entry instead
    whole = api.get(f"/designs/{d['id']}/statement", params=_period(30)).json()
    assert whole["opening"] == 0 and whole["rows"][0]["type"] == "OPENING" and whole["closing"] == 6

    r = api.get(f"/designs/{d['id']}/statement/export", params=_period())
    assert r.status_code == 200 and r.content[:2] == b"PK"
    assert "item-statement-NL-7" in r.headers["content-disposition"]


def test_customer_and_dealer_statements(api):
    _, d = _stock(api, "NL-8")
    dealer = api.post("/dealers", {"name": "AD Fashion Hub", "city": "Mumbai"}).json()
    api.post("/stock/movements", {"design_id": d["id"], "type": "PURCHASE", "quantity": 6, "unit_price": 1000,
                                  "dealer_id": dealer["id"]})
    api.post("/stock/movements", {"design_id": d["id"], "type": "PURCHASE", "quantity": 2, "unit_price": 1100,
                                  "dealer_id": dealer["id"]})
    cust = api.post("/customers", {"name": "Anjali Mehta", "city": "Delhi"}).json()
    for qty in (2, 1):
        assert api.post("/bills", {"customer_id": cust["id"], "items": [{"design_id": d["id"], "quantity": qty}],
                                   "gst_pct": 3}).status_code == 201

    c = api.get(f"/customers/{cust['id']}/statement", params=_period()).json()
    assert c["party"]["name"] == "Anjali Mehta" and c["party"]["place"].startswith("Delhi")
    assert c["totals"]["bills"] == 2 and c["totals"]["pieces"] == 3
    assert c["totals"]["taxable"] == 4500 and c["totals"]["gst"] == 135 and c["totals"]["total"] == 4635
    assert c["lifetime"]["bills"] == 2

    dl = api.get(f"/dealers/{dealer['id']}/statement", params=_period()).json()
    assert dl["totals"]["deliveries"] == 2 and dl["totals"]["pieces"] == 8 and dl["totals"]["amount"] == 8200
    assert [r["label"] for r in dl["rows"]] == ["NL-8", "NL-8"]

    for url in (f"/customers/{cust['id']}/statement/export", f"/dealers/{dealer['id']}/statement/export"):
        r = api.get(url, params=_period())
        assert r.status_code == 200 and r.content[:2] == b"PK", url
    assert api.get("/customers/99999/statement").status_code == 404
    assert api.get("/suppliers/1/statement").status_code == 422   # only customers / dealers


def test_statements_stay_inside_the_shop(api, api_b):  # noqa: F811
    _, d = _stock(api, "NL-9")
    cust = api.post("/customers", {"name": "Private Person"}).json()
    for url in (f"/designs/{d['id']}/statement", f"/customers/{cust['id']}/statement",
                f"/designs/{d['id']}/statement/export"):
        assert api_b.get(url).status_code == 404, url
