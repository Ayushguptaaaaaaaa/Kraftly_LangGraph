# Production roadmap

Goal: turn Kraftly (LangGraph edition) into a product that jewellers can subscribe to, hosted on Azure for about
₹200–500 a month, with a live demo link.

Work is split into three parts:
1. **Code** (this repository): production-grade backend and frontend, LLM guardrails and evals.
2. **Azure resources**: created by hand in the Azure portal, step by step.
3. **Deployment**: GitHub Actions builds the image; Azure Container Apps runs it.

Status: ✅ done · 🔄 in progress · ⏳ not started

## Part 1: code milestones

| # | Milestone | Status |
|---|---|---|
| M1 | PostgreSQL, Alembic migrations, configuration hardening | ✅ |
| M2 | Multi-tenancy: one database, every row belongs to a shop; Postgres row-level security | ⏳ |
| M3 | Accounts: self-serve sign-up with GSTIN, email verification, password reset, staff invites, super-admin, public demo shop | ⏳ |
| M4 | Subscriptions: plans and limits, manual UPI / net-banking payment with UTR approval, receipts | ⏳ |
| M5 | LLM guardrails: prompt-injection and topic screening, PII masking, grounded-number check, per-shop AI quotas | ⏳ |
| M6 | LLM evals and tracing: LangSmith, golden question set, RAG retrieval metrics, red-team set | ⏳ |
| M7 | Ops readiness: LangGraph Postgres checkpointer, Azure Blob photos, security headers, Dockerfile, CI workflow, legal pages | ⏳ |
| M8 | Simplicity pass (inspired by Invock): one global period picker, one primary button per page, reports hub, unified Parties, item statement, progressive filters, help and first-run checklist, PWA | ⏳ |

### M1 · PostgreSQL and foundations ✅
- PostgreSQL only (psycopg 3), connection pool with `pool_pre_ping` for serverless Postgres (Neon).
- Alembic migrations in `backend/migrations`; constraint naming convention; the app upgrades on startup under an
  advisory lock (`DB_MIGRATE_ON_START`). The old SQLite "add missing columns" code is gone.
- JSON columns are `JSONB`; NaN / Infinity are stored as `null`.
- Secrets are `SecretStr` (never printed). `APP_ENV=production` refuses unsafe settings.
- `/healthz` (liveness) and `/readyz` (database + migrations) for Container Apps probes.
- Request ids (`X-Request-ID`) and JSON logs (`LOG_FORMAT=json`); API docs off in production.
- Tests run on PostgreSQL in a throwaway schema; `test_platform.py` checks that migrations match the models.

## Decisions

| Topic | Decision |
|---|---|
| Hosting | Azure Container Apps (scale to zero) + Azure Static Web Apps (Free). AKS ruled out on cost. |
| Database | PostgreSQL on Neon free tier |
| Images | GitHub Container Registry (free) instead of Azure Container Registry |
| Sign-up | Self-serve; each shop gives name, address, contact details and a unique GSTIN |
| Payments | Manual UPI / net banking with UTR approval for now; Razorpay later |
| Email | Azure Communication Services Email (console output in development) |
| LLM | Gemini; the free tier for the demo, a paid key before real customer data |

## Open items and notes
- **GSTIN** checks cover format and check digit only. Confirm a GSTIN is real on the GST portal before accepting payment.
- **Background jobs** run in the web process and live updates use an in-process event bus, so run **one replica** until M7.
- **Cold start**: scale-to-zero means the first request after idle takes about 15–30 s.
- **Prices and limits** for each plan are needed before M4.
