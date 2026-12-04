from datetime import date

from app.services import period_service


def test_financial_quarters(client):
    from app.core.database import SessionLocal
    from app.core.tenant import shop_scope
    with shop_scope(1), SessionLocal() as db:   # the test's default shop
        p = period_service.resolve(db, "quarter", date(2027, 1, 15))
        assert (p.start, p.end) == (date(2027, 1, 1), date(2027, 3, 31))
        assert p.short_label == "Q4 FY2026-27"
        p = period_service.resolve(db, "quarter", date(2026, 4, 1))
        assert p.short_label == "Q1 FY2026-27" and p.end == date(2026, 6, 30)
        p = period_service.resolve(db, "quarter", date(2026, 11, 19))
        assert p.short_label == "Q3 FY2026-27" and p.start == date(2026, 10, 1)
        prev = period_service.previous(db, p)
        assert prev.start == date(2026, 7, 1)
        m = period_service.resolve(db, "month", date(2026, 2, 10))
        assert m.end == date(2026, 2, 28) and m.label == "February 2026"


def test_financial_year(client, api):
    from app.core.database import SessionLocal
    from app.core.tenant import shop_scope
    with shop_scope(1), SessionLocal() as db:
        y = period_service.resolve(db, "year", date(2027, 2, 10))
        assert (y.start, y.end) == (date(2026, 4, 1), date(2027, 3, 31))
        assert y.short_label == "FY2026-27" and y.label == "FY2026-27 (Apr 2026 – Mar 2027)"
        assert period_service.resolve(db, "year", date(2026, 4, 1)).start == date(2026, 4, 1)
        assert period_service.previous(db, y).start == date(2025, 4, 1)
    opts = api.get("/periods/options").json()
    assert len(opts["years"]) == 3 and opts["years"][0]["period_type"] == "year"
    assert api.get("/dashboard/overview", params={"period_type": "year"}).status_code == 200


def test_history_counts_entries_of_each_type(api):
    from tests.test_tenancy import _stock

    _, d = _stock(api, "CT-1")
    api.post("/stock/movements", {"design_id": d["id"], "type": "PURCHASE", "quantity": 3, "unit_price": 100})
    api.post("/bills", {"items": [{"design_id": d["id"], "quantity": 2}]})
    page = api.get("/stock/movements", params={"type": "SALE"}).json()
    assert page["total"] == 1
    assert page["counts"] == {"OPENING": 1, "PURCHASE": 1, "SALE": 1}     # counts ignore the type filter
