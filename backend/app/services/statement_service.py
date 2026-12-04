"""Statements: an item's stock ledger and a customer's or dealer's account for a period, with Excel export.

Item statement: opening balance, every movement in the period with a running balance, closing balance.
Customer statement: the bills in the period (cancelled bills left out), with totals.
Dealer statement: what came in from the dealer (and went back to them) in the period, with totals.
"""
from __future__ import annotations

from decimal import Decimal

from sqlalchemy import func
from sqlalchemy.orm import Session, joinedload

from app.models import Bill, StockMovement
from app.models.enums import IN_TYPES, MovementType
from app.services import contacts_service, design_service, period_service
from app.services.costing_service import money
from app.services.import_export_service import build_xlsx

TYPE_LABEL = {
    MovementType.OPENING: "Opening stock",
    MovementType.PURCHASE: "New stock received",
    MovementType.CUSTOMER_RETURN: "Customer return",
    MovementType.ADJUSTMENT_IN: "Correction (+)",
    MovementType.SALE: "Sale",
    MovementType.SUPPLIER_RETURN: "Return to supplier",
    MovementType.ADJUSTMENT_OUT: "Correction (−)",
}
DEALER_TYPES = (MovementType.PURCHASE, MovementType.OPENING, MovementType.SUPPLIER_RETURN)


def _file_part(p: period_service.Period) -> str:
    """ASCII only (it goes in a header): 2026-12 for a month, 2026-12-01_2026-12-04 otherwise."""
    if p.period_type == "month":
        return p.start.strftime("%Y-%m")
    if p.period_type == "day":
        return p.start.isoformat()
    return f"{p.start.isoformat()}_{p.end.isoformat()}"


def _safe(name: str) -> str:
    return "".join(ch if ch.isascii() and ch.isalnum() else "-" for ch in name).strip("-")[:40]


def _reference(m: StockMovement) -> str:
    if m.bill_id and m.bill:
        return f"Bill {m.bill.number} · {m.bill.customer_name}"
    if m.dealer_id and m.dealer:
        return m.dealer.name
    return m.note or ""


# ---------------------------------------------------------------- item
def item_statement(db: Session, design_id: int, p: period_service.Period) -> dict:
    d = design_service.get(db, design_id)
    end = p.effective_end
    opening = (db.query(func.coalesce(func.sum(StockMovement.signed_qty), 0))
               .filter(StockMovement.design_id == d.id, StockMovement.is_void.is_(False),
                       StockMovement.occurred_on < p.start).scalar())
    moves = (db.query(StockMovement)
             .options(joinedload(StockMovement.bill), joinedload(StockMovement.dealer))
             .filter(StockMovement.design_id == d.id, StockMovement.is_void.is_(False),
                     StockMovement.occurred_on >= p.start, StockMovement.occurred_on <= end)
             .order_by(StockMovement.occurred_on, StockMovement.id).all())
    balance = int(opening or 0)
    rows = []
    qty_in = qty_out = 0
    sales_value = Decimal(0)
    by_type: dict[str, int] = {}
    for m in moves:
        balance += m.signed_qty
        is_in = m.type in IN_TYPES
        qty_in += m.quantity if is_in else 0
        qty_out += 0 if is_in else m.quantity
        by_type[m.type.value] = by_type.get(m.type.value, 0) + m.quantity
        value = money((m.unit_price or 0) * m.quantity) if m.unit_price is not None else None
        if m.type == MovementType.SALE and value is not None:
            sales_value += value
        rows.append({
            "id": m.id, "date": m.occurred_on, "type": m.type.value, "type_label": TYPE_LABEL[m.type],
            "reference": _reference(m), "bill_id": m.bill_id, "dealer_id": m.dealer_id,
            "qty_in": m.quantity if is_in else 0, "qty_out": 0 if is_in else m.quantity,
            "rate": money(m.unit_price) if m.unit_price is not None else None, "value": value, "balance": balance,
        })
    return {
        "design": {"id": d.id, "label": d.label, "name": d.name,
                   "category_name": d.category.name if d.category else None},
        "period": period_service.to_out(db, p),
        "opening": int(opening or 0),
        "rows": rows,
        "totals": {"qty_in": qty_in, "qty_out": qty_out, "by_type": by_type, "sales_value": money(sales_value)},
        "closing": balance,
    }


def item_statement_xlsx(db: Session, design_id: int, p: period_service.Period) -> tuple[str, bytes]:
    s = item_statement(db, design_id, p)
    rows: list[list] = [[s["period"]["start"].isoformat(), "Opening balance", "", "", "", "", "", s["opening"]]]
    for r in s["rows"]:
        rows.append([r["date"].isoformat(), r["type_label"], r["reference"], r["qty_in"] or "", r["qty_out"] or "",
                     float(r["rate"]) if r["rate"] is not None else "", float(r["value"]) if r["value"] is not None else "",
                     r["balance"]])
    rows.append([s["period"]["effective_end"].isoformat(), "Closing balance", "", s["totals"]["qty_in"],
                 s["totals"]["qty_out"], "", "", s["closing"]])
    data = build_xlsx(f"{s['design']['label']} statement",
                      ["Date", "Entry", "Bill / dealer / note", "In", "Out", "Rate", "Value", "Balance"],
                      rows, money_cols={5, 6})
    return f"item-statement-{_safe(s['design']['label']) or str(design_id)}-{_file_part(p)}.xlsx", data


