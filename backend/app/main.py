from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.core.config import export_ai_env, get_settings
from app.core.database import SessionLocal, get_engine, migrate
from app.core.errors import install_error_handlers
from app.core.events import bus
from app.core.logging import RequestContextMiddleware, setup_logging
from app.core.security_headers import SecurityHeadersMiddleware
from app.core.tenant import TenantMiddleware, system_scope

settings = get_settings()
export_ai_env(settings)
setup_logging(settings.LOG_LEVEL, settings.LOG_FORMAT)
log = logging.getLogger("kraftly")


def check_settings() -> None:
    """Refuse to start in production with laptop defaults (weak secrets, mock AI, localhost CORS)."""
    problems = get_settings().production_problems()
    if problems:
        raise RuntimeError("Unsafe production settings:\n  - " + "\n  - ".join(problems))


def startup_tasks() -> None:
    from app.services import shop_service

    check_settings()
    if get_settings().PHOTO_STORAGE == "local":
        get_settings().photo_dir.mkdir(parents=True, exist_ok=True)
    get_engine()
    if get_settings().DB_MIGRATE_ON_START:
        migrate()
    with SessionLocal() as db:
        shop_service.startup(db)
    warn_if_rls_bypassed()


def warn_if_rls_bypassed() -> None:
    """Row-level security does nothing for superusers or roles with BYPASSRLS: say so loudly."""
    from sqlalchemy import text

    with get_engine().connect() as conn:
        row = conn.execute(text("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user")).first()
    if row and (row[0] or row[1]):
        log.warning("The database role bypasses row-level security (superuser or BYPASSRLS): shop isolation relies "
                    "on the application filter only. Connect with a role without these rights.")


def warm_up_knowledge() -> None:
    """Build the RAG index in the background (embeds the knowledge base once; persisted in data/rag)."""
    import threading

    from app.rag import warm_up

    def run() -> None:
        with system_scope():          # indexes recent reports of every shop (each tagged with its shop)
            warm_up()

    threading.Thread(target=run, daemon=True, name="rag-warm-up").start()


@asynccontextmanager
async def lifespan(_: FastAPI):
    bus.bind_loop(asyncio.get_running_loop())
    startup_tasks()
    warm_up_knowledge()
    log.info("Kraftly %s started (env=%s)", get_settings().APP_VERSION, get_settings().APP_ENV)
    if get_settings().MCP_HTTP_ENABLED:
        from app.mcp_server.http import get_manager, reset_manager

        reset_manager()
        async with get_manager().run():   # MCP Streamable HTTP sessions live as long as the app
            yield
    else:
        yield


def create_app() -> FastAPI:
    from app.core import ratelimit

    settings = get_settings()
    ratelimit.reset()
    docs = settings.API_DOCS_ENABLED and not settings.is_production
    app = FastAPI(
        title=settings.APP_NAME, version=settings.APP_VERSION, lifespan=lifespan,
        docs_url="/docs" if docs else None, redoc_url=None, openapi_url="/openapi.json" if docs else None,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.CORS_ORIGINS,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["X-Request-ID"],
        allow_credentials=False,
    )
    app.add_middleware(TenantMiddleware)          # the shop of the signed-in user, for the whole request
    app.add_middleware(SecurityHeadersMiddleware)
    app.add_middleware(RequestContextMiddleware)
    install_error_handlers(app)

    from app.api.router import api_router
    from app.api.routes.health import probes

    app.include_router(probes)                     # /healthz and /readyz for the container platform
    app.include_router(api_router, prefix="/api/v1")
    if settings.MCP_HTTP_ENABLED:
        from starlette.routing import Route

        from app.mcp_server.http import McpEndpoint

        # MCP server for external clients (Claude Desktop, VS Code, MCP Inspector): POST/GET/DELETE /mcp
        app.router.routes.append(Route("/mcp", endpoint=McpEndpoint(), methods=["GET", "POST", "DELETE"]))
    if settings.PHOTO_STORAGE == "local":           # Azure photos are served by Blob Storage (SAS links)
        from app.api.routes.media import media

        settings.photo_dir.mkdir(parents=True, exist_ok=True)
        app.include_router(media)
    return app


app = create_app()
