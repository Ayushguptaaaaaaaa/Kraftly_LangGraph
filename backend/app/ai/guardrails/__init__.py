"""LLM guardrails: layered checks around every AI call.

    question ─► input_guard ─► pii.mask ─► agents (+ safety rules and a canary in every system prompt)
                 (no LLM)       (names → placeholders,   │  tool calls: arguments un-masked, results masked
                                 IDs removed)            ▼
    answer   ◄─ pii.unmask ◄─ grounding check ◄─ output_guard (prompt leak)

* input_guard  blocks prompt injection, questions about other shops and clearly off-topic requests, before any
               model call, with a polite fixed reply.
* pii          a per-request vault: real customer names never reach the model provider (or a tracing service);
               placeholders like "Customer C12" are swapped back in the final answer.
* grounding    every money and % figure in an AI answer must match a number in the data the agents saw; the
               rest are listed as "not verified" under the answer.
* output_guard a random canary in the system prompt and a shingle check catch answers that leak instructions.

Counters (`stats()`) show in the AI status; every block is logged.
"""
from __future__ import annotations

import logging
import threading
from collections import Counter

log = logging.getLogger("app.ai.guardrails")
_lock = threading.Lock()
_counts: Counter[str] = Counter()


def record(event: str, **details) -> None:
    """Count a guardrail event and log it (details must not contain the user's text or personal data)."""
    with _lock:
        _counts[event] += 1
    log.info("guardrail %s %s", event, details or "")


def stats() -> dict[str, int]:
    with _lock:
        return dict(_counts)


def reset_stats() -> None:
    with _lock:
        _counts.clear()
