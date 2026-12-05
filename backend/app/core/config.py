from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

from pydantic import SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[2]


def _split_csv(v):
    if isinstance(v, str):
        return [p.strip() for p in v.split(",") if p.strip()]
    return v


WEAK_SECRETS = {"", "change-me", "changeme", "secret", "owner", "admin", "password", "kraftly"}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=str(BACKEND_DIR / ".env"), extra="ignore", env_file_encoding="utf-8")

    APP_NAME: str = "Kraftly"
    APP_VERSION: str = "0.1.0"
    APP_ENV: Literal["development", "test", "production"] = "development"
    LOG_LEVEL: str = "INFO"
    LOG_FORMAT: Literal["text", "json"] = "text"   # json in the cloud (one JSON object per line)
    API_DOCS_ENABLED: bool = True                  # /docs and /openapi.json (always off in production)
    API_HOST: str = "127.0.0.1"
    API_PORT: int = 8000
    CORS_ORIGINS: Annotated[list[str], NoDecode] = ["http://localhost:5173"]

    SHOP_NAME: str = "Demo Jewellers"
    OWNER_NAME: str = "Shop Owner"
    CURRENCY: str = "INR"
    TIMEZONE: str = "Asia/Kolkata"

    JWT_SECRET: SecretStr = SecretStr("change-me")
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 720
    SEED_OWNER_USERNAME: str = "owner"
    SEED_OWNER_PASSWORD: str = "owner"
    SEED_ADMIN_USERNAME: str = "admin"
    SEED_ADMIN_PASSWORD: str = "admin"

    SEED_DEFAULT_SHOP: bool = True       # first start creates SHOP_NAME with the SEED_* logins (off in the cloud)

    # --- accounts: self-serve sign-up, email links, demo shop
    APP_BASE_URL: str = "http://localhost:5173"   # the web app's address, used in email links
    SIGNUP_ENABLED: bool = True
    DEMO_SHOP_ENABLED: bool = False      # "Try the live demo": every visitor gets a private, ready-filled demo shop
    DEMO_SANDBOX_HOURS: int = 24         # a visitor's demo shop is deleted this long after they open it
    DEMO_POOL_SIZE: int = 1              # demo shops kept filled and ready, so the demo opens at once
    DEMO_MAX_SHOPS: int = 15             # at most this many demo shops at a time (protects the database)
    DEMO_CATALOGUE: str = "demo/catalogue.xlsx"   # designs for the demo shop (relative to backend/); the
                                         # built-in sample designs are used when the file is missing
    DEMO_AI_REPORT: bool = True          # each demo shop gets an AI insights report when it is filled
    DEMO_AI_CHATS_PER_DAY: int = 15      # AI-written chat answers per demo shop a day (then exact answers without AI)
    EMAIL_BACKEND: Literal["console", "acs"] = "console"   # console = print emails to the log (development)
    EMAIL_FROM: str = ""                 # ACS sender, e.g. DoNotReply@<your-domain>.azurecomm.net
    ACS_CONNECTION_STRING: SecretStr = SecretStr("")      # Azure Communication Services
    EMAIL_TOKEN_HOURS: int = 48          # email verification and staff invite links
    RESET_TOKEN_MINUTES: int = 60        # password reset links
    AUTH_RATE_LIMIT_PER_MINUTE: int = 10  # login / sign-up / reset attempts per client address

    # --- subscriptions: plans, free trial, manual UPI / net-banking payments approved by a platform admin
    BILLING_ENABLED: bool = True         # false = every shop is free and unlimited (a private installation)
    TRIAL_DAYS: int = 14
    TRIAL_PLAN: str = "pro"              # the plan whose limits apply during the trial
    GRACE_DAYS: int = 3                  # after the paid period ends, days before the shop turns read-only
    UPI_ID: str = ""                     # where subscription payments go, e.g. yourname@okhdfcbank
    UPI_PAYEE_NAME: str = "Kraftly"
    BANK_ACCOUNT_NAME: str = ""          # optional, for net banking / NEFT
    BANK_ACCOUNT_NUMBER: str = ""
    BANK_IFSC: str = ""
    BANK_NAME: str = ""
    BILLING_SELLER_NAME: str = "Kraftly"     # on payment receipts
    BILLING_SELLER_ADDRESS: str = ""
    BILLING_SELLER_GSTIN: str = ""       # only if you are GST-registered (receipts are not tax invoices)
    # --- legal pages (Terms, Privacy, Refunds): who runs Kraftly and how to reach them
    SUPPORT_EMAIL: str = ""              # shown on the legal pages; also the grievance contact (DPDP Act)
    GRIEVANCE_OFFICER: str = ""          # name of the person who handles privacy complaints
    LEGAL_JURISDICTION: str = ""         # city for the courts clause, e.g. Jaipur, Rajasthan

    # --- design photos: local disk (development) or Azure Blob Storage, always behind short-lived signed links
    PHOTO_STORAGE: Literal["local", "azure"] = "local"
    PHOTO_DIR: str = "./data/photos"
    MAX_PHOTO_MB: int = 3
    PHOTO_LINK_MINUTES: int = 60          # links stay valid this long after the current hour ends
    AZURE_STORAGE_CONNECTION_STRING: SecretStr = SecretStr("")
    AZURE_STORAGE_CONTAINER: str = "photos"        # a private container (no anonymous access)
    API_PUBLIC_URL: str = ""              # the API's public address, for local photo links (empty = same site)

    # PostgreSQL only, e.g. postgresql+psycopg://kraftly:secret@localhost:5432/kraftly
    # (Neon: add ?sslmode=require). The schema is managed by Alembic migrations.
    DATABASE_URL: str = "postgresql+psycopg://kraftly:kraftly@localhost:5432/kraftly"
    DATABASE_SCHEMA: str = ""             # optional search_path (tests use a private schema)
    DB_POOL_SIZE: int = 5
    DB_MIGRATE_ON_START: bool = True      # apply pending migrations at startup (advisory-locked)

    LLM_MODEL: str = "gemini/gemini-3.6-flash"
    LLM_FALLBACK_MODEL: str = "gemini/gemini-3.1-flash-lite"
    LLM_CHAT_MODEL: str = "gemini/gemini-3.1-flash-lite"   # fast model for the chatbot
    LLM_CHAT_TIMEOUT_SECONDS: int = 25
    LLM_CHAT_MAX_RPM: int = 14
    # false: the AI accountant answers everything; the rule-based answers (exact data, no reasoning) are only the
    # backup when the AI is unavailable, over quota or the plan's AI answers are used up
    CHAT_INSTANT_ANSWERS: bool = False
    CHAT_AGENT_MODE: str = "accountant"   # accountant: one agent with every tool; team: supervisor + specialists
    # LLM guardrails (M5)
    GUARD_INPUT: bool = True            # screen chat questions: prompt injection, other shops, off-topic
    GUARD_PII_MASKING: bool = True      # customer names -> placeholders, phone / email / ID numbers removed
    GUARD_GROUNDING: bool = True        # check that money and % figures in AI answers exist in the shop's data
    # LangSmith tracing and eval experiments (M6); traces carry masked customer names only
    LANGSMITH_TRACING: bool = False
    LANGSMITH_API_KEY: SecretStr = SecretStr("")
    LANGSMITH_PROJECT: str = "kraftly"
    LANGSMITH_ENDPOINT: str = ""        # empty = US; EU: https://eu.api.smith.langchain.com
    GEMINI_API_KEY: SecretStr = SecretStr("")
    GOOGLE_API_KEY: SecretStr = SecretStr("")
    LLM_MAX_RPM: int = 4
    AGENT_MAX_ITER: int = 5
    LLM_TIMEOUT_SECONDS: int = 120
    LLM_MAX_RETRIES: int = 2
    LLM_FALLBACK_ON_STATUS: Annotated[list[int], NoDecode] = [429, 503]
    LLM_MOCK_MODE: bool = False

    # --- LangGraph agents
    GRAPH_CHECKPOINTS: bool = True        # save each insights step in Postgres; resume interrupted runs at start

    # --- RAG (hybrid: BM25 keyword + Chroma vector search, fused with reciprocal rank fusion)
    EMBEDDING_MODEL: str = "models/gemini-embedding-001"
    RAG_DIR: str = "./data/rag"           # Chroma persistence; empty = in-memory (tests)
    RAG_TOP_K: int = 4
    RAG_LOCAL_EMBEDDINGS: bool = False    # force offline hashing embeddings (no API calls)

    # --- MCP (Model Context Protocol)
    MCP_CLIENT_MODE: Literal["inprocess", "http"] = "inprocess"  # how agents reach the shop MCP server
    MCP_URL: str = ""                     # for MCP_CLIENT_MODE=http, e.g. http://localhost:8000/mcp
    MCP_HTTP_ENABLED: bool = True         # expose the MCP server at /mcp for external clients
    MCP_API_KEY: SecretStr = SecretStr("")                 # optional static key for external MCP clients (else a Kraftly JWT)
    # Host headers the /mcp endpoint accepts (DNS-rebinding protection); add your public host when deployed
    MCP_ALLOWED_HOSTS: Annotated[list[str], NoDecode] = ["127.0.0.1:*", "localhost:*"]

    DEFAULT_INFLATION_PCT: float = 5
    DEFAULT_MIN_STOCK: int = 3
    DEAD_STOCK_DAYS: int = 90
    REORDER_COVER_MONTHS: float = 1.5
    QUARTER_SYSTEM: Literal["FINANCIAL", "CALENDAR"] = "FINANCIAL"

    OTEL_SDK_DISABLED: bool = True

    @field_validator("CORS_ORIGINS", "MCP_ALLOWED_HOSTS", mode="before")
    @classmethod
    def _cors(cls, v):
        return _split_csv(v)

    @field_validator("LLM_FALLBACK_ON_STATUS", mode="before")
    @classmethod
    def _statuses(cls, v):
        v = _split_csv(v)
        return [int(x) for x in v] if isinstance(v, list) else v

    @field_validator("*", mode="before")
    @classmethod
    def _strip_inline_comment(cls, v):
        # Allow "VALUE   # comment" in .env files.
        if isinstance(v, str) and " #" in v:
            v = v.split(" #", 1)[0]
        return v.strip() if isinstance(v, str) else v

    # --- derived paths ---------------------------------------------------
    @property
    def photo_dir(self) -> Path:
        p = Path(self.PHOTO_DIR)
        return p if p.is_absolute() else (BACKEND_DIR / p).resolve()

    @property
    def api_key(self) -> str:
        return self.GEMINI_API_KEY.get_secret_value() or self.GOOGLE_API_KEY.get_secret_value()

    @property
    def is_production(self) -> bool:
        return self.APP_ENV == "production"

    def production_problems(self) -> list[str]:
        """Settings that are fine on a laptop but unsafe on the internet."""
        if not self.is_production:
            return []
        problems = []
        secret = self.JWT_SECRET.get_secret_value()
        if secret in WEAK_SECRETS or len(secret) < 32:
            problems.append("JWT_SECRET must be a random value of at least 32 characters")
        if self.SEED_DEFAULT_SHOP:
            for name in ("SEED_OWNER_PASSWORD", "SEED_ADMIN_PASSWORD"):
                value = getattr(self, name)
                if value in WEAK_SECRETS or len(value) < 12:
                    problems.append(f"{name} must be at least 12 characters and not a default "
                                    "(or SEED_DEFAULT_SHOP=false)")
        if self.EMAIL_BACKEND == "console":
            problems.append("EMAIL_BACKEND must be acs (console only prints emails to the log)")
        elif not (self.EMAIL_FROM and self.ACS_CONNECTION_STRING.get_secret_value()):
            problems.append("EMAIL_FROM and ACS_CONNECTION_STRING are needed for EMAIL_BACKEND=acs")
        if not self.SUPPORT_EMAIL:
            problems.append("SUPPORT_EMAIL is needed: the Terms and Privacy pages give it as the contact")
        if self.BILLING_ENABLED and not self.UPI_ID:
            problems.append("UPI_ID is needed to take subscription payments (or BILLING_ENABLED=false)")
        if not self.APP_BASE_URL.startswith("https://"):
            problems.append("APP_BASE_URL must be your public https:// address (used in email links)")
        if "kraftly:kraftly@" in self.DATABASE_URL:
            problems.append("DATABASE_URL still uses the development password")
        if any("localhost" in o or "127.0.0.1" in o for o in self.CORS_ORIGINS):
            problems.append("CORS_ORIGINS must list only your public site (no localhost)")
        if self.LLM_MOCK_MODE:
            problems.append("LLM_MOCK_MODE must be false")
        if self.PHOTO_STORAGE == "local":
            problems.append("PHOTO_STORAGE must be azure (a container's disk is wiped on every restart)")
        elif not self.AZURE_STORAGE_CONNECTION_STRING.get_secret_value():
            problems.append("AZURE_STORAGE_CONNECTION_STRING is needed for PHOTO_STORAGE=azure")
        if self.MCP_HTTP_ENABLED:
            key = self.MCP_API_KEY.get_secret_value()
            if key and len(key) < 32:
                problems.append("MCP_API_KEY must be at least 32 characters (or empty to accept only user logins)")
        return problems

    @property
    def rag_dir(self) -> Path | None:
        if not self.RAG_DIR:
            return None
        p = Path(self.RAG_DIR)
        return p if p.is_absolute() else (BACKEND_DIR / p).resolve()


@lru_cache
def get_settings() -> Settings:
    return Settings()


def export_ai_env(settings: Settings) -> None:
    """Make keys and privacy flags visible to provider SDKs (Gemini, Chroma, LangSmith)."""
    if settings.api_key:
        os.environ.setdefault("GOOGLE_API_KEY", settings.api_key)
    os.environ.setdefault("OTEL_SDK_DISABLED", "true")
    os.environ.setdefault("ANONYMIZED_TELEMETRY", "False")   # Chroma
    os.environ.setdefault("LANGCHAIN_TRACING_V2", "false")
