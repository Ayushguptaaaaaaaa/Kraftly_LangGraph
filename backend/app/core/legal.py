"""The legal pages' version and the business details they show (frontend/src/pages/legal/).

Bump LEGAL_VERSION whenever the Terms, Privacy Policy or Refund Policy text changes: every sign-up records the
version the owner agreed to (users.terms_version).
"""
from __future__ import annotations

from app.core.config import get_settings

LEGAL_VERSION = "2026-12-04"


def details() -> dict:
    s = get_settings()
    return {"version": LEGAL_VERSION, "business_name": s.BILLING_SELLER_NAME, "address": s.BILLING_SELLER_ADDRESS,
            "gstin": s.BILLING_SELLER_GSTIN or None, "support_email": s.SUPPORT_EMAIL or None,
            "grievance_officer": s.GRIEVANCE_OFFICER or None, "jurisdiction": s.LEGAL_JURISDICTION or None,
            "trial_days": s.TRIAL_DAYS, "grace_days": s.GRACE_DAYS}