# ---------------------------------------------------------------- customer
def customer_statement(db: Session, cid: int, p: period_service.Period) -> dict:
    c = contacts_service.get_customer(db, cid)
    bills = (db.query(Bill).filter(Bill.customer_id == c.id, Bill.is_void.is_(False),
                                   Bill.bill_date >= p.start, Bill.bill_date <= p.effective_end)
             .order_by(Bill.bill_date, Bill.id).all())
    pieces: dict[int, int] = {}
    if bills:
        for bid, q in (db.query(StockMovement.bill_id, func.sum(StockMovement.quantity))
                       .filter(StockMovement.bill_id.in_([b.id for b in bills]), StockMovement.is_void.is_(False))
                       .group_by(StockMovement.bill_id).all()):
            pieces[bid] = int(q or 0)
    rows = [{"id": b.id, "date": b.bill_date, "number": b.number, "pieces": pieces.get(b.id, 0),
             "taxable": money(b.taxable), "gst": money(b.gst_amount), "total": money(b.total),
             "payment_mode": b.payment_mode} for b in bills]
    lifetime = contacts_service.customer_out(c, contacts_service._customer_stats(db, [c.id]).get(c.id))
    return {
        "party": {"kind": "customer", "id": c.id, "name": c.name, "phone": c.phone,
                  "place": ", ".join(x for x in (c.city, c.state, c.country) if x) or None},
        "period": period_service.to_out(db, p),
        "rows": rows,
        "totals": {"bills": len(rows), "pieces": sum(r["pieces"] for r in rows),
                   "taxable": money(sum((r["taxable"] for r in rows), Decimal(0))),
                   "gst": money(sum((r["gst"] for r in rows), Decimal(0))),
                   "total": money(sum((r["total"] for r in rows), Decimal(0)))},
        "lifetime": {"bills": lifetime["bills"], "revenue": lifetime["revenue"], "last_on": lifetime["last_bill_on"]},
    }


# ---------------------------------------------------------------- dealer
def dealer_statement(db: Session, did: int, p: period_service.Period) -> dict:
    d = contacts_service.get_dealer(db, did)
    moves = (db.query(StockMovement).options(joinedload(StockMovement.design))
             .filter(StockMovement.dealer_id == d.id, StockMovement.is_void.is_(False),
                     StockMovement.type.in_(DEALER_TYPES),
                     StockMovement.occurred_on >= p.start, StockMovement.occurred_on <= p.effective_end)
             .order_by(StockMovement.occurred_on, StockMovement.id).all())
    rows = []
    for m in moves:
        sign = -1 if m.type == MovementType.SUPPLIER_RETURN else 1
        value = money((m.unit_price or 0) * m.quantity * sign) if m.unit_price is not None else None
        rows.append({"id": m.id, "date": m.occurred_on, "type": m.type.value, "type_label": TYPE_LABEL[m.type],
                     "design_id": m.design_id, "label": m.design.label if m.design else "",
                     "design_name": m.design.name if m.design else None, "quantity": m.quantity * sign,
                     "rate": money(m.unit_price) if m.unit_price is not None else None, "value": value})
    lifetime = contacts_service.dealer_out(d, contacts_service._dealer_stats(db, [d.id]).get(d.id))
    return {
        "party": {"kind": "dealer", "id": d.id, "name": d.name, "phone": d.phone, "gstin": d.gstin,
                  "place": ", ".join(x for x in (d.city, d.state, d.country) if x) or None},
        "period": period_service.to_out(db, p),
        "rows": rows,
        "totals": {"deliveries": sum(1 for r in rows if r["quantity"] > 0),
                   "pieces": sum(r["quantity"] for r in rows),
                   "amount": money(sum((r["value"] or Decimal(0) for r in rows), Decimal(0)))},
        "lifetime": {"deliveries": lifetime["purchases"], "amount": lifetime["amount"],
                     "last_on": lifetime["last_purchase_on"]},
    }


def party_statement(db: Session, kind: str, pid: int, p: period_service.Period) -> dict:
    return customer_statement(db, pid, p) if kind == "customer" else dealer_statement(db, pid, p)


def party_statement_xlsx(db: Session, kind: str, pid: int, p: period_service.Period) -> tuple[str, bytes]:
    s = party_statement(db, kind, pid, p)
    t = s["totals"]
    if kind == "customer":
        headers = ["Date", "Bill", "Pieces", "Before GST", "GST", "Total", "Paid by"]
        rows = [[r["date"].isoformat(), r["number"], r["pieces"], float(r["taxable"]), float(r["gst"]),
                 float(r["total"]), r["payment_mode"] or ""] for r in s["rows"]]
        rows.append(["Total", f"{t['bills']} bills", t["pieces"], float(t["taxable"]), float(t["gst"]),
                     float(t["total"]), ""])
        money_cols = {3, 4, 5}
    else:
        headers = ["Date", "Entry", "Label", "Design", "Pieces", "Rate", "Value"]
        rows = [[r["date"].isoformat(), r["type_label"], r["label"], r["design_name"] or "", r["quantity"],
                 float(r["rate"]) if r["rate"] is not None else "", float(r["value"]) if r["value"] is not None else ""]
                for r in s["rows"]]
        rows.append(["Total", f"{t['deliveries']} deliveries", "", "", t["pieces"], "", float(t["amount"])])
        money_cols = {5, 6}
    safe = _safe(s["party"]["name"]) or kind
    data = build_xlsx(f"{kind.title()} statement", headers, rows, money_cols=money_cols)
    return f"{kind}-statement-{safe}-{_file_part(p)}.xlsx", data
