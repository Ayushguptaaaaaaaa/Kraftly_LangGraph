"""Ops readiness (M7): security headers, photo storage with signed links, the LangGraph checkpointer, the daily
task (plan reminders) and the terms acceptance on sign-up."""
from __future__ import annotations

import pytest


# ---------------------------------------------------------------- security headers
def test_api_responses_carry_security_headers(client, owner):
    r = client.get("/api/v1/auth/me", headers=owner)
    h = r.headers
    assert h["x-content-type-options"] == "nosniff" and h["x-frame-options"] == "DENY"
    assert h["referrer-policy"] == "no-referrer" and "frame-ancestors 'none'" in h["content-security-policy"]
    assert h["cache-control"] == "no-store"                      # private data is never cached
    assert "strict-transport-security" not in h                  # HSTS only in production
    assert "x-request-id" in h
    assert client.get("/healthz").headers["x-frame-options"] == "DENY"


# ---------------------------------------------------------------- photos
PNG = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4"
       b"\x89\x00\x00\x00\rIDATx\x9cc\xf8\x0f\x00\x00\x01\x01\x00\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82")


def _design(api) -> int:
    from tests.test_tenancy import _stock

    return _stock(api)[1]["id"]


def test_photos_need_a_valid_unexpired_signature(client, api):
    from urllib.parse import parse_qs, urlparse

    did = _design(api)
    r = api.c.post(f"/api/v1/designs/{did}/photo", headers=api.h, files={"file": ("p.png", PNG, "image/png")})
    url = r.json()["photo_url"]
    assert url.startswith("/media/photos/shop_1/") and "&s=" in url
    ok = client.get(url)
    assert ok.status_code == 200 and ok.content == PNG and ok.headers["content-type"] == "image/png"
    parsed = urlparse(url)
    q = parse_qs(parsed.query)
    assert client.get(parsed.path).status_code == 404                                    # no signature
    assert client.get(f"{parsed.path}?e={q['e'][0]}&s={'0' * 32}").status_code == 404     # forged
    assert client.get(f"{parsed.path}?e=1000&s={q['s'][0]}").status_code == 404           # other expiry
    assert client.get("/media/photos/../../.env?e=9999999999&s=x").status_code == 404     # no path tricks
    api.c.delete(f"/api/v1/designs/{did}/photo", headers=api.h)
    assert client.get(url).status_code == 404                                             # file removed


def test_photo_links_are_stable_within_the_hour(monkeypatch):
    from app.core import storage

    t = 1_800_000_000          # a whole hour
    assert storage.link_expiry(t + 10) == storage.link_expiry(t + 3500)
    assert storage.link_expiry(t + 3500) - (t + 3500) >= 60 * 60
    assert storage.verify("k", storage.link_expiry(), storage.sign("k", storage.link_expiry()))
    assert not storage.verify("k", 1000, storage.sign("k", 1000))                          # expired


def test_azure_store_uploads_and_signs_read_only_links(monkeypatch):
    """The Azure code path against a stand-in container client (no network)."""
    from urllib.parse import parse_qs, urlparse

    from app.core.storage import AzureBlobStore

    store = AzureBlobStore("DefaultEndpointsProtocol=https;AccountName=kraftlytest;AccountKey=a2V5;"
                           "EndpointSuffix=core.windows.net", "photos")
    calls = []

    class Container:
        url = "https://kraftlytest.blob.core.windows.net/photos"

        def upload_blob(self, name, data, overwrite, content_settings):
            calls.append(("put", name, content_settings.content_type))

        def delete_blob(self, name):
            calls.append(("delete", name))

        def list_blobs(self, name_starts_with):
            return [type("B", (), {"name": f"{name_starts_with}a.png"})()]

    store.container = Container()
    store.put("shop_1/a.png", PNG, "image/png")
    store.delete_prefix("shop_1")
    assert calls == [("put", "shop_1/a.png", "image/png"), ("delete", "shop_1/a.png")]
    url = urlparse(store.url("shop_1/a.png"))
    q = parse_qs(url.query)
    assert url.netloc == "kraftlytest.blob.core.windows.net" and url.path == "/photos/shop_1/a.png"
    assert q["sp"] == ["r"] and q["spr"] == ["https"] and "sig" in q and "se" in q          # read-only, https, expiring


# ---------------------------------------------------------------- durable insights runs (checkpointer)
class Crash(BaseException):
    """Stands in for the container being stopped mid-run (not an Exception: nothing catches it)."""


CRASH = {"on": True}


