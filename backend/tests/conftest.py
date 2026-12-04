from __future__ import annotations

import os
import uuid

os.environ["LLM_MOCK_MODE"] = "true"
os.environ["DEMO_CATALOGUE"] = ""          # sample data uses the small built-in designs (see test_demo.py)
os.environ["DEMO_SHOP_ENABLED"] = "false"  # whatever backend/.env says; test_demo.py switches it on

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.core import config as config_module  # noqa: E402

TABLES_TO_KEEP = {"alembic_version"}


def _test_database_url() -> str:
    """TEST_DATABASE_URL if set, else DATABASE_URL from backend/.env. Tests never touch your data:
    they run in a private schema (test_<random>) that is dropped at the end."""
    url = os.environ.get("TEST_DATABASE_URL") or config_module.Settings().DATABASE_URL
    if not url.startswith("postgresql"):
        pytest.exit("Tests need PostgreSQL: set TEST_DATABASE_URL=postgresql+psycopg://user:pass@host:port/db", 2)
    return url


@pytest.fixture(scope="session")
def pg_schema():
    """One private schema per test run, migrated once with Alembic (this also tests the migrations)."""
    from sqlalchemy import text

    from app.core import database

    url, schema = _test_database_url(), f"test_{uuid.uuid4().hex[:10]}"
    os.environ.update(DATABASE_URL=url, DATABASE_SCHEMA=schema, APP_ENV="test")
    config_module.get_settings.cache_clear()
    database.init_engine(url, schema)
    database.migrate()
    yield url, schema
    engine = database.init_engine(url, "")
    with engine.begin() as conn:
        conn.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
    engine.dispose()


def _empty_tables(engine) -> None:
    from sqlalchemy import text

    from app.core.database import Base

    names = ", ".join(f'"{t.name}"' for t in Base.metadata.sorted_tables if t.name not in TABLES_TO_KEEP)
    with engine.begin() as conn:
        conn.execute(text("SET LOCAL lock_timeout = '15s'"))   # fail fast if a test leaked an open session
        conn.execute(text(f"TRUNCATE {names} RESTART IDENTITY CASCADE"))


@pytest.fixture()
def client(pg_schema, tmp_path, monkeypatch):
    url, schema = pg_schema
    config_module.get_settings.cache_clear()
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setenv("DATABASE_SCHEMA", schema)
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("PHOTO_DIR", str(tmp_path / "photos"))
    monkeypatch.setenv("LLM_MOCK_MODE", "true")
    monkeypatch.setenv("RAG_DIR", "")          # in-memory vector store, offline embeddings
    monkeypatch.setenv("MCP_ALLOWED_HOSTS", "testserver")
    config_module.get_settings.cache_clear()

    from app.core import database
    from app.rag import knowledge_base

    engine = database.init_engine(url, schema)
    _empty_tables(engine)                      # every test starts with an empty database
    knowledge_base._KBS.clear()
    from app.main import create_app

    app = create_app()
    with TestClient(app) as c:
        yield c
    database.get_engine().dispose()
    config_module.get_settings.cache_clear()


def _login(client, username, role):
    r = client.post("/api/v1/auth/login", json={"username": username, "password": username, "role": role})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


@pytest.fixture()
def owner(client):
    return _login(client, "owner", "OWNER")


@pytest.fixture()
def admin(client):
    return _login(client, "admin", "ADMIN")


class Api:
    def __init__(self, client, headers):
        self.c, self.h = client, headers

    def get(self, url, **kw):
        return self.c.get("/api/v1" + url, headers=self.h, **kw)

    def post(self, url, json=None, **kw):
        return self.c.post("/api/v1" + url, json=json, headers=self.h, **kw)

    def patch(self, url, json=None):
        return self.c.patch("/api/v1" + url, json=json, headers=self.h)

    def put(self, url, json=None):
        return self.c.put("/api/v1" + url, json=json, headers=self.h)

    def delete(self, url):
        return self.c.delete("/api/v1" + url, headers=self.h)

    # factories
    def category(self, name="Earrings", **kw):
        r = self.post("/categories", {"name": name, "icon": kw.pop("icon", "earring"), **kw})
        assert r.status_code == 201, r.text
        return r.json()

    def designs(self, category_id, rows, **kw):
        r = self.post("/designs/bulk", {"category_id": category_id, "designs": rows, **kw})
        assert r.status_code == 201, r.text
        return r.json()["created"]

    def move(self, design_id, mtype, qty, **kw):
        return self.post("/stock/movements", {"design_id": design_id, "type": mtype, "quantity": qty, **kw})


@pytest.fixture()
def api(client, owner):
    return Api(client, owner)


@pytest.fixture()
def admin_api(client, admin):
    return Api(client, admin)


@pytest.fixture()
def platform(client):
    """The seeded first shop's owner, made a platform admin."""
    from app.core.database import system_session
    from app.models import User

    _login(client, "owner", "OWNER")              # first start has created the shop
    with system_session() as s:
        s.query(User).filter(User.username == "owner").one().is_platform_admin = True
        s.commit()
    return Api(client, _login(client, "owner", "OWNER"))
