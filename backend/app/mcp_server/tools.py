"""MCP tools: read-only shop data and knowledge search.

Each tool is a plain typed function: the signature (with `Annotated[..., Field(description=...)]`) becomes the
tool's JSON input schema and the docstring becomes its description. Tools open their own database session and
return exact numbers, so agents never do arithmetic themselves. A tool that cannot answer raises a clear error;
MCP returns it as an `isError` result that the agent can read and correct.

`register(mcp)` publishes every tool on a FastMCP server, running each call in a worker thread (database and
retrieval work is blocking) and returning compact JSON.
"""
from __future__ import annotations

import functools
import inspect
import json
from collections.abc import Callable
from datetime import date, timedelta
from typing import Annotated, Any, Literal

import anyio
from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from pydantic import Field

from app.core import clock
from app.core.database import SessionLocal
from app.core.tenant import shop_scope
from app.services import (
    anomaly_service,
    costing_service,
    dashboard_service,
    design_service,
    metrics_service,
    period_service,
    reorder_service,
    report_service,
)

MAX_CHARS = 6000   # keep tool results small enough for a free-tier context window

PeriodType = Literal["day", "month", "quarter", "year"]
StockStatus = Literal["IN", "LOW", "OUT", "DEAD"]
DemandClass = Literal["HIGH", "STEADY", "LOW", "DEAD", "NEW"]
Label = Annotated[str, Field(description="Design label, e.g. ER-1012")]
Anchor = Annotated[str | None, Field(description="Any date inside the period, YYYY-MM-DD. Default today.")]
CategoryName = Annotated[str | None, Field(description="Category name, e.g. Earrings")]

SHOP_TOOLS: list[Callable[..., dict]] = []


def shop_tool(fn: Callable[..., dict]) -> Callable[..., dict]:
    SHOP_TOOLS.append(fn)
    return fn


# ---------------------------------------------------------------- helpers
def _period(db, period_type: str | None, anchor: str | None):
    return period_service.resolve(db, (period_type or "month").lower(), date.fromisoformat(anchor) if anchor else None)


def _category_id(db, name: str | None) -> int | None:
    """Category id for a name (exact, then partial match); -1 when the name matches nothing."""
    if not name:
        return None
    from app.models import Category

    c = db.query(Category).filter(Category.name_key == " ".join(name.strip().lower().split())).first()
    if not c:
        c = db.query(Category).filter(Category.name.ilike(f"%{name.strip()}%")).first()
    return c.id if c else -1


def _compact_design(item: dict) -> dict:
    keep = ("label", "name", "current_stock", "min_stock", "status", "demand_class", "sold_last_30d",
            "selling_price", "last_unit_cost")
    return {k: item.get(k) for k in keep} | {"category": item["category"]["name"],
                                             "subcategory": (item.get("subcategory") or {}).get("name")}


