"""Checkout for a Kraftly plan through a payment gateway: UPI (QR or UPI ID), debit / credit card, net banking,
Razorpay and PayPal.

The flow is the one a gateway uses:
  1. create an order: the amount always comes from the database, never from the browser;
  2. the buyer picks a method and pays (in production the card / bank / wallet step happens on the gateway's own
     page, so Kraftly never sees a card number: this keeps it out of PCI-DSS scope);
  3. the gateway confirms; the plan is extended (subscription_service).

Gateways sit behind one small interface. `DemoGateway` serves the live demo: every step runs and is checked and
logged, and the last one is refused ("this is a demo"), so no money can move. A real gateway (Razorpay, PayPal)
is a new class with the same three methods plus its keys; real shops meanwhile pay by UPI / bank transfer and
send the UTR (subscription_service.submit_payment), which a platform admin approves.
"""
from __future__ import annotations

import re
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Protocol
from urllib.parse import quote, urlencode

import jwt

from app.core.config import get_settings
from app.core.errors import AppError
from app.core.tenant import require_shop_id
from app.models import Shop, User
from app.models.enums import BillingPeriod
from app.services import audit_service
from app.services.account_service import check_email
from app.services.subscription_service import _active_plan, plan_out, price

ORDER_MINUTES = 15
AUDIENCE = "kraftly-checkout"        # an order token can never pass for a sign-in token
DEMO_UPI_ID = "kraftly.demo@nopay"   # not a real UPI handle: a UPI app that scans the demo QR refuses it
UPI_ID_RE = re.compile(r"^[A-Za-z0-9.\-_]{2,256}@[A-Za-z][A-Za-z0-9]{1,63}$")
BANKS = {"SBIN": "State Bank of India", "HDFC": "HDFC Bank", "ICIC": "ICICI Bank", "UTIB": "Axis Bank",
         "KKBK": "Kotak Mahindra Bank", "PUNB": "Punjab National Bank", "BARB": "Bank of Baroda",
         "CNRB": "Canara Bank", "UBIN": "Union Bank of India", "YESB": "Yes Bank", "IDFB": "IDFC FIRST Bank",
         "INDB": "IndusInd Bank"}
CARD_BRANDS = {"VISA", "MASTERCARD", "RUPAY", "AMEX", "DINERS", "OTHER"}
METHODS = [
    {"code": "upi", "label": "UPI", "hint": "Scan a QR or enter your UPI ID"},
    {"code": "card", "label": "Debit / credit card", "hint": "Visa, Mastercard, RuPay, Amex"},
    {"code": "netbanking", "label": "Net banking", "hint": "All major Indian banks"},
    {"code": "razorpay", "label": "Razorpay", "hint": "Cards, UPI, wallets and EMI on Razorpay's secure page"},
    {"code": "paypal", "label": "PayPal", "hint": "Pay from a PayPal account or an international card"},
]
METHOD_CODES = {m["code"] for m in METHODS}


@dataclass
class Order:
    id: str
    shop_id: int
    plan_id: int
    period: str
    amount: Decimal
    email: str
    method: str
    expires_at: datetime


class Gateway(Protocol):
    code: str

    def available(self, shop: Shop) -> bool: ...
    def instructions(self, order: Order) -> dict: ...
    def confirm(self, order: Order, details: dict) -> dict: ...


class DemoGateway:
    """The live demo's gateway: same steps and checks as a real one; the final payment is always refused."""
    code = "demo"

    def available(self, shop: Shop) -> bool:
        return shop.is_demo

    def instructions(self, order: Order) -> dict:
        if order.method != "upi":
            return {"payee": "Kraftly (demo)"}
        import segno

        params = {"pa": DEMO_UPI_ID, "pn": "Kraftly Demo", "am": f"{order.amount:.2f}", "cu": "INR",
                  "tn": f"Kraftly demo order {order.id[-8:]}"}
        uri = "upi://pay?" + urlencode(params, quote_via=quote)
        return {"payee": "Kraftly (demo)", "upi_id": DEMO_UPI_ID, "upi_uri": uri,
                "qr_svg": segno.make(uri, error="m").svg_data_uri(scale=5, border=2, dark="#16140f")}

    def confirm(self, order: Order, details: dict) -> dict:
        raise AppError("DEMO_PAYMENT", "Payment cannot be done because this is a demo. No money was taken.", 402,
                       {"order_id": order.id, "method": order.method, "amount": str(order.amount)})


GATEWAYS: list[Gateway] = [DemoGateway()]


def _gateway(shop: Shop) -> Gateway | None:
    return next((g for g in GATEWAYS if g.available(shop)), None)


def methods(db) -> dict:
    """The payment methods this shop can use for checkout (empty = pay by UPI / bank transfer and send the UTR)."""
    shop = db.get(Shop, require_shop_id())
    gw = _gateway(shop)
    return {"gateway": gw.code if gw else None, "methods": METHODS if gw else [], "banks": BANKS if gw else {},
            "demo": shop.is_demo}


