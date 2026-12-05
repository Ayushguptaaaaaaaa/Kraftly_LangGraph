"""Subscriptions: plans, the free trial, plan limits, and manual UPI / net-banking payments.

A shop's state, worked out from its row (never stored, so it can't go stale):
- TRIAL    until trial_ends_at (TRIAL_PLAN limits)
- ACTIVE   until paid_until (its plan's limits)
- GRACE    GRACE_DAYS after the paid period or trial ends: everything still works, a banner asks to pay
- EXPIRED  after that: read-only (view and export; no new entries, no AI) until a payment is approved
- FREE     demo shop, or BILLING_ENABLED=false: no expiry

Payments: the owner pays by UPI (QR / UPI ID) or bank transfer and submits the reference (UTR). A platform admin
checks it in the bank app and approves it (the paid period starts when the current one ends) or rejects it.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from urllib.parse import quote, urlencode

from dateutil.relativedelta import relativedelta
from sqlalchemy import func, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core import email as mailer
from app.core.clock import now_utc, today, tz
from app.core.config import get_settings
from app.core.database import system_session
from app.core.errors import AppError
from app.core.tenant import require_shop_id
from app.models import AuthToken, ChatMessage, InsightRun, Payment, Plan, Shop, User
from app.models.enums import BillingPeriod, ChatRole, PaymentMethod, PaymentStatus, Role, TokenPurpose
from app.services import audit_service

DEFAULT_PLANS = [
    {"code": "basic", "name": "Basic", "description": "For a single counter: stock, bills, reports and AI help.",
     "price_monthly": Decimal(299), "price_yearly": Decimal(2990), "max_staff": 2, "ai_reports_per_month": 10,
     "ai_chats_per_day": 50, "sort_order": 1},
    {"code": "pro", "name": "Pro", "description": "For busy shops: more staff and much more AI.",
     "price_monthly": Decimal(599), "price_yearly": Decimal(5990), "max_staff": 10, "ai_reports_per_month": 60,
     "ai_chats_per_day": 300, "sort_order": 2},
]
UNLIMITED = 1_000_000
REFERENCE_RE = re.compile(r"^[A-Z0-9]{6,40}$")
WRITE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
ALWAYS_ALLOWED_PREFIXES = ("/api/v1/auth/", "/api/v1/billing/", "/api/v1/platform/")  # sign-in, paying, admin


# ---------------------------------------------------------------- plans
def ensure_plans(db: Session) -> None:
    """Startup: add the starting plans when there are none (prices and limits are then edited in the app)."""
    if db.query(Plan.id).first():
        return
    for p in DEFAULT_PLANS:
        db.add(Plan(**p, is_active=True))
    db.commit()


def plan_out(p: Plan) -> dict:
    return {"id": p.id, "code": p.code, "name": p.name, "description": p.description,
            "price_monthly": p.price_monthly, "price_yearly": p.price_yearly, "max_staff": p.max_staff,
            "ai_reports_per_month": p.ai_reports_per_month, "ai_chats_per_day": p.ai_chats_per_day,
            "is_active": p.is_active, "sort_order": p.sort_order}


def plans(db: Session, include_inactive: bool = False) -> list[dict]:
    q = db.query(Plan)
    if not include_inactive:
        q = q.filter(Plan.is_active.is_(True))
    return [plan_out(p) for p in q.order_by(Plan.sort_order, Plan.id).all()]


def _plan_by_code(db: Session, code: str) -> Plan | None:
    return db.query(Plan).filter(Plan.code == code).first()


def update_plan(db: Session, admin: User, plan_id: int, patch: dict) -> dict:
    plan = db.get(Plan, plan_id)
    if not plan:
        raise AppError("NOT_FOUND", "Plan not found.", 404)
    before = plan_out(plan)
    for key in ("name", "description", "price_monthly", "price_yearly", "max_staff", "ai_reports_per_month",
                "ai_chats_per_day", "is_active", "sort_order"):
        if patch.get(key) is not None:
            setattr(plan, key, patch[key])
    audit_service.log(db, admin, "PLAN_UPDATE", "plan", plan.id, before=before, after=plan_out(plan))
    db.commit()
    return plan_out(plan)


# ---------------------------------------------------------------- state
@dataclass
class State:
    status: str                 # TRIAL / ACTIVE / GRACE / EXPIRED / FREE
    plan: Plan | None           # the plan whose limits apply now
    ends_on: date | None        # last day of the trial / paid period
    days_left: int | None       # days until ends_on (negative once it has passed)

    @property
    def read_only(self) -> bool:
        return self.status == "EXPIRED"

    def limit(self, name: str) -> int:
        if self.status == "FREE" and self.plan is None:
            return UNLIMITED
        return getattr(self.plan, name) if self.plan else 0


def state(db: Session, shop: Shop) -> State:
    s = get_settings()
    if shop.is_demo:
        return State("FREE", _plan_by_code(db, "basic"), None, None)   # demo visitors get Basic limits
    if not s.BILLING_ENABLED:
        return State("FREE", None, None, None)
    now_day = today()
    paid_plan = db.get(Plan, shop.plan_id) if shop.plan_id else None
    trial_end = shop.trial_ends_at.astimezone(tz()).date() if shop.trial_ends_at else None   # the shop's day, not UTC's
    if shop.paid_until and shop.paid_until >= now_day:
        return State("ACTIVE", paid_plan, shop.paid_until, (shop.paid_until - now_day).days)
    if trial_end and trial_end >= now_day:
        return State("TRIAL", _plan_by_code(db, s.TRIAL_PLAN) or paid_plan, trial_end, (trial_end - now_day).days)
    ends = [d for d in (shop.paid_until, trial_end) if d]
    ended = max(ends) if ends else None
    plan = paid_plan or _plan_by_code(db, "basic")
    if ended and (now_day - ended).days <= s.GRACE_DAYS:
        return State("GRACE", plan, ended, (ended - now_day).days)
    return State("EXPIRED", plan, ended, (ended - now_day).days if ended else None)


def current_state(db: Session) -> tuple[Shop, State]:
    shop = db.get(Shop, require_shop_id())
    return shop, state(db, shop)


def start_trial(shop: Shop) -> None:
    shop.trial_ends_at = now_utc() + timedelta(days=get_settings().TRIAL_DAYS)


def check_write_allowed(db: Session, shop: Shop, method: str, path: str) -> None:
    """Called for every signed-in request: an expired shop can read and export, but not change anything."""
    if method not in WRITE_METHODS or path.startswith(ALWAYS_ALLOWED_PREFIXES):
        return
    if state(db, shop).read_only:
        raise AppError("SUBSCRIPTION_EXPIRED", "Your Kraftly plan has ended. You can still view and export your "
                       "data. Renew in Plan & billing to add bills and stock again.", 402)


# ---------------------------------------------------------------- limits
def _month_start(d: date) -> date:
    return d.replace(day=1)


def _local_midnight_utc(d: date) -> datetime:
    return datetime.combine(d, datetime.min.time(), tzinfo=tz()).astimezone(UTC)


def usage(db: Session) -> dict:
    start_today = _local_midnight_utc(today())
    start_month = _local_midnight_utc(_month_start(today()))
    staff = db.query(func.count(User.id)).filter(User.role == Role.ADMIN, User.is_active.is_(True)).scalar() or 0
    invites = (db.query(func.count(AuthToken.id)).filter(AuthToken.purpose == TokenPurpose.INVITE,
                                                         AuthToken.used_at.is_(None),
                                                         AuthToken.expires_at > now_utc()).scalar() or 0)
    reports = db.query(func.count(InsightRun.id)).filter(InsightRun.created_at >= start_month).scalar() or 0
    chats = (db.query(func.count(ChatMessage.id))
             .filter(ChatMessage.role == ChatRole.ASSISTANT, ChatMessage.created_at >= start_today,
                     ChatMessage.payload["ai"].astext == "true").scalar() or 0)
    return {"staff": staff, "pending_invites": invites, "ai_reports_this_month": reports, "ai_chats_today": chats}


def _limit_error(what: str, plan: Plan | None, allowed: int) -> AppError:
    name = plan.name if plan else "current"
    return AppError("PLAN_LIMIT", f"Your {name} plan allows {allowed} {what}. Upgrade in Plan & billing for more.",
                    402, {"limit": allowed})


def check_staff_limit(db: Session) -> None:
    _, st = current_state(db)
    u = usage(db)
    allowed = st.limit("max_staff")
    if u["staff"] + u["pending_invites"] >= allowed:
        raise _limit_error("staff (including invites waiting)", st.plan, allowed)


def check_report_limit(db: Session) -> None:
    _, st = current_state(db)
    allowed = st.limit("ai_reports_per_month")
    if usage(db)["ai_reports_this_month"] >= allowed:
        raise _limit_error("AI insight reports a month", st.plan, allowed)


def ai_chat_allowed(db: Session) -> bool:
    """Over the daily AI chat allowance the assistant still answers, from exact shop data without the AI."""
    shop, st = current_state(db)
    allowed = st.limit("ai_chats_per_day")
    if shop.is_demo:            # visitors share the AI quota (Gemini's free tier): a smaller allowance per demo shop
        allowed = min(allowed, get_settings().DEMO_AI_CHATS_PER_DAY)
    return usage(db)["ai_chats_today"] < allowed


# ---------------------------------------------------------------- billing page
def overview(db: Session) -> dict:
    shop, st = current_state(db)
    pending = (db.query(Payment).filter(Payment.status == PaymentStatus.PENDING)
               .order_by(Payment.created_at.desc()).first())
    current_plan = db.get(Plan, shop.plan_id) if shop.plan_id else None
    return {
        "status": st.status, "read_only": st.read_only, "ends_on": st.ends_on, "days_left": st.days_left,
        "grace_days": get_settings().GRACE_DAYS,
        "plan": plan_out(current_plan) if current_plan else None,
        "limits_plan": plan_out(st.plan) if st.plan else None,
        "usage": usage(db), "plans": plans(db),
        "pending_payment": payment_out(db, pending) if pending else None,
        "payments": [payment_out(db, p) for p in db.query(Payment).order_by(Payment.created_at.desc()).limit(24)],
        "can_pay": bool(get_settings().UPI_ID or get_settings().BANK_ACCOUNT_NUMBER),
    }


def payment_out(db: Session, p: Payment) -> dict:
    plan = db.get(Plan, p.plan_id)
    return {"id": p.id, "plan": {"id": plan.id, "name": plan.name}, "period": p.period.value, "amount": p.amount,
            "method": p.method.value, "reference": p.reference, "paid_on": p.paid_on, "status": p.status.value,
            "review_note": p.review_note, "receipt_number": p.receipt_number, "period_start": p.period_start,
            "period_end": p.period_end, "created_at": p.created_at, "reviewed_at": p.reviewed_at}


def price(plan: Plan, period: BillingPeriod) -> Decimal:
    return plan.price_yearly if period == BillingPeriod.YEARLY else plan.price_monthly


def _active_plan(db: Session, plan_id: int) -> Plan:
    plan = db.get(Plan, plan_id)
    if not plan or not plan.is_active:
        raise AppError("NOT_FOUND", "This plan is not available.", 404)
    return plan


def pay_info(db: Session, plan_id: int, period: BillingPeriod) -> dict:
    """How to pay for a plan: amount, UPI link + QR code, bank details. The amount always comes from the database."""
    import segno

    s = get_settings()
    plan = _active_plan(db, plan_id)
    shop = db.get(Shop, require_shop_id())
    amount = price(plan, period)
    note = f"Kraftly {plan.name} {period.value.lower()} shop {shop.id}"
    upi_uri = qr = None
    if s.UPI_ID:
        params = {"pa": s.UPI_ID, "pn": s.UPI_PAYEE_NAME, "am": f"{amount:.2f}", "cu": "INR", "tn": note}
        upi_uri = "upi://pay?" + urlencode(params, quote_via=quote)
        qr = segno.make(upi_uri, error="m").svg_data_uri(scale=5, border=2, dark="#16140f")
    bank = None
    if s.BANK_ACCOUNT_NUMBER:
        bank = {"account_name": s.BANK_ACCOUNT_NAME, "account_number": s.BANK_ACCOUNT_NUMBER, "ifsc": s.BANK_IFSC,
                "bank_name": s.BANK_NAME}
    return {"plan": plan_out(plan), "period": period.value, "amount": amount, "note": note, "upi_id": s.UPI_ID or None,
            "payee_name": s.UPI_PAYEE_NAME, "upi_uri": upi_uri, "qr_svg": qr, "bank": bank}


def normalize_reference(value: str) -> str:
    return re.sub(r"[\s-]", "", value or "").upper()


def submit_payment(db: Session, owner: User, plan_id: int, period: BillingPeriod, method: PaymentMethod,
                   reference: str, paid_on: date) -> dict:
    plan = _active_plan(db, plan_id)
    ref = normalize_reference(reference)
    if not REFERENCE_RE.match(ref):
        raise AppError("VALIDATION_ERROR", "Enter the transaction reference from your payment app or bank "
                       "(UPI: the 12-digit UTR / UPI Ref No.).", 422,
                       {"fields": {"reference": "6 to 40 letters or digits"}})
    if method == PaymentMethod.UPI and not re.fullmatch(r"[0-9]{12}", ref):
        raise AppError("VALIDATION_ERROR", "A UPI reference (UTR) has 12 digits. You'll find it in your UPI app "
                       "under the payment's details.", 422, {"fields": {"reference": "12 digits"}})
    if paid_on > today() or paid_on < today() - timedelta(days=30):
        raise AppError("VALIDATION_ERROR", "Enter the date you paid (within the last 30 days).", 422,
                       {"fields": {"paid_on": "Within the last 30 days"}})
    if db.query(Payment.id).filter(Payment.status == PaymentStatus.PENDING).first():
        raise AppError("PAYMENT_PENDING", "We're still checking your last payment. You can send another once it's "
                       "approved or rejected.", 409)
    payment = Payment(plan_id=plan.id, period=period, amount=price(plan, period), method=method, reference=ref,
                      paid_on=paid_on, status=PaymentStatus.PENDING, submitted_by=owner.id)
    db.add(payment)
    try:
        db.flush()
    except IntegrityError as e:
        db.rollback()
        raise AppError("REFERENCE_USED", "This payment reference was already used for a Kraftly payment. Please "
                       "check it.", 409, {"fields": {"reference": "Already used"}}) from e
    audit_service.log(db, owner, "PAYMENT_SUBMIT", "payment", payment.id,
                      after={"plan": plan.code, "period": period.value, "amount": str(payment.amount)})
    db.commit()
    shop = db.get(Shop, require_shop_id())
    _tell_platform_admins(shop, plan, payment)
    return payment_out(db, payment)


def _tell_platform_admins(shop: Shop, plan: Plan, payment: Payment) -> None:
    with system_session() as s:
        emails = [e for (e,) in s.query(User.email).filter(User.is_platform_admin.is_(True), User.email.isnot(None),
                                                           User.is_active.is_(True)).all()]
    if not emails:
        return
    base = get_settings().APP_BASE_URL.rstrip("/")
    lines = [f"{shop.name} ({shop.gstin or 'no GSTIN'}) sent a payment to check.",
             f"Plan: {plan.name}, {payment.period.value.lower()} · Amount: ₹{payment.amount:,.2f}",
             f"Method: {payment.method.value} · Reference: {payment.reference} · Paid on: {payment.paid_on:%d %b %Y}",
             "Find the reference in your bank / UPI app, then approve or reject it."]
    body, page = mailer.render("Payment to check", lines, ("Open Platform", f"{base}/app/platform"))
    for e in emails:
        mailer.send(e, f"Kraftly payment to check: {shop.name}", body, page)


# ---------------------------------------------------------------- platform admin
def pending_payments() -> list[dict]:
    with system_session() as s:
        rows = (s.query(Payment, Shop, Plan).join(Shop, Shop.id == Payment.shop_id).join(Plan, Plan.id == Payment.plan_id)
                .order_by(Payment.status != PaymentStatus.PENDING, Payment.created_at.desc()).limit(200).all())
        return [{**payment_out(s, p), "shop": {"id": sh.id, "name": sh.name, "gstin": sh.gstin, "city": sh.city}}
                for p, sh, _ in rows]


def _period_end(start: date, period: BillingPeriod) -> date:
    return start + (relativedelta(years=1) if period == BillingPeriod.YEARLY else relativedelta(months=1)) \
        - timedelta(days=1)


def review_payment(db: Session, admin: User, payment_id: int, approve: bool, note: str | None) -> dict:
    with system_session() as s:
        p = s.get(Payment, payment_id)
        if not p:
            raise AppError("NOT_FOUND", "Payment not found.", 404)
        if p.status != PaymentStatus.PENDING:
            raise AppError("ALREADY_REVIEWED", "This payment was already reviewed.", 409)
        shop = s.get(Shop, p.shop_id)
        plan = s.get(Plan, p.plan_id)
        p.reviewed_by, p.reviewed_at = admin.id, now_utc()
        p.review_note = (note or "").strip()[:300] or None
        if approve:
            day = today()
            trial_end = shop.trial_ends_at.astimezone(tz()).date() if shop.trial_ends_at else None   # the shop's day, not UTC's
            after = [d + timedelta(days=1) for d in (shop.paid_until, trial_end) if d and d >= day]
            start = max([day, *after])              # paying early never loses trial or paid days
            p.status = PaymentStatus.APPROVED
            p.period_start, p.period_end = start, _period_end(start, p.period)
            n = s.execute(text("SELECT nextval('receipt_number_seq')")).scalar()
            p.receipt_number = f"KRF-{day.year}-{n:05d}"
            shop.plan_id, shop.paid_until = plan.id, p.period_end
        else:
            if not p.review_note:
                raise AppError("VALIDATION_ERROR", "Say why the payment is rejected (the shop sees this).", 422,
                               {"fields": {"note": "Required"}})
            p.status = PaymentStatus.REJECTED
        s.commit()
        out = payment_out(s, p)
        shop_id = shop.id
        owner = (s.query(User).filter(User.shop_id == shop.id, User.role == Role.OWNER, User.email.isnot(None))
                 .order_by(User.id).first())
        owner_email, owner_name, shop_name = (owner.email, owner.display_name, shop.name) if owner else (None, "", "")
    audit_service.log(db, admin, "PAYMENT_APPROVE" if approve else "PAYMENT_REJECT", "payment", payment_id,
                      after={"shop_id": shop_id, "receipt": out["receipt_number"]})
    db.commit()
    if owner_email:
        _tell_owner(owner_email, owner_name, shop_name, out, approve)
    return out


def _tell_owner(email: str, name: str, shop_name: str, p: dict, approved: bool) -> None:
    base = get_settings().APP_BASE_URL.rstrip("/")
    if approved:
        lines = [f"Namaste {name},", f"Thank you! Your payment of ₹{p['amount']:,.2f} for Kraftly {p['plan']['name']} "
                 f"is confirmed for {shop_name}.",
                 f"Your plan runs from {p['period_start']:%d %b %Y} to {p['period_end']:%d %b %Y}.",
                 f"Receipt number: {p['receipt_number']}. You can download the receipt in Plan & billing."]
        subject = f"Payment received: Kraftly {p['plan']['name']}"
    else:
        lines = [f"Namaste {name},", f"We couldn't confirm your payment (reference {p['reference']}).",
                 f"Reason: {p['review_note']}", "Please check the reference and send it again in Plan & billing, "
                 "or reply to this email."]
        subject = "We couldn't confirm your Kraftly payment"
    text_body, page = mailer.render(subject, lines, ("Open Plan & billing", f"{base}/app/billing"))
    mailer.send(email, subject, text_body, page)


def set_subscription(db: Session, admin: User, shop_id: int, plan_id: int | None, paid_until: date | None,
                     trial_days: int | None) -> dict:
    """Platform admin: give a shop a plan until a date (e.g. a pilot customer), or extend its trial."""
    with system_session() as s:
        shop = s.get(Shop, shop_id)
        if not shop:
            raise AppError("NOT_FOUND", "Shop not found.", 404)
        before = {"plan_id": shop.plan_id, "paid_until": str(shop.paid_until), "trial": str(shop.trial_ends_at)}
        if plan_id is not None:
            if not s.get(Plan, plan_id):
                raise AppError("NOT_FOUND", "Plan not found.", 404)
            shop.plan_id = plan_id
        if paid_until is not None:
            shop.paid_until = paid_until
        if trial_days:
            shop.trial_ends_at = now_utc() + timedelta(days=trial_days)
        s.commit()
        st = state(s, shop)
        after = {"plan_id": shop.plan_id, "paid_until": str(shop.paid_until), "trial": str(shop.trial_ends_at)}
    audit_service.log(db, admin, "SUBSCRIPTION_SET", "shop", shop_id, before=before, after=after)
    db.commit()
    return {"id": shop_id, "status": st.status, "ends_on": st.ends_on}


def subscription_summary(s: Session, shop: Shop) -> dict:
    st = state(s, shop)
    plan = s.get(Plan, shop.plan_id) if shop.plan_id else None
    return {"status": st.status, "ends_on": st.ends_on, "plan": plan.name if plan else None}


# ---------------------------------------------------------------- receipt
def receipt_pdf(db: Session, payment_id: int) -> tuple[str, bytes]:
    from fpdf import FPDF

    p = db.get(Payment, payment_id)
    if not p or p.status != PaymentStatus.APPROVED:
        raise AppError("NOT_FOUND", "Receipt not found.", 404)
    shop = db.get(Shop, p.shop_id)
    plan = db.get(Plan, p.plan_id)
    s = get_settings()
    pdf = FPDF(format="A4", unit="mm")
    pdf.set_auto_page_break(True, 15)
    pdf.add_page()
    pdf.set_font("Helvetica", "B", 20)
    pdf.set_text_color(168, 132, 31)
    pdf.cell(0, 10, _latin(s.BILLING_SELLER_NAME), new_x="LMARGIN", new_y="NEXT")
    pdf.set_text_color(40, 40, 40)
    pdf.set_font("Helvetica", "", 9)
    for line in (s.BILLING_SELLER_ADDRESS, f"GSTIN: {s.BILLING_SELLER_GSTIN}" if s.BILLING_SELLER_GSTIN else ""):
        if line:
            pdf.multi_cell(0, 5, _latin(line), new_x="LMARGIN", new_y="NEXT")
    pdf.ln(4)
    pdf.set_font("Helvetica", "B", 14)
    pdf.cell(0, 8, "Payment receipt", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "", 10)
    pdf.cell(0, 6, _latin(f"Receipt no. {p.receipt_number}    Date: {p.reviewed_at:%d %b %Y}"),
             new_x="LMARGIN", new_y="NEXT")
    pdf.ln(4)
    pdf.set_font("Helvetica", "B", 10)
    pdf.cell(0, 6, "Received from", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "", 10)
    place = ", ".join(x for x in (shop.address, shop.city, shop.state, shop.pincode) if x)
    for line in (shop.name, place, f"GSTIN: {shop.gstin}" if shop.gstin else ""):
        if line:
            pdf.multi_cell(0, 5, _latin(line), new_x="LMARGIN", new_y="NEXT")
    pdf.ln(4)
    rows = [("Subscription", f"Kraftly {plan.name} ({p.period.value.lower()})"),
            ("Period", f"{p.period_start:%d %b %Y} to {p.period_end:%d %b %Y}"),
            ("Paid by", f"{p.method.value} on {p.paid_on:%d %b %Y}"), ("Reference", p.reference),
            ("Amount received", f"Rs. {p.amount:,.2f}")]
    for k, v in rows:
        pdf.set_font("Helvetica", "B", 10)
        pdf.cell(50, 8, k, border="B")
        pdf.set_font("Helvetica", "", 10)
        pdf.cell(0, 8, _latin(v), border="B", new_x="LMARGIN", new_y="NEXT")
    pdf.ln(8)
    pdf.set_font("Helvetica", "I", 8)
    pdf.set_text_color(110, 110, 110)
    pdf.multi_cell(0, 4, "This is a receipt for a subscription payment. It is not a tax invoice.",
                   new_x="LMARGIN", new_y="NEXT")
    return f"Kraftly-receipt-{p.receipt_number}.pdf", bytes(pdf.output())


def _latin(value: str) -> str:
    """The built-in PDF fonts are Latin-1 only."""
    return (value or "").replace("₹", "Rs. ").encode("latin-1", "replace").decode("latin-1")