def to_json(obj: Any) -> str:
    """Compact JSON; long lists are halved until the text fits MAX_CHARS."""
    text = json.dumps(obj, default=str, separators=(",", ":"), ensure_ascii=False)
    if len(text) <= MAX_CHARS:
        return text
    if isinstance(obj, dict):
        for k, v in obj.items():
            if isinstance(v, list) and len(v) > 5:
                return to_json({**obj, k: v[: max(5, len(v) // 2)], "truncated": True})
    if isinstance(obj, list) and len(obj) > 5:
        return to_json({"items": obj[: len(obj) // 2], "truncated": True})
    return text[:MAX_CHARS]


# ---------------------------------------------------------------- shop tools
@shop_tool
def get_shop_overview() -> dict:
    """Shop KPIs for the current month: stock value, pieces, sales, sold-out/low/dead counts and top sellers."""
    with SessionLocal() as db:
        ov = dashboard_service.overview(db, period_service.resolve(db, "month"))
    return {"kpis": ov["kpis"], "stock_health": ov["stock_health"], "period": ov["period"]["label"],
            "top_sellers": [{"label": t["label"], "sold": t["sold_units"], "value": t["sales_value"]}
                            for t in ov["top_sellers"]]}


@shop_tool
def search_designs(
    query: Annotated[str | None, Field(description="Text in label or name, e.g. 'ER-10' or 'jhumka'")] = None,
    category: CategoryName = None,
    status: StockStatus | None = None,
    demand: DemandClass | None = None,
    sort: Annotated[Literal["most_sold", "least_sold", "most_stock", "least_stock", "most_value"],
                    Field(description="Order: most/least sold in 30 days, most/least pieces in stock, most money "
                                      "tied up")] = "most_sold",
    limit: Annotated[int, Field(ge=1, le=20)] = 15,
) -> dict:
    """Find designs by text, category, stock status or demand class. Returns stock and sales per design."""
    order = {"most_sold": "-sold_last_30d", "least_sold": "sold_last_30d", "most_stock": "-current_stock",
             "least_stock": "current_stock", "most_value": "-stock_value"}[sort]
    with SessionLocal() as db:
        res = design_service.list_designs(db, category_id=_category_id(db, category), search=query,
                                          statuses=[status] if status else None,
                                          demands=[demand] if demand else None, sort=order,
                                          page_size=limit)
    return {"total": res["total"], "items": [_compact_design(i) for i in res["items"]]}


@shop_tool
def get_label_details(label: Label) -> dict:
    """Full details of one design label: stock, status, demand, prices, last 10 entries and 6-month sales."""
    with SessionLocal() as db:
        d = design_service.by_label(db, label)
        h = design_service.history(db, d["id"], 6)
    keep = ("label", "name", "current_stock", "min_stock", "status", "demand_class", "sold_last_30d", "velocity_30d",
            "days_since_last_sale", "selling_price", "last_unit_cost", "metal", "purity")
    return {"design": {k: d[k] for k in keep} | {"category": d["category"]["name"]},
            "monthly": [{"month": m["month"], "sold": m["sold"], "received": m["received"]} for m in h["monthly"]],
            "last_entries": [{"date": m["occurred_on"], "type": m["type"], "qty": m["quantity"], "void": m["is_void"]}
                             for m in h["movements"][:10]]}


@shop_tool
def get_period_stock(period_type: PeriodType = "month", anchor: Anchor = None, category: CategoryName = None) -> dict:
    """Opening, received, sold and closing stock per design for a day, month or quarter (top 40 by sold)."""
    from app.api.routes.periods import period_stock

    with SessionLocal() as db:
        p = _period(db, period_type, anchor)
        data = period_stock(db, p, _category_id(db, category), None, None, None, "-sold", 1, 40)
    return {"period": p.label, "totals": data["totals"],
            "rows": [{"label": r["design"]["label"], "category": r["design"]["category_name"],
                      "opening": r["opening"] + r["opening_added"], "received": r["received"], "sold": r["sold"],
                      "closing": r["closing"]} for r in data["rows"]["items"]]}


@shop_tool
def get_sales_summary(
    period_type: PeriodType = "month",
    anchor: Anchor = None,
    group_by: Literal["category", "subcategory", "design"] = "category",
    order: Annotated[Literal["highest", "lowest"],
                     Field(description="highest = best sellers first; lowest = weakest first, with groups that "
                                       "sold nothing")] = "highest",
    limit: Annotated[int, Field(ge=1, le=20)] = 15,
) -> dict:
    """Sales (pieces and ₹) in a day, month or quarter grouped by category, subcategory or design, best or weakest
    first. For the lowest-selling DESIGNS prefer rank_designs_by_sales (it skips sold-out and brand-new designs)."""
    with SessionLocal() as db:
        p = _period(db, period_type, anchor)
        snap = metrics_service.snapshot(db)
        sales = metrics_service.sales_by_design(db, p.start, p.effective_end)
        groups: dict[str, list] = {}
        if order == "lowest":   # the weakest groups are often the ones with no sale at all
            for d in snap.designs.values():
                if d.is_active:
                    groups.setdefault(d.label if group_by == "design" else
                                      d.subcategory.name if group_by == "subcategory" and d.subcategory else
                                      d.category.name, [0, 0.0])
        for design_id, (qty, value) in sales.items():
            d = snap.designs.get(design_id)
            if not d:
                continue
            key = (d.label if group_by == "design" else
                   d.subcategory.name if group_by == "subcategory" and d.subcategory else d.category.name)
            g = groups.setdefault(key, [0, 0.0])
            g[0] += qty
            g[1] += float(value)
    sign = 1 if order == "lowest" else -1
    rows = sorted(({"name": k, "pieces": v[0], "value": round(v[1], 2)} for k, v in groups.items()),
                  key=lambda r: (sign * r["pieces"], sign * r["value"], r["name"]))
    return {"period": p.label, "order": order, "total_pieces": sum(r["pieces"] for r in rows),
            "total_value": round(sum(r["value"] for r in rows), 2), "rows": rows[:limit]}


@shop_tool
def rank_designs_by_sales(
    order: Annotated[Literal["lowest", "highest"],
                     Field(description="lowest = least / slowest / worst selling first (designs that sold nothing "
                                       "come first); highest = best sellers first")] = "lowest",
    period_type: Annotated[Literal["last_30_days", "last_90_days", "day", "month", "quarter", "year"],
                           Field(description="Sales window. Default last_30_days")] = "last_30_days",
    anchor: Anchor = None,
    category: CategoryName = None,
    include_sold_out: Annotated[bool, Field(description="Also rank designs with no stock left")] = False,
    limit: Annotated[int, Field(ge=1, le=25)] = 15,
) -> dict:
    """Every design ranked by pieces sold: the lowest-selling (least selling, slowest, worst, not moving) or the
    best-selling designs, across all categories or in one, with stock in hand and days since the last sale.
    Also gives the lowest (or best) seller of every category. Low SALES, not low STOCK: for stock at or below
    minimum use get_stock_alerts."""
    with SessionLocal() as db:
        today = clock.today()
        if period_type in ("last_30_days", "last_90_days"):
            days = 30 if period_type == "last_30_days" else 90
            start, end, label = today - timedelta(days=days - 1), today, f"last {days} days"
        else:
            p = _period(db, period_type, anchor)
            start, end, label = p.start, p.effective_end, p.label
        res = metrics_service.rank_designs_by_sales(db, start, end, order, _category_id(db, category),
                                                    in_stock_only=not include_sold_out, limit=limit)
    keep = ("label", "name", "category", "sold", "sales_value", "sold_90d", "current_stock", "days_since_last_sale",
            "never_sold")
    return {"period": label, "order": order, "designs_ranked": res["designs_ranked"],
            "designs_with_no_sale_in_period": res["designs_with_no_sale"],
            "new_designs_left_out": res["new_designs_left_out"],
            "rows": [{k: r[k] for k in keep} for r in res["rows"]],
            f"{order}_seller_per_category": [{k: r[k] for k in ("category", "label", "name", "sold", "current_stock")}
                                             for r in res["per_category"]]}


@shop_tool
def get_inventory_health(category: CategoryName = None) -> dict:
    """An accountant's stock review per category: stock value at cost, pieces, 30/90-day sales, sell-through %,
    days of stock cover, stock turnover per year, dead stock money, sold-out, low and never-sold designs. Use for
    where money is stuck, which category moves slowest, how long stock lasts, overstock or understock."""
    with SessionLocal() as db:
        rows = metrics_service.inventory_health(db, category_id=_category_id(db, category))
    return {"categories": rows,
            "notes": {"sell_through_90d_pct": "sold in 90 days / (sold + in stock)",
                      "days_of_cover": "days current stock lasts at the 90-day selling rate",
                      "turnover_per_year": "yearly cost of goods sold / stock value at cost"}}


@shop_tool
def compare_periods(
    period_type: Literal["month", "quarter"] = "month",
    anchor_a: Annotated[str | None, Field(description="Date in the first period, YYYY-MM-DD (default: current)")] = None,
    anchor_b: Annotated[str | None, Field(description="Date in the second period (default: the one before)")] = None,
    group_by: Literal["category", "design"] = "category",
) -> dict:
    """Compare sales of two months or quarters, grouped by category or design."""
    with SessionLocal() as db:
        a = _period(db, period_type, anchor_a)
        b = _period(db, period_type, anchor_b) if anchor_b else period_service.previous(db, a)
        res = report_service.period_comparison(db, a, b, group_by)
    return {**res, "rows": res["rows"][:20]}


@shop_tool
def get_stock_alerts(
    status: Annotated[Literal["OUT", "LOW", "DEAD"] | None, Field(description="Default: all three")] = None,
) -> dict:
    """Designs that are sold out (OUT), low (LOW) or not selling (DEAD), with demand and the value tied up."""
    keep = ("label", "category_name", "status", "current_stock", "min_stock", "demand_class", "sold_last_30d",
            "days_since_last_sale", "value_tied_up")
    with SessionLocal() as db:
        rows = dashboard_service.alerts(db, [status] if status else None)
    return {"count": len(rows), "items": [{k: r[k] for k in keep} for r in rows[:30]]}


@shop_tool
def get_demand_classification(category: CategoryName = None, demand_class: DemandClass | None = None) -> dict:
    """System-computed demand class per design (HIGH/STEADY/LOW/DEAD/NEW) with sales velocity."""
    with SessionLocal() as db:
        res = design_service.list_designs(db, category_id=_category_id(db, category),
                                          demands=[demand_class] if demand_class else None,
                                          sort="-sold_last_30d", page_size=30)
        snap = metrics_service.snapshot(db)
    return {"total": res["total"], "items": [
        {"label": i["label"], "category": i["category"]["name"], "demand": i["demand_class"],
         "sold_30d": i["sold_last_30d"], "velocity_30d": snap.states[i["id"]].velocity_30d,
         "stock": i["current_stock"]} for i in res["items"]]}


@shop_tool
def get_reorder_baseline(category: CategoryName = None) -> dict:
    """The system's rule-based restock suggestions with exact quantities, costs and the total budget."""
    with SessionLocal() as db:
        base = reorder_service.baseline(db, _category_id(db, category))
    return {"total_estimated": base["total_estimated"], "by_category": base["by_category"],
            "items": [{"label": i["design"]["label"], "category": i["design"]["category_name"],
                       "stock": i["current_stock"], "suggested_qty": i["suggested_qty"], "priority": i["priority"],
                       "expected_unit_cost": i["expected_unit_cost"], "line_total": i["line_total"],
                       "reason": i["reason"]} for i in base["items"][:30]]}


@shop_tool
def calculate_purchase_cost(label: Label,
                            quantity: Annotated[int, Field(ge=1, le=10000, description="Pieces to buy")]) -> dict:
    """Exact expected purchase cost for a label and quantity (last cost + inflation %). Always use this instead
    of doing arithmetic."""
    with SessionLocal() as db:
        return costing_service.calculate_purchase_cost(db, label, int(quantity))


@shop_tool
def get_anomaly_candidates(days: Annotated[int, Field(ge=7, le=365)] = 90) -> dict:
    """Rule-detected unusual entries: big sales, cost jumps, price below cost, frequent undo and similar."""
    with SessionLocal() as db:
        return {"items": anomaly_service.candidates(db, days)}


@shop_tool
def get_sales_trend(months: Annotated[int, Field(ge=1, le=24)] = 12, category: CategoryName = None) -> dict:
    """Monthly sales (pieces and ₹) for the last N months, optionally for one category."""
    with SessionLocal() as db:
        cid = _category_id(db, category)
        res = report_service.sales_trend(db, months, cid if cid and cid > 0 else None, "total")
    return {"category": category or "all", "points": res["series"][0]["points"] if res["series"] else []}


@shop_tool
def get_profitability(
    period_type: PeriodType = "month",
    anchor: Anchor = None,
    group_by: Literal["category", "subcategory", "design"] = "category",
    category: CategoryName = None,
    limit: Annotated[int, Field(ge=1, le=25)] = 15,
) -> dict:
    """Net revenue (sales minus customer returns), cost of goods, net profit and margin % for a day, month or
    quarter, grouped by category, subcategory or design. Numbers are exact."""
    from app.services import profit_service

    keep = ("name", "category", "units_sold", "units_returned", "net_revenue", "cogs", "net_profit", "margin_pct")
    with SessionLocal() as db:
        cid = _category_id(db, category)
        res = profit_service.profitability(db, _period(db, period_type, anchor), group_by,
                                           cid if cid and cid > 0 else None, limit=limit)
    return {"period": res["period"]["label"], "totals": res["totals"],
            "rows": [{k: r.get(k) for k in keep if k in r} for r in res["rows"]]}


@shop_tool
def get_sales_breakdown(
    group_by: Annotated[str, Field(description=(
        "Sales: customer, city, state, country, design, category, subcategory, metal, month, payment_mode. "
        "Purchases: dealer, dealer_city, dealer_state, design, category, metal, month."))] = "customer",
    kind: Literal["sales", "purchases"] = "sales",
    period_type: Annotated[Literal["day", "month", "quarter", "all"],
                           Field(description="'all' for all time")] = "month",
    anchor: Anchor = None,
    country: Annotated[str | None, Field(description="Filter sales by customer country, e.g. India")] = None,
    state: Annotated[str | None, Field(description="Filter sales by customer state, e.g. Maharashtra")] = None,
    city: Annotated[str | None, Field(description="Filter sales by customer city, e.g. Mumbai")] = None,
    customer: Annotated[str | None, Field(description="Filter sales by customer name (partial ok)")] = None,
    dealer: Annotated[str | None, Field(description="Filter purchases by dealer name (partial ok)")] = None,
    metal: Literal["GOLD", "SILVER", "PLATINUM", "IMITATION", "OTHER"] | None = None,
    limit: Annotated[int, Field(ge=1, le=25)] = 10,
) -> dict:
    """Exact pieces and revenue (sales) or pieces and cost (purchases), grouped by customer, city, state, country,
    dealer, design, category, material or month, with any mix of filters. Use for: top customer in a country or
    month, sales by region, what a dealer supplied."""
    from app.models import Customer, Dealer
    from app.services import explorer_service

    with SessionLocal() as db:
        filters: dict = {}
        label = "all time"
        if period_type != "all":
            p = _period(db, period_type, anchor)
            filters.update(date_from=p.start, date_to=p.end)
            label = p.label
        for key, value in (("country", country), ("state", state), ("city", city)):
            if value:
                filters[key] = value.strip().title()
        if metal:
            filters["metal"] = metal
        if customer:
            c = db.query(Customer).filter(Customer.name_key.like(f"%{customer.strip().lower()}%")).first()
            if not c:
                raise ValueError(f"No customer named {customer}")
            filters["customer_id"] = c.id
        if dealer:
            d = db.query(Dealer).filter(Dealer.name_key.like(f"%{dealer.strip().lower()}%")).first()
            if not d:
                raise ValueError(f"No dealer named {dealer}")
            filters["dealer_id"] = d.id
        groups = explorer_service.SALES_GROUPS if kind == "sales" else explorer_service.PURCHASE_GROUPS
        gb = group_by if group_by in groups else ("customer" if kind == "sales" else "dealer")
        res = explorer_service.explore(db, kind, filters, gb, "value", "desc", 1, limit)
    value_name = "revenue" if kind == "sales" else "cost"
    return {"kind": kind, "period": label, "filters": {k: str(v) for k, v in filters.items() if "date" not in k},
            "group_by": gb, "totals": {"pieces": res["totals"]["qty"], value_name: res["totals"]["value"]},
            "rows": [{"name": i["label"], "pieces": i["qty"], value_name: i["value"], "share_pct": i["share_pct"]}
                     for i in res["items"]]}


# ---------------------------------------------------------------- knowledge (RAG)
def search_knowledge(
    query: Annotated[str, Field(description="What to look up, in plain words")],
    k: Annotated[int, Field(ge=1, le=8, description="How many passages")] = 4,
    kind: Annotated[Literal["knowledge", "report"] | None,
                    Field(description="Only trade knowledge, or only past AI reports")] = None,
) -> dict:
    """Search the jewellery knowledge base (metals and purity, hallmark/HUID, GST and billing rules, imitation
    jewellery such as AD and Kundan, festivals and seasons, inventory and dealer practice, customer habits by
    region, how to use Kraftly) and past AI insight reports. Hybrid retrieval (keyword + vector). Returns the best
    passages with their source."""
    from app.rag import search_payload

    return search_payload(query, k, kind)


ALL_TOOLS: list[Callable[..., dict]] = [*SHOP_TOOLS, search_knowledge]
READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)


def _threaded(fn: Callable[..., dict]):
    """Async MCP handler for a blocking tool: runs it in a worker thread and returns compact JSON. The wrapper keeps
    the original signature and docstring, which FastMCP turns into the tool schema."""

    @functools.wraps(fn)
    async def handler(**kwargs: Any) -> str:
        from app.ai.guardrails import pii

        vault = pii.current()     # set by an in-process agent run: names in, placeholders out
        call = functools.partial(fn, **(vault.tool_args(kwargs) if vault else kwargs))
        shop = _request_shop()
        if shop is None:          # in-process transport: the agent's shop is already in context
            out = to_json(await anyio.to_thread.run_sync(call))
        else:
            with shop_scope(shop):    # HTTP transport: the shop the endpoint authorised (http.py)
                out = to_json(await anyio.to_thread.run_sync(call))
        return vault.tool_result(out) if vault else out

    return handler


def _request_shop() -> int | None:
    from mcp.server.lowlevel.server import request_ctx

    try:
        request = request_ctx.get().request
    except LookupError:
        return None
    scope = getattr(request, "scope", None) or {}
    return (scope.get("state") or {}).get("shop_id")


def register(mcp: FastMCP) -> None:
    for fn in ALL_TOOLS:
        mcp.add_tool(_threaded(fn), name=fn.__name__, description=inspect.getdoc(fn), annotations=READ_ONLY,
                     structured_output=False)
