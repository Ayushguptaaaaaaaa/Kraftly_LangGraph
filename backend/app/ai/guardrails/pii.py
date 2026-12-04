"""Personal data never reaches the model provider (or a tracing service): a per-request vault.

* Customer names (people) become placeholders like "Customer C12" in everything an agent reads: the question,
  the chat history, the shop snapshot / facts pack, retrieved knowledge and every MCP tool result. Tool arguments
  are turned back into real names before the tool runs, and the final answer is turned back before anyone sees it.
  Dealer names stay: they are businesses, and the purchasing advice needs them.
* Phone numbers, emails, PAN, Aadhaar and card numbers typed into a question are removed outright (the shop data
  sent to the model holds none of them).

The vault lives in a ContextVar, so it follows the request into LangGraph nodes, worker threads and the
in-process MCP server without being passed around.

    with pii.protect(db) as vault:      # loads the shop's customer names
        ... run agents ...
        answer = vault.unmask_model(answer)
"""
from __future__ import annotations

import json
import re
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, TypeVar

from pydantic import BaseModel

from app.ai.guardrails import record

T = TypeVar("T", bound=BaseModel)

PLACEHOLDER = re.compile(r"\bcustomer\s+c(\d+)\b", re.I)

# typed by users; each is replaced by a fixed tag (not reversible: the model never needs them)
SCRUB = [
    ("[email removed]", re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+")),
    ("[card number removed]", re.compile(r"(?<![\d.])(?:\d[ -]?){12,18}\d(?!\d|\.\d)")),     # checked with Luhn below
    ("[Aadhaar removed]", re.compile(r"(?<![\d.])[2-9]\d{3}[ -]?\d{4}[ -]?\d{4}(?!\d|\.\d)")),
    ("[phone removed]", re.compile(r"(?<![\w.+])(?:\+?91[ -]?|0)?[6-9]\d{4}[ -]?\d{5}(?!\d|\.\d)")),
    ("[PAN removed]", re.compile(r"(?<![0-9A-Za-z])[A-Za-z]{5}\d{4}[A-Za-z](?![0-9A-Za-z])")),
]

_current: ContextVar[Vault | None] = ContextVar("pii_vault", default=None)


def _luhn(digits: str) -> bool:
    nums = [int(c) for c in digits][::-1]
    total = sum(n if i % 2 == 0 else (n * 2 - 9 if n * 2 > 9 else n * 2) for i, n in enumerate(nums))
    return total % 10 == 0


def scrub(text: str, *, count: bool = True) -> str:
    """Remove contact details and ID numbers from free text a user typed (count=False: don't record it)."""
    if not text:
        return text
    found = 0
    for tag, pattern in SCRUB:
        def sub(m: re.Match, tag=tag) -> str:
            nonlocal found
            if tag.startswith("[card") and not _luhn(re.sub(r"\D", "", m.group(0))):
                return m.group(0)
            found += 1
            return tag
        text = pattern.sub(sub, text)
    if found and count:
        record("pii_scrubbed", items=found)
    return text


class Vault:
    """Reversible name <-> placeholder map for one request."""

    def __init__(self, names: dict[int, str]):
        self.to_token: dict[str, str] = {}
        self.to_name: dict[str, str] = {}
        for cid, name in names.items():
            clean = " ".join((name or "").split())
            if len(clean) < 3:
                continue
            token = f"Customer C{cid}"
            self.to_token.setdefault(clean.lower(), token)
            self.to_name[str(cid)] = clean
        keys = sorted(self.to_token, key=len, reverse=True)   # longest first: "Ramesh Soni Jr" before "Ramesh Soni"
        self._names = (re.compile(r"(?<!\w)(" + "|".join(re.escape(k) for k in keys) + r")(?!\w)", re.I)
                       if keys else None)
        self.masked = 0
        self.evidence: list[Any] = []     # data the agents saw (for the grounding check)

    # -------- masking (towards the model)
    def mask(self, text: str) -> str:
        if not text or self._names is None:
            return text

        def sub(m: re.Match) -> str:
            self.masked += 1
            return self.to_token[m.group(1).lower()]
        return self._names.sub(sub, text)

    def mask_obj(self, obj: Any) -> Any:
        if isinstance(obj, str):
            return self.mask(obj)
        if isinstance(obj, dict):
            return {k: self.mask_obj(v) for k, v in obj.items()}
        if isinstance(obj, list | tuple):
            return [self.mask_obj(v) for v in obj]
        return obj

    # -------- un-masking (towards the user, and tool arguments)
    def unmask(self, text: str) -> str:
        if not text or not self.to_name:
            return text
        return PLACEHOLDER.sub(lambda m: self.to_name.get(m.group(1), m.group(0)), text)

    def unmask_obj(self, obj: Any) -> Any:
        if isinstance(obj, str):
            return self.unmask(obj)
        if isinstance(obj, dict):
            return {k: self.unmask_obj(v) for k, v in obj.items()}
        if isinstance(obj, list | tuple):
            return [self.unmask_obj(v) for v in obj]
        return obj

    def unmask_model(self, model: T) -> T:
        return type(model).model_validate(self.unmask_obj(model.model_dump()))

    # -------- MCP tool boundary
    def tool_args(self, kwargs: dict) -> dict:
        return {k: self.unmask(v) if isinstance(v, str) else v for k, v in kwargs.items()}

    def tool_result(self, result_json: str) -> str:
        try:
            self.evidence.append(json.loads(result_json))
        except ValueError:
            self.evidence.append(result_json)
        return self.mask(result_json)


def current() -> Vault | None:
    return _current.get()


def customer_names(db) -> dict[int, str]:
    """The shop's customers (read inside the shop scope), id -> name."""
    from app.core.config import get_settings
    from app.models import Customer

    if not get_settings().GUARD_PII_MASKING:
        return {}
    return dict(db.query(Customer.id, Customer.name).all())


@contextmanager
def protect(*, names: dict[int, str]) -> Iterator[Vault]:
    """Activate a vault for this request (names from `customer_names`)."""
    vault = Vault(names)
    token = _current.set(vault)
    try:
        yield vault
    finally:
        _current.reset(token)
        if vault.masked:
            record("pii_masked", names=vault.masked)


def mask(text: str) -> str:
    v = current()
    return v.mask(text) if v else text


def mask_inputs(inputs: dict[str, Any]) -> dict[str, Any]:
    """Prompt inputs as an agent will see them (no-op without an active vault)."""
    v = current()
    return v.mask_obj(inputs) if v else inputs
