"""Demo jewellery shop with 12 months of realistic history + reset.

The designs come from a catalogue file (DEMO_CATALOGUE, an Excel sheet in the import format) when there is one,
else from the built-in sample categories below. The history (purchases, sales with bills, returns) is simulated
with a fixed seed, so every demo shop filled on the same day looks the same.
"""
from __future__ import annotations

import logging
import math
import random
from datetime import date, timedelta
from decimal import Decimal
from functools import lru_cache
from pathlib import Path

from sqlalchemy.orm import Session

from app.core.clock import today as _today
from app.core.config import get_settings
from app.core.errors import AppError
from app.models import (
    Bill,
    Category,
    ChatMessage,
    ChatSession,
    Customer,
    Dealer,
    Design,
    InsightRun,
    Job,
    PurchasePlan,
    PurchasePlanItem,
    StockMovement,
    Subcategory,
    User,
)
from app.models.enums import Metal, MovementSource, MovementType, direction
from app.services import audit_service, billing_service, data_version_service
from app.services.serializers import shop_photo_prefix

log = logging.getLogger("kraftly.demo")

CATS = [
    # name, prefix, icon, subcategories, count, cost range, metal, purities, rate multiplier
    ("Necklaces", "NK", "necklace", ["Choker", "Long haar", "Mangalsutra"], 14, (60000, 400000), "GOLD", ["22K"], 0.55),
    ("Earrings", "ER", "earring", ["Studs", "Jhumkas", "Hoops"], 20, (15000, 80000), "GOLD", ["22K", "18K"], 1.2),
    ("Bangles", "BG", "bangle", ["Kada", "Thin bangles"], 14, (40000, 200000), "GOLD", ["22K"], 0.75),
    ("Bracelets", "BR", "bracelet", ["Chain bracelet", "Charm"], 12, (25000, 120000), "GOLD", ["18K", "22K"], 0.8),
    ("Anklets", "AN", "anklet", ["Silver payal", "Gold anklets"], 14, (1200, 4000), "SILVER", ["925"], 1.6),
    ("Rings", "RG", "ring", ["Ladies", "Gents", "Engagement"], 18, (8000, 60000), "GOLD", ["22K", "18K"], 1.3),
    ("Chains", "CH", "chain", ["Rope", "Box"], 12, (30000, 150000), "GOLD", ["22K"], 0.8),
    ("Pendants", "PD", "pendant", ["Religious", "Fashion"], 16, (6000, 45000), "GOLD", ["22K", "18K"], 1.1),
    ("Fashion jewellery", "FJ", "earring", ["AD sets", "Kundan", "Oxidised"], 16, (350, 2500), "IMITATION", [None], 2.6),
]
DEALERS = [  # name, city, state, gstin, what they supply
    ("Shree Ornaments", "Ahmedabad", "Gujarat", "24AAACS1234F1Z5", "GOLD"),
    ("Rajkot Karigars", "Rajkot", "Gujarat", "24AAJFR5678K1Z2", "GOLD"),
    ("Mumbai Gold House", "Mumbai", "Maharashtra", "27AABCM9012L1Z8", "GOLD"),
    ("Jaipur Crafts", "Jaipur", "Rajasthan", "08AADFJ3456M1Z1", "GOLD"),
    ("Silver Line Traders", "Agra", "Uttar Pradesh", "09AAKFS7788N1Z3", "SILVER"),
    ("AD Fashion Hub", "Mumbai", "Maharashtra", "27AAGFA4455P1Z9", "IMITATION"),
]
FIRST = ["Priya", "Anjali", "Rohit", "Neha", "Amit", "Kavita", "Suresh", "Pooja", "Vikram", "Sneha", "Rahul", "Meera",
         "Arjun", "Divya", "Karan", "Riya", "Sanjay", "Isha", "Manish", "Lakshmi", "Farah", "Harpreet", "Nisha", "Deepak"]
