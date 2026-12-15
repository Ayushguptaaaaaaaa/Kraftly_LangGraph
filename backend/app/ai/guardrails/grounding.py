"""Grounded-number check: every money (₹) and percentage figure in an AI answer should come from the data the
agents were given (shop snapshot, facts pack, tool results) or from the question itself.

Figures are compared with the precision they are written in: "₹1.32 Cr" matches anything from ₹1.315 Cr to
₹1.325 Cr, "₹2,76,000" matches ₹2,75,500-₹2,76,500, "20%" matches 19.5-20.5. A figure the model worked out
itself (a sum, a difference) cannot be matched, so the check never blocks an answer: it lists the figures it
could not verify, and the app shows them under the answer ("check before acting").
"""
from __future__ import annotations

import json
import math
import re
from bisect import bisect_left
from dataclasses import dataclass, field
from typing import Any

UNITS = {"cr": 1e7, "crore": 1e7, "crores": 1e7, "l": 1e5, "lakh": 1e5, "lakhs": 1e5, "lac": 1e5, "lacs": 1e5,
         "k": 1e3, "thousand": 1e3}

MONEY = re.compile(
    r"(?:₹|rs\.?|inr)\s?(?P<num>\d[\d,]*(?:\.\d+)?)\s?(?P<unit>crores?|cr|lakhs?|lacs?|l|k|thousand)?\b"
    r"|(?P<num2>\d[\d,]*(?:\.\d+)?)\s?(?P<unit2>crores?|lakhs?|lacs?)\b", re.I)
PERCENT = re.compile(r"(?P<num>-?\d+(?:\.\d+)?)\s?(?:%|per\s?cent\b)", re.I)
NUMBER_IN_DATA = re.compile(r"-?\d+(?:\.\d+)?")


@dataclass(frozen=True)
class Figure:
    text: str
    value: float
    tolerance: float
    kind: str           # money / percent


@dataclass
class GroundingResult:
    checked: int = 0
    unverified: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {"checked": self.checked, "unverified": self.unverified}


def _precision(num: str) -> float:
    """Half a unit of the last written digit: '1.32' -> 0.005, '276000' -> 500, '20' -> 0.5."""
    plain = num.replace(",", "")
    if "." in plain:
        return 0.5 * 10 ** -len(plain.split(".")[1])
    zeros = len(plain) - len(plain.rstrip("0")) if plain.strip("0") else 0
    return 0.5 * 10 ** min(zeros, 6)


def figures(text: str) -> list[Figure]:
    out: list[Figure] = []
    for m in MONEY.finditer(text or ""):
        num, unit = (m.group("num"), m.group("unit")) if m.group("num") else (m.group("num2"), m.group("unit2"))
        scale = UNITS.get((unit or "").lower(), 1.0)
        value = float(num.replace(",", "")) * scale
        if value < 10:   # "₹5" style noise
            continue
        out.append(Figure(m.group(0).strip(), value, max(_precision(num) * scale, 0.51), "money"))
    for m in PERCENT.finditer(text or ""):
        num = m.group("num")
        decimals = len(num.split(".")[1]) if "." in num else 0
        out.append(Figure(m.group(0).strip(), float(num), 0.5 * 10 ** -decimals + 1e-9, "percent"))
    return out


def evidence_numbers(*sources: Any) -> list[float]:
    """Every number in the given data (dicts, lists, JSON strings, text), as a sorted list."""
    found: set[float] = set()

    def walk(x: Any) -> None:
        if isinstance(x, bool) or x is None:
            return
        if isinstance(x, int | float):
            if math.isfinite(x):
                found.add(float(x))
        elif hasattr(x, "quantize"):            # Decimal
            found.add(float(x))
        elif isinstance(x, dict):
            for v in x.values():
                walk(v)
        elif isinstance(x, list | tuple | set):
            for v in x:
                walk(v)
        elif isinstance(x, str):
            s = x.strip()
            if s[:1] in "{[":
                try:
                    walk(json.loads(s))
                    return
                except ValueError:
                    pass
            for f in figures(s):                 # "₹1.3 L" written in a summary
                found.add(f.value)
            for n in NUMBER_IN_DATA.findall(s.replace(",", "")):
                found.add(float(n))

    for src in sources:
        walk(src)
    return sorted(found)


def _near(sorted_values: list[float], target: float, tol: float) -> bool:
    i = bisect_left(sorted_values, target - tol)
    return i < len(sorted_values) and sorted_values[i] <= target + tol


def check(text: str, evidence: list[float]) -> GroundingResult:
    result = GroundingResult()
    seen: set[str] = set()
    for f in figures(text):
        result.checked += 1
        ok = _near(evidence, f.value, f.tolerance)
        if not ok and f.kind == "percent":
            # "down 48.8%" written, -48.8 stored; and 0.202 stored, "20.2%" written
            ok = any(_near(evidence, v, t) for v, t in ((-f.value, f.tolerance), (f.value / 100, f.tolerance / 100),
                                                       (-f.value / 100, f.tolerance / 100)))
        if not ok and f.kind == "money" and f.value < 0:
            ok = _near(evidence, -f.value, f.tolerance)
        if not ok and f.text not in seen:
            seen.add(f.text)
            result.unverified.append(f.text)
    return result
