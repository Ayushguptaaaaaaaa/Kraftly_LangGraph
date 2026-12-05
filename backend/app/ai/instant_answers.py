"""Instant chat answers (no LLM) for common questions, built from the exact shop snapshot.

Used first for clear, common questions (so the chat feels instant) and as the fallback whenever
the AI model is busy or over quota. Questions that need reasoning ("why…", "should I…") or a
specific label go to the AI.
"""
from __future__ import annotations

import re

from app.ai.outputs import ChartPoint, ChatAnswer, ChatChart, ChatTable
from app.services.costing_service import format_inr_compact as inr

LABEL_RE = re.compile(r"\b[A-Za-z]{1,5}-\d{2,}\b")
FILTER_RE = re.compile(r"\b(in|from|for|during)\s+(?!this\b|the\b|my\b|me\b|total\b)[a-z]")
REASONING = ("why", "should i", "should we", "how can", "how do i improve", "advise", "suggest", "recommend", "kyun", "kya karu")
# "lowest / least selling" means FEWEST PIECES SOLD, never low stock
LOWEST = ("lowest", "least", "worst", "slowest", "bottom", "fewest", "poorest", "weakest", "sabse kam", "kam bik",
          "kam bikne", "minimum sell", "min sell")
SELLING = ("sell", "sold", "sale", "bik", "popular", "moving", "perform", "demand", "item", "design", "product",
           "piece", "label")
# instant answers only know today, this month and the last 30 days for the whole shop: anything narrower or
# another period goes to the AI and its tools
OTHER_PERIOD = ("january", "february", "march", "april", " may ", "june", "july", "august", "september", "october",
                "november", "december", " jan ", " feb ", " mar ", " apr ", " jun ", " jul ", " aug ", " sep ",
                " oct ", " nov ", " dec ", "quarter", " year", "week", "yesterday", "kal ", "diwali", "festival",
                "season", "20")
CORRECTION = ("no ", "no,", "nope", "not ", "that's not", "thats not", "that is not", "wrong", "i asked", "i said",
              "i meant", "i mean", "i told", "again", "galat", "nahi", "nahin", "instead", "actually", "only ")


def is_correction(question: str) -> bool:
    """The user is correcting or narrowing the previous answer ("no, I asked for the lowest-selling...")."""
    q = question.lower().strip()
    return q.startswith(CORRECTION) or any(w in q for w in ("i asked", "i said", "i told you", "not what i",
                                                             "galat", "wrong answer", "you gave", "you are giving",
                                                             "you're giving"))


def _categories_named(q: str, snap: dict) -> bool:
    names = [c["name"].lower() for c in snap.get("categories", [])]
    return any(n.rstrip("s") in q for n in names if len(n) > 2)


def _has(q: str, *words: str) -> bool:
    return any(w in q for w in words)


def _profit_table(rows: list[dict], first: str) -> ChatTable:
    return ChatTable(columns=[first, "Net revenue (₹)", "Net profit (₹)", "Margin %"],
                     rows=[[r["name"], round(r["net_revenue"]), round(r["net_profit"]),
                            r["margin_pct"] if r["margin_pct"] is not None else "—"] for r in rows[:12]])


def _bar(title: str, rows: list[dict], key: str) -> ChatChart | None:
    pts = [ChartPoint(label=str(r["name"]), value=float(r[key])) for r in rows[:10] if r.get(key)]
    return ChatChart(type="bar", title=title, data=pts, value_format="inr") if len(pts) >= 2 else None


def answer(question: str, snap: dict, strict: bool = True, note: str | None = None) -> ChatAnswer | None:
    """Return an instant answer, or None if the question needs the AI.
    strict=True: only clear, common questions (used before calling the AI).
    strict=False: the backup when the AI is unavailable; `note` (shown first) says so."""
    ans = _answer(question, snap, strict)
    if ans is not None and note:
        ans.answer_markdown = f"_{note}_\n\n{ans.answer_markdown}"
    return ans