LAST = ["Sharma", "Patel", "Mehta", "Iyer", "Gupta", "Reddy", "Shah", "Nair", "Singh", "Joshi", "Kapoor", "Desai"]
PLACES = [  # city, state, country, weight
    ("Mumbai", "Maharashtra", "India", 9), ("Pune", "Maharashtra", "India", 5), ("Ahmedabad", "Gujarat", "India", 6),
    ("Surat", "Gujarat", "India", 4), ("Delhi", "Delhi", "India", 7), ("Jaipur", "Rajasthan", "India", 4),
    ("Bengaluru", "Karnataka", "India", 5), ("Chennai", "Tamil Nadu", "India", 4), ("Hyderabad", "Telangana", "India", 4),
    ("Kolkata", "West Bengal", "India", 3), ("Lucknow", "Uttar Pradesh", "India", 2),
    ("Dubai", "Dubai", "United Arab Emirates", 2), ("London", "England", "United Kingdom", 1),
    ("Singapore", "Singapore", "Singapore", 1), ("Edison", "New Jersey", "United States", 1),
]
PAYMENT = ["Cash", "UPI", "UPI", "Card", "Bank transfer"]
ADJ = ["Kundan", "Temple", "Antique", "Polki", "Floral", "Peacock", "Lakshmi", "Meenakari", "Filigree", "Rose",
       "Classic", "Twisted", "Leaf", "Mango", "Coin", "Bridal", "Royal", "Lotus", "Paisley", "Navratna"]
SINGULAR = {"Choker": "choker", "Long haar": "haar", "Mangalsutra": "mangalsutra", "Studs": "studs",
            "Jhumkas": "jhumka", "Hoops": "hoops", "Kada": "kada", "Thin bangles": "bangle pair",
            "Chain bracelet": "chain bracelet", "Charm": "charm bracelet", "Silver payal": "payal",
            "Gold anklets": "anklet", "Ladies": "ring", "Gents": "gents ring", "Engagement": "engagement ring",
            "Rope": "rope chain", "Box": "box chain", "Religious": "pendant", "Fashion": "pendant",
            "AD sets": "AD necklace set", "Kundan": "kundan earrings", "Oxidised": "oxidised jhumka"}


CATALOGUE_COLUMNS = ("category", "subcategory", "label", "name", "metal", "purity", "weight_g", "cost_price",
                     "selling_price", "min_stock", "opening_stock", "dealer", "dealer_city", "dealer_state")
METAL_DEMAND = {"IMITATION": 1.3, "SILVER": 1.0, "GOLD": 0.6, "PLATINUM": 0.4, "OTHER": 1.0}
CATEGORY_ICONS = {"necklace": "necklace", "earring": "earring", "bangle": "bangle", "bracelet": "bracelet",
                  "anklet": "anklet", "ring": "ring", "chain": "chain", "pendant": "pendant", "mangalsutra": "necklace"}


def catalogue_path() -> Path:
    p = Path(get_settings().DEMO_CATALOGUE)
    return p if p.is_absolute() else Path(__file__).resolve().parents[2] / p


@lru_cache(maxsize=2)
def _read_catalogue(path: str, mtime: float) -> tuple[dict, ...]:
    from openpyxl import load_workbook

    wb = load_workbook(path, read_only=True, data_only=True)
    ws = wb["Designs"] if "Designs" in wb.sheetnames else wb.worksheets[0]
    rows = ws.iter_rows(values_only=True)
    head = [str(h or "").strip().lower() for h in next(rows)]
    out = []
    for r in rows:
        row = dict(zip(head, r, strict=False))
        if row.get("label") and row.get("category") and row.get("selling_price"):
            out.append({k: row.get(k) for k in CATALOGUE_COLUMNS})
    return tuple(out)


def catalogue() -> list[dict] | None:
    """The demo catalogue's designs, or None (then the built-in sample designs are used)."""
    p = catalogue_path()
    if not p.is_file():
        return None
    try:
        rows = _read_catalogue(str(p), p.stat().st_mtime)
    except Exception:  # noqa: BLE001 - a broken file falls back to the sample designs
        log.exception("Could not read the demo catalogue %s", p)
        return None
    return list(rows) or None


def _icon(category: str) -> str:
    low = category.lower()
    return next((icon for key, icon in CATEGORY_ICONS.items() if key in low), "earring")


def _prefix(category: str, used: set[str]) -> str:
    letters = "".join(w[0] for w in category.replace("'", "").split() if w[:1].isalpha()).upper()
    base = (letters if len(letters) >= 2 else category.replace("'", "")[:2]).upper()[:4]
    p, n = base, 2
    while p in used:
        p, n = f"{base}{n}", n + 1
    used.add(p)
    return p


def _season(month: int, cat: str) -> float:
    if month in (10, 11):
        return 1.8
    if month in (12, 1, 2):
        return 1.4 if cat in ("Necklaces", "Bangles") else 1.15
    if month in (4, 5):
        return 1.3
    if month in (6, 7, 8):
        return 0.75
    return 1.0


