import time

from app.ai import instant_answers


def _wait(api, sid, timeout=20):
    for _ in range(timeout * 10):
        last = api.get(f"/chat/sessions/{sid}").json()["messages"][-1]
        if last["status"] != "PENDING":
            return last
        time.sleep(0.1)
    raise AssertionError("chat did not answer")


def test_instant_answers_while_ai_lock_is_held(api):
    """Chat must not wait for the insights report (which holds the AI lock)."""
    from app.ai.llm import AI_LOCK

    api.post("/admin/demo-data", {})
    sid = api.post("/chat/sessions", {}).json()["id"]
    assert AI_LOCK.acquire(timeout=5)  # simulate an insights report in progress
    try:
        t0 = time.time()
        api.post(f"/chat/sessions/{sid}/messages", {"text": "What was my net profit this month, by category?"})
        last = _wait(api, sid)
        assert time.time() - t0 < 5
    finally:
        AI_LOCK.release()
    assert last["status"] == "COMPLETE" and last["payload"]["model_used"] == "instant"
    assert "net profit" in last["content"].lower() and last["payload"]["table"]["columns"][0] == "Category"


def test_intent_routing(api):
    from app.core.database import SessionLocal
    from app.core.tenant import shop_scope
    from app.services.chat_service import shop_snapshot

    api.post("/admin/demo-data", {})
    with shop_scope(1), SessionLocal() as db:   # the test's default shop
        snap = shop_snapshot(db)
    assert instant_answers.answer("What should I restock this month and how much money do I need?", snap).table
    assert instant_answers.answer("Which designs are sold out?", snap).table
    assert "Today" in instant_answers.answer("aaj ka profit kitna hua?", snap).answer_markdown
    assert instant_answers.answer("Show net profit by subcategory", snap).table.columns[0] == "Subcategory"
    # reasoning questions and specific labels go to the AI
    assert instant_answers.answer("Why are bangles selling less than necklaces?", snap) is None
    assert instant_answers.answer("How is ER-1005 doing?", snap) is None
    # non-strict fallback always answers
    assert instant_answers.answer("Tell me a joke", snap, strict=False) is not None


def test_lowest_sellers_are_not_low_stock(api):
    """"Lowest-selling" means fewest pieces sold (unsold designs first), never the low-stock list or top sellers."""
    from app.core.database import SessionLocal
    from app.core.tenant import shop_scope
    from app.services.chat_service import shop_snapshot

    c = api.category("Rings", label_prefix="RG")
    old = "2026-01-01"
    a, b, z = api.designs(c["id"], [{"label": f"RG-{n}", "cost_price": 100, "selling_price": 200, "opening_stock": 20}
                                     for n in (1, 2, 3)], opening_date=old)
    for _ in range(3):
        api.move(a["id"], "SALE", 2)
    api.move(b["id"], "SALE", 1)                  # RG-3 sold nothing
    with shop_scope(1), SessionLocal() as db:
        snap = shop_snapshot(db)
    low = snap["lowest_sellers_last_30_days"]
    assert [d["label"] for d in low["designs"]][:3] == ["RG-3", "RG-2", "RG-1"]
    assert low["designs_in_stock_with_no_sale"] == 1 and low["lowest_per_category"][0]["label"] == "RG-3"
    for q in ("What is my lowest selling item?", "Give me the least selling designs across categories",
              "sabse kam bikne wala item kaunsa hai?", "Which items are the slowest selling?"):
        ans = instant_answers.answer(q, snap)
        assert ans is not None and "Lowest-selling design" in ans.answer_markdown and "RG-3" in ans.answer_markdown, q
        assert ans.table.columns[2] == "Sold (30d)"
    cat = instant_answers.answer("Which category sells the least?", snap)
    assert "Lowest-selling category" in cat.answer_markdown
    assert "running low" in instant_answers.answer("Which designs are running low on stock?", snap).answer_markdown
    assert "Top sellers" in instant_answers.answer("What are my best selling designs?", snap).answer_markdown
    # beyond the snapshot, a reason, or a correction: the AI decides
    assert instant_answers.answer("Lowest selling designs in November?", snap) is None
    assert instant_answers.answer("Least profitable designs?", snap) is None
    assert instant_answers.is_correction("No no, I asked for the lowest-selling item across category")
    assert not instant_answers.is_correction("Which designs sell the least?")
    # the backup never answers a "why" with an unrelated list, and says the AI was not used
    why = instant_answers.answer("Why is RG-1 selling so fast?", snap, strict=False, note="AI busy.")
    assert why.table is None and why.answer_markdown.startswith("_AI busy._") and "AI accountant" in why.answer_markdown


def test_sales_ranking_tools_rank_from_either_end(api):
    from app.core.tenant import shop_scope
    from app.mcp_server import tools

    c = api.category("Rings", label_prefix="RG")
    a, b = api.designs(c["id"], [{"label": f"RG-{n}", "cost_price": 100, "selling_price": 200, "opening_stock": 9}
                                  for n in (1, 2)], opening_date="2026-01-01")
    api.move(a["id"], "SALE", 3)
    with shop_scope(1):
        low = tools.rank_designs_by_sales(order="lowest")
        top = tools.rank_designs_by_sales(order="highest", period_type="month")
        cats = tools.get_sales_summary(group_by="design", order="lowest")
        health = tools.get_inventory_health()
        least = tools.search_designs(sort="least_sold")
    assert [r["label"] for r in low["rows"]] == ["RG-2", "RG-1"] and low["rows"][0]["never_sold"]
    assert low["lowest_seller_per_category"][0]["label"] == "RG-2"
    assert top["rows"][0]["label"] == "RG-1" and top["rows"][0]["sold"] == 3
    assert cats["rows"][0] == {"name": "RG-2", "pieces": 0, "value": 0.0}
    rings = health["categories"][0]
    assert rings["pieces_in_stock"] == 15 and rings["sold_30d"] == 3 and rings["sell_through_90d_pct"] == 16.7
    assert rings["never_sold_designs"] == 1 and least["items"][0]["label"] == "RG-2"


def test_one_google_timeout_does_not_switch_the_chat_ai_off():
    """A 504 on chat pauses it briefly and a success lifts the pause; a daily quota pause stays."""
    from app.ai.llm import ModelManager

    class GoogleTimeout(Exception):
        code = 504

    m = ModelManager()
    assert m.report_failure("chat", GoogleTimeout("504 DEADLINE_EXCEEDED")) == "overload"
    assert not m._available("chat")
    m.report_success("chat")
    assert m._available("chat")

    class Daily(Exception):
        code = 429

    m.report_failure("chat", Daily("429 RESOURCE_EXHAUSTED quota per day"))
    m.report_success("chat")
    assert not m._available("chat")
