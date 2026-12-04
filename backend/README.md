# Kraftly: Backend (LangGraph edition)

FastAPI + SQLAlchemy (PostgreSQL, Alembic migrations) + **LangGraph** multi-agent orchestration on LangChain components, an **MCP server** for the
shop's tools, and **hybrid RAG** (BM25 + Chroma with Gemini embeddings). Design: [../architecture.md](../architecture.md).

## Run

```powershell
cd backend
python -m venv .venv                 # first time only (Python 3.12 or 3.13; or: uv venv --python 3.12)
.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt  # first time only: app + test tools (or: uv pip install ...)
copy .env.example .env               # first time only: set DATABASE_URL and GEMINI_API_KEY
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

- Probes: `GET /healthz` (process up) and `GET /readyz` (database reachable, migrations current)
- API docs: http://127.0.0.1:8000/docs (off when `APP_ENV=production`) · MCP endpoint: `POST http://127.0.0.1:8000/mcp` (bearer token)
- Logins: `owner` / `owner` (Owner) and `admin` / `admin` (Admin), or sign up a new shop at `/signup`
- The shop starts **blank**: *Settings → Load demo data* (or `POST /api/v1/admin/demo-data`).

## Database and migrations

- PostgreSQL only (`DATABASE_URL=postgresql+psycopg://...`; Neon needs `?sslmode=require`).
- Schema changes go through **Alembic**: edit `app/models`, then
  `.venv\Scripts\alembic.exe revision --autogenerate -m "what changed"`, review the file in `migrations/versions/`,
  and `.venv\Scripts\alembic.exe upgrade head` (the app also upgrades on startup when `DB_MIGRATE_ON_START=true`,
  under a Postgres advisory lock so two replicas never migrate at once).
- `test_platform.py` fails if a model change has no migration.

## Shops (multi-tenancy)

One database holds many shops. Every shop table has a `shop_id`, and two walls keep shops apart:
- **App:** the login token carries the shop (`app/core/tenant.py`); every ORM query is filtered by it automatically and
  new rows are stamped with it. Code that runs outside a request picks the shop explicitly:
  `with shop_scope(shop_id):` (or `system_scope()` for work across all shops, e.g. startup clean-up). With no shop
  in context, ORM queries raise `TenantError` instead of returning every shop's rows.
- **Database:** PostgreSQL row-level security on every shop table, using `app.shop_id`, which the app sets in each
  transaction. Connect with a role that is **not** a superuser and has no `BYPASSRLS`, or this wall is off (the app
  warns at startup).

The first start creates shop 1 from `SHOP_NAME` with the `SEED_*` logins. Scripts take the shop as an option
(`scripts/simulate_activity.py --shop 2`); the stdio MCP server serves `MCP_SHOP_ID` (default 1).

## Accounts

- Shops sign up at `/signup` with their GSTIN (one account per GSTIN) and confirm their email before signing in.
- Emails: `EMAIL_BACKEND=console` prints them (with their links) to the backend log; `acs` sends them through
  Azure Communication Services (`EMAIL_FROM`, `ACS_CONNECTION_STRING`). Links point at `APP_BASE_URL`.
- Owners invite staff in Settings → Team. Staff sign in with the Admin login.
- Platform admin (all shops, suspend a shop): `.venv\Scripts\python.exe scripts\make_platform_admin.py you@example.com`
- Public demo: `DEMO_SHOP_ENABLED=true` adds "Try the live demo" to the landing page.
- In the cloud set `SEED_DEFAULT_SHOP=false`: no shop with default logins is created.

## Subscriptions

- A new shop gets a free trial (`TRIAL_DAYS`, with the `TRIAL_PLAN` limits). Plans, prices and limits live in the
  database (Basic and Pro are created on first start) and are edited on the Platform page → Plans.
- The owner pays from **Plan & billing** by UPI (QR code and link built from `UPI_ID`, amount from the plan) or bank
  transfer, then enters the 12-digit UTR. A platform admin checks it against the bank statement and approves or
  rejects it on the Platform page → Payments. Approval extends the plan (after any days left) and emails the owner;
  the PDF receipt (`KRF-<year>-00001`, "not a tax invoice") downloads from Plan & billing.
- When a plan ends there are `GRACE_DAYS` of normal use, then the shop is read-only (402 `SUBSCRIPTION_EXPIRED` on
  changes; viewing, exporting, signing in and paying still work).
- Limits: staff logins, AI reports a month, AI chat answers a day. After the daily AI answers, chat still answers
  from the shop's numbers without the AI write-up. `BILLING_ENABLED=false` turns all of this off.

## AI guardrails

`app/ai/guardrails/`: input screening (`input_guard.py`), PII masking (`pii.py`), the grounded-number check
(`grounding.py`) and the prompt-leak check plus the safety rules added to every agent (`output_guard.py`). Switch
layers off with `GUARD_INPUT`, `GUARD_PII_MASKING` and `GUARD_GROUNDING` (all on by default). Blocked questions are
answered with a fixed reply and don't count toward the plan's daily AI answers. `tests/test_guardrails.py` covers
each layer and runs the agents with a scripted model to check exactly what the model was sent.

## AI evals and tracing