def _poisson(rng: random.Random, lam: float) -> int:
    if lam <= 0:
        return 0
    l_, k, p = math.exp(-lam), 0, 1.0
    while True:
        p *= rng.random()
        if p <= l_:
            return k
        k += 1


def _round_price(v: float) -> Decimal:
    step = 100 if v >= 10000 else 10
    return Decimal(int(round(v / step) * step))


def load(db: Session, user: User, force: bool = False, use_catalogue: bool = True) -> dict:
    if db.query(Design.id).first() and not force:
        raise AppError("DATA_EXISTS", "Demo data can only be loaded into an empty shop.", 409)
    if force:
        _wipe(db)
    rng = random.Random(42)
    today = _today()
    start = today - timedelta(days=365)
    min_default = 3
    cat_rows = catalogue() if use_catalogue else None

    dealers: dict[str, list[Dealer]] = {}
    dealer_list = list(DEALERS)
    if cat_rows:
        seen = {}
        for r in cat_rows:
            name = str(r.get("dealer") or "Kraftly Wholesale").strip()
            seen.setdefault(name, (str(r.get("dealer_city") or ""), str(r.get("dealer_state") or "")))
        dealer_list = [(n, c, st, None, n) for n, (c, st) in seen.items()]   # keyed by the dealer's own name
    for name, city, state, gstin, metal in dealer_list:
        dl = Dealer(name=name, name_key=name.lower(), city=city, state=state, country="India", gstin=gstin,
                    phone=f"98{rng.randint(10000000, 99999999)}")
        db.add(dl)
        dealers.setdefault(metal, []).append(dl)
    customers: list[Customer] = []
    weights = [w for *_, w in PLACES]
    used_names = set()
    while len(customers) < (150 if cat_rows else 60):
        nm = f"{rng.choice(FIRST)} {rng.choice(LAST)}"
        if nm in used_names:
            continue
        used_names.add(nm)
        city, state, country, _w = rng.choices(PLACES, weights)[0]
        c = Customer(name=nm, name_key=nm.lower(), city=city, state=state, country=country,
                     phone=f"9{rng.randint(100000000, 999999999)}")
        db.add(c)
        customers.append(c)
    db.flush()
    loyal = customers[:12]  # a few regulars buy much more often

    designs: list[tuple[Design, dict]] = []
    n_categories = len(CATS)
    if cat_rows:
        n_categories = _catalogue_designs(db, rng, cat_rows, dealers, designs)
    for ci, (name, prefix, icon, subs, count, (lo, hi), metal, purities, mult) in enumerate(
            [] if cat_rows else CATS, start=1):
        c = Category(name=name, name_key=name.lower(), label_prefix=prefix, icon=icon, sort_order=ci)
        db.add(c)
        db.flush()
        sub_objs = []
        for si, sn in enumerate(subs, start=1):
            s = Subcategory(category_id=c.id, name=sn, name_key=sn.lower(), sort_order=si)
            db.add(s)
            sub_objs.append(s)
        db.flush()
        for i in range(count):
            sub = sub_objs[i % len(sub_objs)]
            cost = rng.uniform(lo, hi)
            cost = _round_price(cost)
            sell = _round_price(float(cost) * rng.uniform(1.15, 1.35))
            gold_rate = {"GOLD": 7200, "SILVER": 110}.get(metal)
            roll = rng.random()
            kind = "star" if roll < 0.18 else ("dud" if roll > 0.83 else "avg")
            rate = {"star": rng.uniform(5, 9), "avg": rng.uniform(1.2, 3.5), "dud": rng.uniform(0.2, 0.6)}[kind] * mult
            d = Design(category_id=c.id, subcategory_id=sub.id, label=f"{prefix}-{1001 + i}",
                       name=f"{rng.choice(ADJ)} {SINGULAR.get(sub.name, sub.name.lower())}",
                       metal=Metal(metal), purity=rng.choice(purities),
                       weight_g=Decimal(str(round(float(cost) / gold_rate, 2))) if gold_rate else None,
                       cost_price=cost, selling_price=sell,
                       supplier=rng.choice(dealers.get(metal, dealers["GOLD"])).name,
                       min_stock=min_default if kind != "star" else rng.choice([3, 4, 5]), custom_fields={})
            d.category = c
            db.add(d)
            designs.append((d, {"kind": kind, "rate": rate, "cat": name}))
    db.flush()

    stars = [x for x in designs if x[1]["kind"] == "star"]
    avgs = [x for x in designs if x[1]["kind"] == "avg"]
    for _d, meta in rng.sample(stars, min(8, len(stars))):
        meta["no_restock_after"] = today - timedelta(days=55)   # best-sellers that run out
    for _d, meta in rng.sample(avgs, min(14, len(avgs))):
        meta["no_restock_after"] = today - timedelta(days=35)   # will drift to low stock
    for _d, meta in designs:
        if meta["kind"] == "dud":
            meta["stop_selling"] = today - timedelta(days=rng.randint(110, 200))

    movements: list[StockMovement] = []
    dealer_by_name = {dl.name: dl for lst in dealers.values() for dl in lst}
    gst = Decimal("3")

    def add(d: Design, mtype: MovementType, qty: int, on: date, price: Decimal | None):
        m = StockMovement(design_id=d.id, type=mtype, quantity=qty, signed_qty=direction(mtype) * qty,
                          unit_price=price, occurred_on=on, source=MovementSource.DEMO, created_by=user.id)
        if mtype in (MovementType.PURCHASE, MovementType.OPENING):
            m.dealer_id = dealer_by_name[d.supplier].id
        if mtype == MovementType.SALE:
            r = rng.random()
            c = rng.choice(loyal) if r < 0.35 else (rng.choice(customers) if r < 0.8 else None)
            taxable = (price or Decimal(0)) * qty
            b = Bill(bill_date=on, customer_id=c.id if c else None, customer_name=c.name if c else "Walk-in customer",
                     customer_phone=c.phone if c else None, city=c.city if c else None, state=c.state if c else None,
                     country=c.country if c else None, subtotal=taxable, discount=0, taxable=taxable, gst_pct=gst,
                     gst_amount=(taxable * gst / 100).quantize(Decimal("0.01")), payment_mode=rng.choice(PAYMENT),
                     created_by=user.id)
            b.total = b.taxable + b.gst_amount
            m.bill = b
            m.list_price = price
        movements.append(m)

    for d, meta in designs:
        stock = meta.get("opening") or (rng.randint(6, 18) if meta["kind"] != "dud" else rng.randint(5, 10))
        cost = Decimal(d.cost_price)
        add(d, MovementType.OPENING, stock, start, cost)
        pending: list[tuple[date, int]] = []
        last_order = start - timedelta(days=30)
        for k in range(1, 366):
            day = start + timedelta(days=k)
            if day > today:
                break
            for arr in [p for p in pending if p[0] == day]:
                stock += arr[1]
                pending.remove(arr)
            if day.day == 1 and day.month % 3 == 0 and rng.random() < 0.6:
                cost = _round_price(float(cost) * rng.uniform(1.01, 1.05))
            stop = meta.get("stop_selling")
            lam = 0 if (stop and day >= stop) else meta["rate"] / 30 * _season(day.month, meta["cat"])
            want = _poisson(rng, lam)
            sold = min(want, stock)
            if sold:
                stock -= sold
                add(d, MovementType.SALE, sold, day, Decimal(d.selling_price))
            nra = meta.get("no_restock_after")
            can_restock = meta["kind"] != "dud" and (nra is None or day < nra)
            if can_restock and stock <= d.min_stock and not pending and (day - last_order).days > 10:
                qty = max(d.min_stock * 2, math.ceil(meta["rate"] * 2)) + rng.randint(0, 3)
                arrive = day + timedelta(days=rng.randint(3, 7))
                if arrive <= today:
                    add(d, MovementType.PURCHASE, qty, arrive, cost)
                    pending.append((arrive, qty))
                    last_order = day
            if sold and rng.random() < 0.015:
                ret_day = day + timedelta(days=rng.randint(2, 9))
                if ret_day <= today:
                    add(d, MovementType.CUSTOMER_RETURN, 1, ret_day, None)
                    pending.append((ret_day, 1))
        meta["final_stock"] = stock

    # guaranteed situations: a big sale, a cost jump, one design priced below cost
    candidates = [x for x in avgs if "no_restock_after" not in x[1]]
    if candidates:
        d, meta = candidates[0]
        big_day = today - timedelta(days=40)
        add(d, MovementType.PURCHASE, 15, big_day - timedelta(days=3), Decimal(d.cost_price))
        add(d, MovementType.SALE, 12, big_day, Decimal(d.selling_price))
    if len(candidates) > 1:
        d, meta = candidates[1]
        add(d, MovementType.PURCHASE, 4, today - timedelta(days=25), _round_price(float(d.cost_price) * 1.32))
    if len(candidates) > 2:
        d, meta = candidates[2]
        d.selling_price = _round_price(float(d.cost_price) * 0.92)

    # Number the bills before saving them, in date order (a stable sort keeps the order they were made within a
    # day), so the numbers go into the batched INSERT: no query or UPDATE per bill on a remote database.
    bills = sorted(dict.fromkeys(m.bill for m in movements if m.bill is not None), key=lambda b: b.bill_date)
    for b, number in zip(bills, billing_service.next_bill_numbers(db, [b.bill_date for b in bills]), strict=True):
        b.number = number
    db.add_all(movements)
    db.flush()
    audit_service.log(db, user, "DEMO_LOAD", "shop", None, after={"designs": len(designs), "movements": len(movements)})
    ev = data_version_service.bump(db, "shop", "demo_load")
    db.commit()
    data_version_service.publish(ev)
    return {"categories": n_categories, "designs": len(designs), "movements": len(movements)}