# ---------------------------------------------------------------- orders (signed, short-lived, stateless)
def _sign(o: Order) -> str:
    s = get_settings()
    claims = {"aud": AUDIENCE, "oid": o.id, "shop": o.shop_id, "plan": o.plan_id, "period": o.period,
              "amount": str(o.amount), "email": o.email, "method": o.method, "exp": o.expires_at}
    return jwt.encode(claims, s.JWT_SECRET.get_secret_value(), algorithm=s.JWT_ALGORITHM)


def _read(token: str) -> Order:
    s = get_settings()
    try:
        c = jwt.decode(token, s.JWT_SECRET.get_secret_value(), algorithms=[s.JWT_ALGORITHM], audience=AUDIENCE)
    except jwt.ExpiredSignatureError as e:
        raise AppError("ORDER_EXPIRED", "This payment took too long and has expired. Please start again.", 410) from e
    except jwt.PyJWTError as e:
        raise AppError("ORDER_INVALID", "This payment could not be found. Please start again.", 400) from e
    if c["shop"] != require_shop_id():
        raise AppError("ORDER_INVALID", "This payment could not be found. Please start again.", 400)
    return Order(c["oid"], c["shop"], c["plan"], c["period"], Decimal(c["amount"]), c["email"], c["method"],
                 datetime.fromtimestamp(c["exp"], UTC))


def create_order(db, user: User, plan_id: int, period: BillingPeriod, email: str, method: str) -> dict:
    shop = db.get(Shop, require_shop_id())
    gw = _gateway(shop)
    if not gw:
        raise AppError("CHECKOUT_UNAVAILABLE", "Online payment isn't connected yet. Pay by UPI or bank transfer "
                       "and send the reference number instead.", 409)
    if method not in METHOD_CODES:
        raise AppError("VALIDATION_ERROR", "Choose a payment method.", 422, {"fields": {"method": "Choose one."}})
    plan = _active_plan(db, plan_id)
    amount = price(plan, period)
    if amount <= 0:
        raise AppError("VALIDATION_ERROR", "This plan is free; there is nothing to pay.", 422)
    order = Order(f"order_{secrets.token_hex(8)}", shop.id, plan.id, period.value, amount,
                  check_email(email), method, datetime.now(UTC) + timedelta(minutes=ORDER_MINUTES))
    audit_service.log(db, user, "CHECKOUT_STARTED", "payment", None,
                      after={"order": order.id, "plan": plan.code, "period": order.period, "amount": str(amount),
                             "method": method, "gateway": gw.code})
    db.commit()
    return {"order_id": _sign(order), "reference": order.id, "plan": plan_out(plan), "period": order.period,
            "amount": amount, "email": order.email, "method": method, "expires_at": order.expires_at,
            "gateway": gw.code, "instructions": gw.instructions(order)}


def _check_details(method: str, d: dict) -> dict:
    """Check what the buyer entered for the method. Only safe facts are kept: never a full card number or CVV."""
    def bad(field: str, msg: str) -> AppError:
        return AppError("VALIDATION_ERROR", msg, 422, {"fields": {field: msg}})

    if method == "upi":
        how = d.get("upi_mode") or "qr"
        if how == "id":
            vpa = (d.get("upi_id") or "").strip()
            if not UPI_ID_RE.match(vpa):
                raise bad("upi_id", "Enter a UPI ID like name@okhdfcbank.")
            return {"upi_mode": "id", "upi_handle": vpa.split("@")[1].lower()}
        return {"upi_mode": "qr"}
    if method == "card":
        brand = (d.get("card_brand") or "").upper()
        last4 = str(d.get("card_last4") or "")
        kind = (d.get("card_type") or "").lower()
        if brand not in CARD_BRANDS or not re.fullmatch(r"\d{4}", last4) or kind not in ("debit", "credit"):
            raise bad("card", "Check the card details.")
        return {"card_brand": brand, "card_last4": last4, "card_type": kind}
    if method == "netbanking":
        bank = (d.get("bank") or "").upper()
        if bank not in BANKS:
            raise bad("bank", "Choose your bank.")
        return {"bank": bank}
    return {}


def confirm(db, user: User, order_token: str, details: dict) -> dict:
    order = _read(order_token)
    shop = db.get(Shop, order.shop_id)
    gw = _gateway(shop)
    if not gw:
        raise AppError("CHECKOUT_UNAVAILABLE", "Online payment isn't connected yet.", 409)
    safe = _check_details(order.method, details or {})
    audit_service.log(db, user, "CHECKOUT_PAY", "payment", None,
                      after={"order": order.id, "method": order.method, "amount": str(order.amount),
                             "gateway": gw.code, **safe})
    db.commit()                          # the attempt is on record whatever the gateway answers
    return gw.confirm(order, safe)