def _label_facts(label: str, snap: dict) -> str | None:
    """What the snapshot already says about one label (it holds the top, lowest, sold-out and low designs)."""
    lab = label.upper()
    m = snap["this_month"]
    for t in m.get("top_sellers", []):
        if t["label"].upper() == lab:
            return f"**{t['label']}** is one of this month's top sellers: {t['sold']} pieces for {inr(t['sales_value'])}."
    for a in snap.get("sold_out_and_low", []):
        if a["label"].upper() == lab:
            state = "sold out" if a["status"] == "OUT" else f"running low ({a['stock']} left)"
            return (f"**{a['label']}** ({a['category']}) is {state}, with {a['demand'].lower()} demand and "
                    f"{a['sold_30d']} sold in the last 30 days.")
    for d in (snap.get("lowest_sellers_last_30_days") or {}).get("designs", []):
        if d["label"].upper() == lab:
            return (f"**{d['label']}** ({d['category']}) is among the slowest sellers: {d['sold_30d']} sold in 30 days, "
                    f"{d['stock']} in stock.")
    return None


def _answer(question: str, snap: dict, strict: bool) -> ChatAnswer | None:
    q = " " + question.lower().strip() + " "
    if not strict and (LABEL_RE.search(question) or " why " in q or _has(q, *REASONING)):
        # a reasoning or one-design question: no rule can explain causes, so don't pretend with an unrelated list
        lab = LABEL_RE.search(question)
        facts = _label_facts(lab.group(0), snap) if lab else None
        return ChatAnswer(answer_markdown=(facts + " " if facts else "")
                          + "Explaining the reasons needs the AI accountant. Please ask again in a minute.",
                          follow_up_questions=["What are my top sellers this month?", "Which designs sell the least?"])
    common = _has(q, "restock", "reorder", "re-order", "budget", "how much money", "sold out", "net profit")
    if strict and (LABEL_RE.search(question) or " why " in q or (_has(q, *REASONING) and not common)):
        return None
    lowest = _has(q, *LOWEST) and _has(q, *SELLING)
    if strict and (_has(q, *OTHER_PERIOD) or _categories_named(q, snap)
                   or (_has(q, *LOWEST) and _has(q, "profit", "margin", "revenue", "earn", "customer", "dealer",
                                              "city", "state", "country"))):
        return None
    month = snap["this_month"]
    k = month["kpis"]
    period = month["period"]
    today = snap["today"]

    # --- lowest sellers (fewest pieces sold; not low stock) ----------------------------------------
    if lowest and not _has(q, "profit", "margin"):
        return _lowest_sellers(q, snap)

    # --- profit -------------------------------------------------------------------------
    if _has(q, "profit", "margin", "munafa", "earn"):
        if _has(q, "today", "aaj"):
            t = today["totals"]
            rows = today["designs_sold_today"]
            text = (f"**Today ({today['date']}):** net revenue **{inr(t['net_revenue'])}**, net profit "
                    f"**{inr(t['net_profit'])}**" + (f" ({t['margin_pct']}% margin)" if t["margin_pct"] is not None else "")
                    + f" from {t['net_units']} net pieces." + ("" if rows else " No sales recorded yet today."))
            return ChatAnswer(answer_markdown=text, table=_profit_table(rows, "Design") if rows else None,
                              follow_up_questions=["What was my net profit this month, by category?",
                                                   "Which designs are sold out?"])
        if _has(q, "subcategor", "sub-categor", "sub categor"):
            rows = month["profit_by_subcategory"]
            return ChatAnswer(answer_markdown=f"**Net profit by subcategory, {period}:** total **{inr(k['net_profit'])}** "
                                              f"on net revenue {inr(k['net_revenue'])}.",
                              table=ChatTable(columns=["Subcategory", "Category", "Net revenue (₹)", "Net profit (₹)", "Margin %"],
                                              rows=[[r["name"], r.get("category", ""), round(r["net_revenue"]),
                                                     round(r["net_profit"]), r["margin_pct"] if r["margin_pct"] is not None else "—"]
                                                    for r in rows[:12]]),
                              chart=_bar("Net profit by subcategory", rows, "net_profit"),
                              follow_up_questions=["Which designs made the most profit this month?"])
        if _has(q, "design", "product", "item", "label", "piece"):
            rows = month["top_designs_by_profit"]
            return ChatAnswer(answer_markdown=f"**Most profitable designs, {period}:**" if rows else f"No sales yet in {period}.",
                              table=_profit_table(rows, "Design") if rows else None,
                              chart=_bar("Net profit by design", rows, "net_profit"),
                              follow_up_questions=["What was my net profit this month, by category?"])
        rows = month["profit_by_category"]
        text = (f"**{period}:** net revenue **{inr(k['net_revenue'])}**, cost of goods {inr(k['cogs'])}, "
                f"net profit **{inr(k['net_profit'])}**"
                + (f" (**{k['profit_margin_pct']}%** margin)" if k.get("profit_margin_pct") is not None else "") + ".")
        if rows:
            best = rows[0]
            text += f" {best['name']} made the most profit ({inr(best['net_profit'])})."
        return ChatAnswer(answer_markdown=text, table=_profit_table(rows, "Category") if rows else None,
                          chart=_bar("Net profit by category", rows, "net_profit"),
                          follow_up_questions=["Show net profit by subcategory", "Which designs made the most profit this month?"])

    # --- customers / regions / dealers (this month) ----------------------------------------
    who = snap.get("customers_regions_dealers_this_month") or {}
    # "top customer in India in November" has a filter -> AI + breakdown tool; "this month" is fine here
    filtered = bool(FILTER_RE.search(q))
    about_who = _has(q, "dealer", "supplier", "vendor", "karigar", "customer", "client", "grahak", "buyer", "who bought",
                     "country", "countries", "state", "city", "cities", "region")
    if strict and filtered and about_who:
        return None
    if _has(q, "dealer", "supplier", "vendor", "karigar") and not (strict and filtered):
        rows = who.get("top_dealers") or []
        if not rows:
            return ChatAnswer(answer_markdown=f"No purchases from dealers recorded in {period} yet.")
        top = rows[0]
        return ChatAnswer(
            answer_markdown=f"**Dealers, {period}:** most bought from **{top['name']}**: {top['pieces']} pieces for "
                            f"**{inr(top['amount'])}** ({top['share_pct']}% of purchases).",
            table=ChatTable(columns=["Dealer", "Pieces", "Amount (₹)", "Designs"],
                            rows=[[r["name"], r["pieces"], round(r["amount"]), r["designs"]] for r in rows]),
            chart=_bar("Purchases by dealer", [{"name": r["name"], "v": r["amount"]} for r in rows], "v"),
            follow_up_questions=["Who is my top customer this month?", "Which city buys the most?"])
    if _has(q, "customer", "client", "grahak", "buyer", "who buys", "who bought") and not (strict and filtered):
        rows = who.get("top_customers") or []
        if not rows:
            return ChatAnswer(answer_markdown=f"No named customers on bills in {period} yet. Add the customer when billing.")
        top = rows[0]
        walk = (who.get("customers") or {}).get("walk_in_share_pct", 0)
        return ChatAnswer(
            answer_markdown=f"**Top customer, {period}:** **{top['name']}**: {top['pieces']} pieces, "
                            f"**{inr(top['revenue'])}** ({top['share_pct']}% of sales). Walk-in customers: {walk}% of sales.",
            table=ChatTable(columns=["Customer", "Pieces", "Revenue (₹)", "Bills"],
                            rows=[[r["name"], r["pieces"], round(r["revenue"]), r["bills"]] for r in rows]),
            chart=_bar("Revenue by customer", [{"name": r["name"], "v": r["revenue"]} for r in rows], "v"),
            follow_up_questions=["Which city buys the most?", "Top customer in India this month?"])
    region = next((k for k, words in (("country", ("country", "countries", "desh", "abroad")),
                                      ("state", ("state", "states", "rajya")),
                                      ("city", ("city", "cities", "shehar", "region", "where do", "location")))
                   if _has(q, *words)), None)
    if region and not (strict and filtered):
        rows = who.get({"city": "top_cities", "state": "top_states", "country": "top_countries"}[region]) or []
        if not rows:
            return ChatAnswer(answer_markdown=f"No sales with a customer {region} in {period} yet.")
        top = rows[0]
        return ChatAnswer(
            answer_markdown=f"**Sales by {region}, {period}:** **{top['name']}** leads with **{inr(top['revenue'])}** "
                            f"({top['share_pct']}% of sales, {top['pieces']} pieces).",
            table=ChatTable(columns=[region.title(), "Pieces", "Revenue (₹)", "Share %"],
                            rows=[[r["name"], r["pieces"], round(r["revenue"]), r["share_pct"]] for r in rows]),
            chart=_bar(f"Revenue by {region}", [{"name": r["name"], "v": r["revenue"]} for r in rows], "v"),
            follow_up_questions=["Who is my top customer this month?", "Which dealer did I buy most from?"])

    # --- restock / budget -----------------------------------------------------------------
    if _has(q, "restock", "reorder", "re-order", "purchase", "buy", "budget", "kharid", "order more"):
        r = snap["restock_suggestion"]
        if not r["lines"]:
            return ChatAnswer(answer_markdown="Nothing needs restocking right now: every design is above its minimum stock.")
        return ChatAnswer(
            answer_markdown=(f"You should restock **{len(r['lines'])}+ designs**, an estimated **{inr(r['total_budget'])}** "
                             "(last purchase cost + inflation). Highest priority first. Open *Purchase Plans* to approve them."),
            table=ChatTable(columns=["Design", "Qty", "Priority", "Est. cost (₹)"],
                            rows=[[x["label"], x["qty"], x["priority"].lower(), round(x["line_total"])] for x in r["lines"]]),
            chart=ChatChart(type="pie", title="Budget by category", value_format="inr",
                            data=[ChartPoint(label=c["category"], value=c["amount"]) for c in r["by_category"]])
            if len(r["by_category"]) >= 2 else None,
            follow_up_questions=["Which designs are sold out?", "How much money is stuck in dead stock?"])

    # --- sold out / low ------------------------------------------------------------------------
    alerts = snap["sold_out_and_low"]
    if _has(q, "sold out", "out of stock", "khatam", "zero stock", "finished"):
        rows = [a for a in alerts if a["status"] == "OUT"]
        text = (f"**{k['out_of_stock']} designs are sold out.**" if k["out_of_stock"] else "No design is sold out right now. 🎉")
        return ChatAnswer(answer_markdown=text + (" High-demand ones should be restocked first." if any(a["demand"] == "HIGH" for a in rows) else ""),
                          table=ChatTable(columns=["Design", "Category", "Demand", "Sold (30d)"],
                                          rows=[[a["label"], a["category"], a["demand"].lower(), a["sold_30d"]] for a in rows]) if rows else None,
                          follow_up_questions=["What should I restock this month and how much money do I need?"])
    if _has(q, "low stock", "running low", "stock low", "low on stock", "kam stock", "stock kam", "below minimum",
            "low inventory") or (_has(q, " low ") and _has(q, "stock", "inventory")):
        rows = [a for a in alerts if a["status"] == "LOW"]
        return ChatAnswer(answer_markdown=f"**{k['low_stock']} designs are running low** (at or below their minimum stock).",
                          table=ChatTable(columns=["Design", "Category", "In stock", "Demand"],
                                          rows=[[a["label"], a["category"], a["stock"], a["demand"].lower()] for a in rows]) if rows else None,
                          follow_up_questions=["What should I restock this month and how much money do I need?"])

    # --- dead stock ------------------------------------------------------------------------------
    if _has(q, "dead", "not selling", "slow", "stuck", "nahi bik"):
        d = snap["dead_stock"]
        if not d["designs"]:
            return ChatAnswer(answer_markdown="No dead stock: every design with stock has sold recently. 🎉")
        return ChatAnswer(answer_markdown=f"**{inr(d['total_value'])}** is tied up in designs with no sale for {d['not_selling_days']}+ days.",
                          table=ChatTable(columns=["Design", "In stock", "Days since sale", "Value (₹)"],
                                          rows=[[x["label"], x["stock"], x["days_since_sale"], round(x["value"])] for x in d["designs"]]),
                          follow_up_questions=["What was my net profit this month, by category?"])

    # --- today's sales ----------------------------------------------------------------------------
    if _has(q, "today", "aaj") and _has(q, "sale", "sold", "sell", "revenue", "bik", "kitna", "how much", "today's",
                                        "business", "earn"):
        t = today["totals"]
        rows = today["designs_sold_today"]
        return ChatAnswer(answer_markdown=(f"**Today ({today['date']}):** {t['units_sold']} pieces sold, gross {inr(t['gross_sales'])}, "
                                           f"net revenue {inr(t['net_revenue'])}, net profit {inr(t['net_profit'])}.")
                          if rows else f"No sales recorded yet today ({today['date']}).",
                          table=_profit_table(rows, "Design") if rows else None,
                          follow_up_questions=["What was my net profit this month, by category?"])

    # --- best sellers / sales -------------------------------------------------------------------
    if _has(q, "top", "best", "selling", "bestseller", "popular", "highest", "most sold", "sabse zyada"):
        if _has(q, "categor"):
            cats = sorted(snap.get("inventory_health_by_category") or [], key=lambda c: (-c["sold_30d"], c["category"]))
            if cats:
                return ChatAnswer(answer_markdown=f"**Best-selling category, last 30 days:** **{cats[0]['category']}** "
                                                  f"with {cats[0]['sold_30d']} pieces sold.",
                                  table=ChatTable(columns=["Category", "Sold (30d)", "Sold (90d)", "In stock"],
                                                  rows=[[c["category"], c["sold_30d"], c["sold_90d"], c["pieces_in_stock"]]
                                                        for c in cats]),
                                  follow_up_questions=["Which category sells the least?", "Top sellers this month?"])
        rows = month["top_sellers"]
        return ChatAnswer(answer_markdown=f"**Top sellers, {period}:**" if rows else f"No sales yet in {period}.",
                          table=ChatTable(columns=["Design", "Pieces sold", "Sales (₹)"],
                                          rows=[[t["label"], t["sold"], round(t["sales_value"])] for t in rows]) if rows else None,
                          follow_up_questions=["Which designs made the most profit this month?"])
    if _has(q, "sales", "revenue", "sold", "compare", "last month"):
        ch = k.get("sales_change_pct")
        text = (f"**{period}:** {k['sales_units']} pieces sold for **{inr(k['sales_value'])}** "
                f"(net revenue {inr(k['net_revenue'])})" + (f", {ch:+.0f}% vs the same days last month" if ch is not None else "") + ".")
        trend = snap["sales_trend_6_months"]
        return ChatAnswer(answer_markdown=text,
                          chart=ChatChart(type="line", title="Sales, last 6 months", value_format="inr",
                                          data=[ChartPoint(label=t["month"], value=t["value"]) for t in trend]),
                          follow_up_questions=["What was my net profit this month, by category?", "Which designs are not selling?"])
    if _has(q, "stock value", "inventory value", "worth", "how much stock", "pieces"):
        return ChatAnswer(answer_markdown=(f"You hold **{k['total_pieces']} pieces** across {k['total_designs']} designs, worth "
                                           f"**{inr(k['stock_value_cost'])}** at cost ({inr(k['stock_value_selling'])} at selling price)."),
                          table=ChatTable(columns=["Category", "Pieces in stock", "Sold this month"],
                                          rows=[[c["name"], c["pieces_in_stock"], c["sold_this_month"]] for c in snap["categories"]]))
    if not strict:
        return ChatAnswer(
            answer_markdown=(f"The AI is busy right now, so here is a quick summary for {period}: sales **{inr(k['sales_value'])}**, "
                             f"net profit **{inr(k['net_profit'])}**, {k['out_of_stock']} sold out, {k['low_stock']} low. "
                             "Ask again in a minute for a full answer."),
            follow_up_questions=["What should I restock this month and how much money do I need?",
                                 "What was my net profit this month, by category?"])
    return None


