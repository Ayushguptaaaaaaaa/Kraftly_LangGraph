"""Production foundations: migrations, health probes, request ids and production settings checks."""
from __future__ import annotations

import pytest
from pydantic import SecretStr

from app.core.config import Settings


def test_migrations_match_models(client):
    """`alembic revision --autogenerate` would produce nothing: every model change has a migration."""
    from alembic.autogenerate import compare_metadata
    from alembic.runtime.migration import MigrationContext

    from app.core.database import Base, current_revision, get_engine, head_revision, include_object

    assert current_revision() == head_revision()
    with get_engine().connect() as conn:
        opts = {"compare_type": True, "include_object": include_object}
        diff = compare_metadata(MigrationContext.configure(conn, opts=opts), Base.metadata)
    assert diff == []


def test_probes_and_request_id(client):
    r = client.get("/healthz")
    assert r.status_code == 200 and r.json() == {"status": "ok"}
    r = client.get("/readyz")
    assert r.status_code == 200 and r.json()["migrations"] == "current"
    r = client.get("/api/v1/health", headers={"X-Request-ID": "abc123"})
    assert r.headers["x-request-id"] == "abc123"
    assert len(client.get("/api/v1/health").headers["x-request-id"]) == 16


def test_secrets_are_masked():
    s = Settings(JWT_SECRET="super-secret-value", GEMINI_API_KEY="AIza-test", _env_file=None)
    assert "super-secret-value" not in repr(s) and "AIza-test" not in str(s.model_dump())
    assert s.api_key == "AIza-test"


SAFE = dict(
    APP_ENV="production", JWT_SECRET=SecretStr("x" * 40), SEED_OWNER_PASSWORD="Owner-pass-2026!",
    SEED_ADMIN_PASSWORD="Admin-pass-2026!", DATABASE_URL="postgresql+psycopg://app:pw@db.example.com/kraftly",
    CORS_ORIGINS=["https://kraftly.example.com"], LLM_MOCK_MODE=False, EMAIL_BACKEND="acs",
    EMAIL_FROM="DoNotReply@example.azurecomm.net", ACS_CONNECTION_STRING=SecretStr("endpoint=https://x/;accesskey=y"),
    APP_BASE_URL="https://kraftly.example.com", UPI_ID="kraftly@okbank", PHOTO_STORAGE="azure",
    SUPPORT_EMAIL="support@kraftly.example.com",
    AZURE_STORAGE_CONNECTION_STRING=SecretStr("DefaultEndpointsProtocol=https;AccountName=x;AccountKey=eA==;"),
    _env_file=None,
)


def test_production_settings_accepted_when_safe():
    assert Settings(**SAFE).production_problems() == []


@pytest.mark.parametrize("override, problem", [
    ({"JWT_SECRET": SecretStr("change-me")}, "JWT_SECRET"),
    ({"SEED_OWNER_PASSWORD": "owner"}, "SEED_OWNER_PASSWORD"),
    ({"DATABASE_URL": "postgresql+psycopg://kraftly:kraftly@localhost/kraftly"}, "DATABASE_URL"),
    ({"CORS_ORIGINS": ["http://localhost:5173"]}, "CORS_ORIGINS"),
    ({"LLM_MOCK_MODE": True}, "LLM_MOCK_MODE"),
    ({"EMAIL_BACKEND": "console"}, "EMAIL_BACKEND"),
    ({"ACS_CONNECTION_STRING": SecretStr("")}, "ACS_CONNECTION_STRING"),
    ({"APP_BASE_URL": "http://localhost:5173"}, "APP_BASE_URL"),
    ({"UPI_ID": ""}, "UPI_ID"),
    ({"PHOTO_STORAGE": "local"}, "PHOTO_STORAGE"),
    ({"SUPPORT_EMAIL": ""}, "SUPPORT_EMAIL"),
    ({"AZURE_STORAGE_CONNECTION_STRING": SecretStr("")}, "AZURE_STORAGE_CONNECTION_STRING"),
])
def test_production_settings_rejected(override, problem):
    """Each unsafe setting is named in the problems list."""
    problems = Settings(**{**SAFE, **override}).production_problems()
    assert any(problem in p for p in problems)


def test_development_has_no_production_checks():
    assert Settings(APP_ENV="development", _env_file=None).production_problems() == []


def test_api_docs_hidden_in_production(monkeypatch):
    from app.core import config
    from app.main import create_app

    for k, v in {"APP_ENV": "production", "API_DOCS_ENABLED": "true"}.items():
        monkeypatch.setenv(k, v)
    config.get_settings.cache_clear()
    try:
        paths = {getattr(r, "path", "") for r in create_app().routes}
        assert "/docs" not in paths and "/openapi.json" not in paths
    finally:
        config.get_settings.cache_clear()