def _catalogue_designs(db: Session, rng: random.Random, rows: list[dict], dealers: dict[str, list[Dealer]],
                       designs: list[tuple[Design, dict]]) -> int:
    """Categories, subcategories and designs from the catalogue; each design gets a demand profile."""
    cats: dict[str, Category] = {}
    subs: dict[tuple[str, str], Subcategory] = {}
    prefixes: set[str] = set()
    labels: set[str] = set()
    for r in rows:
        cname = str(r["category"]).strip()
        if cname not in cats:
            c = Category(name=cname, name_key=cname.lower(), label_prefix=_prefix(cname, prefixes), icon=_icon(cname),
                         sort_order=len(cats) + 1)
            db.add(c)
            cats[cname] = c
        sname = str(r.get("subcategory") or "").strip()
        if sname and sname.lower() != cname.lower() and (cname, sname) not in subs:
            subs[(cname, sname)] = Subcategory(category=cats[cname], name=sname, name_key=sname.lower(),
                                               sort_order=sum(1 for k in subs if k[0] == cname) + 1)
            db.add(subs[(cname, sname)])
    db.flush()
    for r in rows:
        label = str(r["label"]).strip().upper()
        if label in labels:
            continue
        labels.add(label)
        cname, sname = str(r["category"]).strip(), str(r.get("subcategory") or "").strip()
        metal = str(r.get("metal") or "IMITATION").strip().upper()
        metal = metal if metal in Metal.__members__ else "OTHER"
        sell = Decimal(str(r["selling_price"]))
        cost = Decimal(str(r.get("cost_price") or round(float(sell) * 0.55)))
        roll = rng.random()
        kind = "star" if roll < 0.18 else ("dud" if roll > 0.83 else "avg")
        rate = {"star": rng.uniform(1.5, 3.0), "avg": rng.uniform(0.3, 0.9), "dud": rng.uniform(0.05, 0.2)}[kind]
        rate *= METAL_DEMAND.get(metal, 1.0)
        dealer = str(r.get("dealer") or "Kraftly Wholesale").strip()
        sub = subs.get((cname, sname))
        d = Design(category_id=cats[cname].id, subcategory_id=sub.id if sub else None, label=label,
                   name=str(r.get("name") or label).strip()[:120], metal=Metal(metal),
                   purity=(str(r["purity"]).strip() if r.get("purity") else None),
                   weight_g=Decimal(str(r["weight_g"])) if r.get("weight_g") else None,
                   cost_price=cost, selling_price=sell, supplier=dealer,
                   min_stock=int(r.get("min_stock") or 3), custom_fields={})
        d.category = cats[cname]
        db.add(d)
        opening = int(r.get("opening_stock") or 0) or None
        designs.append((d, {"kind": kind, "rate": rate, "cat": cname, "opening": opening}))
    db.flush()
    return len(cats)


def _wipe(db: Session) -> None:
    db.query(ChatMessage).delete()
    db.query(ChatSession).delete()
    db.query(PurchasePlanItem).delete()
    db.query(PurchasePlan).delete()
    db.query(InsightRun).delete()
    db.query(Job).delete()
    db.query(StockMovement).delete()
    db.query(Bill).delete()
    db.query(Customer).delete()
    db.query(Dealer).delete()
    db.query(Design).delete()
    db.query(Subcategory).delete()
    db.query(Category).delete()
    from app.core.storage import photos

    photos().delete_prefix(shop_photo_prefix())


def reset(db: Session, user: User) -> dict:
    _wipe(db)
    audit_service.log(db, user, "RESET", "shop", None)
    ev = data_version_service.bump(db, "shop", "reset")
    db.commit()
    data_version_service.publish(ev)
    return {"ok": True}
