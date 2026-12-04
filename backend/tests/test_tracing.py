"""LangSmith tracing (M6): off by default; when on, what would be sent carries no customer names or contact
details. Uses a real langsmith Client whose network calls are captured instead of sent."""
from __future__ import annotations

import json
import re

import pytest

from app.ai import tracing
from app.ai.guardrails import pii
from tests.test_guardrails import _ask, _customer_names, echo  # noqa: F401  (fixture)


def test_tracing_is_off_by_default():
    assert not tracing.enabled()
    with tracing.trace("chat", shop_id=1):
        from langchain_core.tracers.context import tracing_v2_callback_var

        assert tracing_v2_callback_var.get() is None


def test_redact_masks_names_and_contact_details():
    with pii.protect(names={7: "Ramesh Soni"}) as vault:
        out = tracing.redact({"q": "ramesh soni called from 98765 43210", "rows": [{"name": "Ramesh Soni"}]})
        assert vault.masked == 0                          # trace copies don't count as masked prompts
    assert out == {"q": "Customer C7 called from [phone removed]", "rows": [{"name": "Customer C7"}]}
    assert tracing.redact("mail a@b.co") == "mail [email removed]"


@pytest.fixture()
def captured(monkeypatch):
    from langsmith import Client

    from app.core.config import get_settings

    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    monkeypatch.setenv("LANGSMITH_API_KEY", "lsv2-test-not-a-real-key")
    get_settings.cache_clear()
    sent: list[dict] = []

    class Capturing(Client):        # the payloads after redaction, instead of an HTTP call
        def _create_run(self, run, **_):
            sent.append(run)

        def _update_run(self, run, **_):
            sent.append(run)

    client = Capturing(api_key="lsv2-test-not-a-real-key", api_url="http://127.0.0.1:9", auto_batch_tracing=False,
                       hide_inputs=tracing.redact, hide_outputs=tracing.redact)
    monkeypatch.setattr(tracing, "client", lambda: client)
    yield sent
    get_settings.cache_clear()


def test_chat_trace_carries_placeholders_only(api, echo, captured):  # noqa: F811
    from langchain_core.tracers.langchain import wait_for_all_tracers

    api.post("/admin/demo-data", {})
    names = _customer_names()
    sid = api.post("/chat/sessions", {}).json()["id"]
    m = _ask(api, sid, "Which customer from Rajasthan bought the most during November? Call me on 98765 43210")
    wait_for_all_tracers()
    assert captured, "nothing was traced"
    blob = json.dumps(captured, default=str)
    assert "Customer C" in blob
    assert not [n for n in names if re.search(rf"(?<!\w){re.escape(n)}(?!\w)", blob, re.I)]
    assert "98765" not in blob
    tags = {t for r in captured for t in (r.get("tags") or [])}
    assert {"chat", "shop-1"} <= tags
    assert re.search(r"Top buyer: (.+?), worth", m["content"]).group(1) in names     # the user still sees names
