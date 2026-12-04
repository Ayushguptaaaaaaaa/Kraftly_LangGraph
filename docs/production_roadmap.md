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
| M2 | Multi-tenancy: one database, every row belongs to a shop; Postgres row-level security | ✅ |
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

### M2 · Multi-tenancy ✅
- A `shops` table; every shop table has a `shop_id` (foreign key, cascade delete). Data from before M2 becomes shop 1.
- Business keys are unique **per shop**: category names and label prefixes, design labels, bill numbers. Each shop
  has its own bill series (`INV-<year>-00001`). Usernames stay unique across all shops.
- **Wall 1, the application:** the login token carries the shop; a middleware puts it in the request context; every
  ORM query gets `WHERE shop_id = <shop>` automatically, and new rows are stamped with it. A query with no shop in
  context raises an error instead of returning everything (fails closed). Writing a row of another shop is refused.
- **Wall 2, the database:** PostgreSQL row-level security (`ENABLE` + `FORCE`, policy `shop_isolation`) on every shop
  table. Even raw SQL only sees the shop set in the transaction (`app.shop_id`). Startup clean-up, the login lookup
  and migrations use an explicit, audited bypass (`system_scope()`).
- Background jobs, AI agents, RAG report memory, the MCP server (HTTP: token's shop, or `MCP_API_KEY` + `X-Shop-Id`;
  stdio: `MCP_SHOP_ID`), photos (`photos/shop_<id>/`) and live updates (one event topic per shop) are all per shop.
- A disabled shop cannot log in. `tests/test_tenancy.py` checks all of this with two shops.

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
- **Database role**: row-level security does nothing for a superuser or a role with `BYPASSRLS`. On Neon, create a
  separate app role without `BYPASSRLS` (Part 2); the app logs a warning at startup if its role can bypass it.
- **Photos** are served from `/media/photos` without a login (names are random). M7 moves them to Azure Blob with
  short-lived links.
- **Cold start**: scale-to-zero means the first request after idle takes about 15–30 s.
- **Prices and limits** for each plan are needed before M4.