`evals/`: datasets (`golden.yaml`, `rag.yaml`, `redteam.yaml`), the eval shop harness, metrics with thresholds and
the runner. `python -m evals.run` runs the offline suites (retrieval and the input screen) and exits 1 if a metric
is below its threshold, so it can gate CI. `--live` adds the golden questions and the live red team against Gemini
(`--judge` for an LLM judge, `--langsmith` to log the golden run as an experiment, `--pause` for free-tier rate
limits). Reports are written to `evals/reports/` (not committed: they contain demo answers).

Tracing: set `LANGSMITH_TRACING=true` and `LANGSMITH_API_KEY` (`LANGSMITH_ENDPOINT` for the EU region). Traces are
switched on per chat answer / insights run (`app/ai/tracing.py`); prompts and tool results are already masked by the
PII vault, a last redaction pass runs on every traced input and output, and knowledge-base searches are not traced
while names are masked. `tests/test_tracing.py` checks the payloads a real LangSmith client would send.

## Operations

- **Docker**: `docker build -t kraftly-api .` then `docker run -p 8000:8000 --env-file .env kraftly-api`. The image
  sets `APP_ENV=production`, so the production checks below apply. Probes: `/healthz` (process up), `/readyz`
  (database reachable and migrated).
- **Photos**: `PHOTO_STORAGE=azure` with `AZURE_STORAGE_CONNECTION_STRING` and a private container
  (`AZURE_STORAGE_CONTAINER`); the API returns read-only SAS links that expire (`PHOTO_LINK_MINUTES`).
  `PHOTO_STORAGE=local` keeps them in `PHOTO_DIR`, served at `/media/photos/...` only with a valid signature.
- **Durable insights runs** (`GRAPH_CHECKPOINTS`, on by default): each step is saved in the `checkpoint*` tables
  (managed by LangGraph, ignored by Alembic). At start-up, runs a stopped server left half-done continue from their
  last step; checkpoints are deleted once a run is saved.
- **Daily task**: `python -m app.tasks daily [--dry-run]` sends plan reminders (once per period, recorded in
  `shop_notices`) and removes stale checkpoints. Run it from a scheduled job (e.g. Azure Container Apps Job,
  cron `30 3 * * *` = 09:00 IST) with the same image and settings as the API.
- **Legal**: `SUPPORT_EMAIL`, `GRIEVANCE_OFFICER` and `LEGAL_JURISDICTION` fill in the Terms / Privacy / Refund pages
  (`GET /auth/legal`). Change `LEGAL_VERSION` in `app/core/legal.py` whenever their text changes.
- **One replica**: background jobs and live updates run in the web process. Keep max replicas at 1.

## Production settings

`APP_ENV=production` refuses to start with laptop defaults: a short or default `JWT_SECRET`, default seed passwords, the
development database password, localhost in `CORS_ORIGINS`, `LLM_MOCK_MODE=true`, local photo storage, or no
`SUPPORT_EMAIL`. Set `LOG_FORMAT=json` for one JSON
log line per event; every request gets an `X-Request-ID` that appears in its log lines.

## Test

```powershell
.venv\Scripts\python.exe -m pytest -q
```

Tests need PostgreSQL: they use `TEST_DATABASE_URL` (or `DATABASE_URL`), create a private `test_<random>` schema, run
the Alembic migrations into it, empty it before each test and drop it at the end. They run with `LLM_MOCK_MODE=true`
(no Gemini calls) and an in-memory vector store. `tests/test_langgraph_agents.py` drives
the real agents and graphs with a scripted fake chat model.

## AI

- Check Gemini access (chat models + embeddings): `.venv\Scripts\python.exe -m app.ai.smoke_test`.
- Graphs: `app/ai/graphs/insights/` (hub-and-spoke: supervisor + workers) and `app/ai/graphs/chat/` (supervisor agent with
  the specialists as tools). `langgraph.json` lists the graphs for LangGraph Studio.
- Agents: `app/ai/agents/<team>/config/{agents,tasks}.yaml` + `skills/<name>/SKILL.md`; built by `agents/factory.py`,
  catalogue in `agents/registry.py`.
- Main model `LLM_MODEL` falls back to `LLM_FALLBACK_MODEL` on quota (429) or overload (503), then to rule-based output.
- `LLM_MOCK_MODE=true` switches every AI step to the rule-based version (no network; RAG uses offline embeddings).

## MCP server

- In-app agents use it over in-memory MCP transport (`MCP_CLIENT_MODE=inprocess`).
- External clients: Streamable HTTP at `/mcp` (`Authorization: Bearer <MCP_API_KEY or login token>`; the Host header must
  be in `MCP_ALLOWED_HOSTS`) or stdio: `.venv\Scripts\python.exe -m app.mcp_server`.
- Code: `app/mcp_server/tools.py`, `resources.py`, `prompts.py` (FastMCP), `server.py`, `http.py`, `__main__.py`.

## RAG

- Corpus: `knowledge/*.md` + finished insight reports. Index persisted in `data/rag/` (rebuilt automatically when the
  documents or the embedding model change). Delete `data/rag/` to force a rebuild.
- Code: `app/rag/ingest.py` → `embeddings.py` → `vectorstore.py` → `retriever.py` (BM25 + hybrid RRF) → `knowledge_base.py`.

## Reset / troubleshooting

- Wipe inventory but keep users: Owner → *Settings → Reset all data* (`POST /api/v1/admin/reset {"confirm":"RESET"}`).
- Model IDs: if Google renames a model, update `LLM_MODEL` / `LLM_FALLBACK_MODEL` / `EMBEDDING_MODEL` in `.env`.