def _lowest_sellers(q: str, snap: dict) -> ChatAnswer:
    """Fewest pieces sold in the last 30 days among designs in stock (unsold ones first), and the weakest design
    of every category; or the categories ranked weakest first."""
    low = snap.get("lowest_sellers_last_30_days") or {}
    cats = snap.get("inventory_health_by_category") or []
    if _has(q, "categor") and not _has(q, "item", "design", "product", "piece", "label", "across", "each", "every",
                                        "per ", "har "):
        ranked = sorted(cats, key=lambda c: (c["sold_30d"], c["sold_90d"], c["category"]))
        if not ranked:
            return ChatAnswer(answer_markdown="There are no categories with designs yet.")
        w = ranked[0]
        return ChatAnswer(
            answer_markdown=(f"**Lowest-selling category, last 30 days:** **{w['category']}**: {w['sold_30d']} pieces "
                             f"sold ({w['sold_90d']} in 90 days) with {w['pieces_in_stock']} pieces in stock"
                             + (f", about {w['days_of_cover']} days of stock at its selling rate" if w.get("days_of_cover") else "")
                             + "."),
            table=ChatTable(columns=["Category", "Sold (30d)", "Sold (90d)", "In stock", "Sell-through 90d %", "Days of cover"],
                            rows=[[c["category"], c["sold_30d"], c["sold_90d"], c["pieces_in_stock"],
                                   c["sell_through_90d_pct"] if c["sell_through_90d_pct"] is not None else "—",
                                   c["days_of_cover"] if c["days_of_cover"] is not None else "—"] for c in ranked]),
            follow_up_questions=[f"Which designs in {w['category']} sell the least?", "Which designs sell the least?",
                                 "How much money is stuck in dead stock?"])
    rows = low.get("designs") or []
    if not rows:
        return ChatAnswer(answer_markdown="No designs in stock to rank yet (new designs need 30 days of history).")
    w = rows[0]
    unsold = low.get("designs_in_stock_with_no_sale", 0)
    last = (f"no sale for {w['days_since_last_sale']} days" if w.get("days_since_last_sale") is not None else "never sold")
    text = (f"**Lowest-selling design, last 30 days:** **{w['label']}** ({w['category']}): {w['sold_30d']} sold in 30 days, "
            f"{w['sold_90d']} in 90 days, {w['stock']} in stock, {last}."
            + (f" In all, **{unsold} designs in stock sold nothing** in the last 30 days." if unsold else ""))
    per = low.get("lowest_per_category") or []
    if per:
        text += "\n\n**Lowest seller in each category:** " + "; ".join(
            f"{p['category']}: {p['label']} ({p['sold_30d']} sold, {p['stock']} in stock)" for p in per) + "."
    if low.get("new_designs_left_out"):
        text += f"\n\n_{low['new_designs_left_out']} designs added in the last 30 days are left out: too new to judge._"
    return ChatAnswer(answer_markdown=text,
                      table=ChatTable(columns=["Design", "Category", "Sold (30d)", "Sold (90d)", "In stock", "Days since sale"],
                                      rows=[[r["label"], r["category"], r["sold_30d"], r["sold_90d"], r["stock"],
                                             r["days_since_last_sale"] if r["days_since_last_sale"] is not None else "—"]
                                            for r in rows]),
                      follow_up_questions=["Which category sells the least?", "How much money is stuck in dead stock?",
                                           "What are my top sellers this month?"])

