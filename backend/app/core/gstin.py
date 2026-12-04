"""GSTIN (Indian GST registration number) checks: format, state code and check digit.

A GSTIN has 15 characters: 2-digit state code, the 10-character PAN, the entity number (1-9, A-Z), the letter Z,
and a check character. These checks catch typing mistakes; they do not prove the registration is active
(confirm that on the GST portal before accepting payment).
"""
from __future__ import annotations

import re

_CHARS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
_PATTERN = re.compile(r"^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]$")

STATES = {
    "01": "Jammu and Kashmir", "02": "Himachal Pradesh", "03": "Punjab", "04": "Chandigarh", "05": "Uttarakhand",
    "06": "Haryana", "07": "Delhi", "08": "Rajasthan", "09": "Uttar Pradesh", "10": "Bihar", "11": "Sikkim",
    "12": "Arunachal Pradesh", "13": "Nagaland", "14": "Manipur", "15": "Mizoram", "16": "Tripura",
    "17": "Meghalaya", "18": "Assam", "19": "West Bengal", "20": "Jharkhand", "21": "Odisha", "22": "Chhattisgarh",
    "23": "Madhya Pradesh", "24": "Gujarat", "25": "Daman and Diu",
    "26": "Dadra and Nagar Haveli and Daman and Diu", "27": "Maharashtra", "28": "Andhra Pradesh", "29": "Karnataka",
    "30": "Goa", "31": "Lakshadweep", "32": "Kerala", "33": "Tamil Nadu", "34": "Puducherry",
    "35": "Andaman and Nicobar Islands", "36": "Telangana", "37": "Andhra Pradesh", "38": "Ladakh",
    "97": "Other Territory", "99": "Centre Jurisdiction",
}


def normalize(value: str) -> str:
    return re.sub(r"[\s-]", "", value or "").upper()


def check_char(first14: str) -> str:
    total = 0
    for i, ch in enumerate(first14):
        product = _CHARS.index(ch) * (2 if i % 2 else 1)
        total += product // 36 + product % 36
    return _CHARS[(36 - total % 36) % 36]


def problem(value: str) -> str | None:
    """Why this GSTIN is not valid, or None when it is."""
    g = normalize(value)
    if len(g) != 15:
        return "A GSTIN has 15 characters."
    if not _PATTERN.match(g):
        return "This doesn't look like a GSTIN (e.g. 27AAPFU0939F1ZV)."
    if g[:2] not in STATES:
        return f"{g[:2]} is not an Indian state code."
    if check_char(g[:14]) != g[14]:
        return "The last character doesn't match. Please check the GSTIN for a typing mistake."
    return None


def state_of(value: str) -> str | None:
    return STATES.get(normalize(value)[:2])


def pan_of(value: str) -> str:
    return normalize(value)[2:12]