def test_interrupted_insights_run_resumes_from_its_last_step(api, monkeypatch):
    from app.ai.graphs import checkpoints
    from app.ai.llm import model_manager
    from app.core.database import SessionLocal
    from app.core.tenant import shop_scope
    from app.models import InsightRun, Job
    from app.services import insights_service, job_service
    from tests.test_langgraph_agents import ScriptedChat

    CRASH["on"] = True
    fake = ScriptedChat()
    fake.log = []
    model_manager.set_test_llm(fake)
    real_step = job_service.update_step

    def update_step(job_id, key, status, *a, **k):
        if CRASH["on"] and key == "report" and status == "RUNNING":
            raise Crash()                                    # the report writer is about to start
        return real_step(job_id, key, status, *a, **k)

    monkeypatch.setattr(job_service, "update_step", update_step)
    queued = []
    monkeypatch.setattr(job_service, "run_in_background", lambda target, *a, name=None: queued.append((target, a)))
    try:
        api.post("/admin/demo-data", {})
        started = api.post("/insights/runs", {}).json()
        target, args = queued.pop()
        with shop_scope(1), pytest.raises(Crash):
            target(*args)                                   # dies while the report writer works
        assert checkpoints.pending(started["run_id"])        # every step before it is saved
        analysts_before = sum("Inventory Analyst" in e["agent"] for e in fake.log)

        CRASH["on"] = False                         # "the server starts again"
        with SessionLocal() as db:
            resumed = insights_service.resume_interrupted(db)
        assert resumed == {started["job_id"]}
        target, args = queued.pop()
        with shop_scope(1):
            target(*args)
    finally:
        model_manager.set_test_llm(None)
    with shop_scope(1), SessionLocal() as db:
        run = db.get(InsightRun, started["run_id"])
        assert run.status.value == "COMPLETE" and run.report               # every step by the AI, none by fallback
        assert db.get(Job, started["job_id"]).status.value == "SUCCEEDED"
    assert sum("Inventory Analyst" in e["agent"] for e in fake.log) == analysts_before   # not run twice
    assert not checkpoints.pending(started["run_id"])        # checkpoints deleted once saved


def test_startup_fails_runs_with_nothing_to_resume(api):
    from app.core.database import SessionLocal
    from app.core.tenant import shop_scope
    from app.models import InsightRun
    from app.services import shop_service

    api.post("/admin/demo-data", {})
    from app.services import job_service

    started = {}
    real = job_service.run_in_background
    job_service.run_in_background = lambda *a, **k: None    # the run never starts (no checkpoint saved)
    try:
        started = api.post("/insights/runs", {}).json()
    finally:
        job_service.run_in_background = real
    with SessionLocal() as db:
        shop_service.startup(db)
    with shop_scope(1), SessionLocal() as db:
        assert db.get(InsightRun, started["run_id"]).status.value == "FAILED"


def test_startup_skips_a_shop_deleted_meanwhile(client, monkeypatch):
    """Another replica's demo upkeep can delete a demo shop between listing and seeding: start-up must go on."""
    from app.core.database import SessionLocal
    from app.services import shop_service

    real = shop_service.all_shop_ids
    monkeypatch.setattr(shop_service, "all_shop_ids", lambda db: [*real(db), 999_999])   # a shop already gone
    with SessionLocal() as db:
        shop_service.startup(db)          # used to raise IntegrityError (fk_settings_shop_id_shops)


# ---------------------------------------------------------------- daily task: plan reminders
@pytest.mark.parametrize(("status", "days_left", "kind"), [
    ("TRIAL", 10, None), ("TRIAL", 7, "ends_7d"), ("ACTIVE", 5, "ends_7d"), ("ACTIVE", 3, "ends_3d"),
    ("TRIAL", 0, "ends_1d"), ("GRACE", -1, "grace"), ("EXPIRED", -5, "expired"), ("EXPIRED", -90, None),
    ("FREE", None, None),
])
def test_which_reminder_is_due(status, days_left, kind):
    from app.tasks import notice_for

    assert notice_for(status, days_left) == kind


def test_daily_task_sends_each_reminder_once(client, monkeypatch):
    from datetime import timedelta

    from app import tasks
    from app.core import email as mailer
    from app.core.clock import now_utc
    from tests.test_billing import new_shop, set_shop, shop_id_of

    owner = new_shop(client)
    sid = shop_id_of(owner)
    mailer.outbox.clear()
    set_shop(sid, trial_ends_at=now_utc() + timedelta(days=2))
    assert tasks.send_plan_reminders(dry_run=True) == {"ends_3d": 1} and not mailer.outbox
    assert tasks.send_plan_reminders() == {"ends_3d": 1}
    assert tasks.send_plan_reminders() == {}                           # already told about this period
    sent = [m for m in mailer.outbox if m.to == "owner1@example.com"]
    assert len(sent) == 1 and "ends in 3 days" in sent[0].subject and "/app/billing" in sent[0].text

    set_shop(sid, trial_ends_at=now_utc() - timedelta(days=1))         # grace days
    assert tasks.send_plan_reminders() == {"grace": 1}
    set_shop(sid, trial_ends_at=now_utc() - timedelta(days=10))        # read-only
    assert tasks.send_plan_reminders() == {"expired": 1}
    assert "read-only" in mailer.outbox[-1].subject

    summary = tasks.daily()
    assert summary.errors == [] and summary.reminders == {}


def test_daily_task_command_line(client, monkeypatch):
    from app import tasks

    assert tasks.main(["daily", "--dry-run"]) == 0


# ---------------------------------------------------------------- legal pages, terms on sign-up
def test_signup_records_the_terms_version(client, monkeypatch):
    from app.core.database import system_session
    from app.core.legal import LEGAL_VERSION
    from app.models import User
    from tests.test_accounts import signup_body

    monkeypatch.setenv("SUPPORT_EMAIL", "help@kraftly.test")
    from app.core.config import get_settings

    get_settings.cache_clear()
    legal = client.get("/api/v1/auth/legal").json()
    assert legal["version"] == LEGAL_VERSION and legal["support_email"] == "help@kraftly.test"
    assert client.post("/api/v1/auth/signup", json=signup_body(7)).status_code == 201
    with system_session() as s:
        u = s.query(User).filter(User.email == "owner7@example.com").one()
        assert u.terms_version == LEGAL_VERSION and u.terms_accepted_at is not None
