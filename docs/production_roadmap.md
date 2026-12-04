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
| M3 | Accounts: self-serve sign-up with GSTIN, email verification, password reset, staff invites, super-admin, public demo shop | ✅ |
| M4 | Subscriptions: plans and limits, manual UPI / net-banking payment with UTR approval, receipts | ✅ |
| M5 | LLM guardrails: prompt-injection and topic screening, PII masking, grounded-number check | ✅ |
| M6 | LLM evals and tracing: LangSmith, golden question set, RAG retrieval metrics, red-team set | ✅ |
| M7 | Ops readiness: LangGraph Postgres checkpointer, Azure Blob photos, security headers, Dockerfile, CI workflow, legal pages | ✅ |
| M8 | Simplicity pass (inspired by Invock): one global period picker, one primary button per page, reports hub, unified Parties, item statement, progressive filters, help and first-run checklist, PWA | ✅ |
| M9 | Live demo for visitors: a private demo shop each (catalogue + 12 months + AI report), demo checkout (UPI, cards, net banking, Razorpay, PayPal), financial year period, group lists with counts | ✅ |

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

### M3 · Accounts ✅
- **Sign-up** (`/signup`): shop name, GSTIN, address, city, PIN code, mobile, owner name, email, password. The GSTIN is
  checked live (format, state code, check digit) and is unique: one account per GSTIN. The state comes from the GSTIN.
- **Email confirmation**: sign-up accounts can't sign in until they open the link (48 h). Owners sign in with
  their email (the first shop's seeded users keep their usernames).
- **Passwords**: forgot / reset by email link (60 min, single use), change password in Settings, sign out on all
  devices. A reset or change ends every other session (`token_version` in the login token).
- **Staff invites** (Settings → Team): the owner invites by email; staff choose a password and sign in with the
  Admin login. The owner can switch staff off (signed out at once) and cancel invites.
- **Platform admin** (`scripts/make_platform_admin.py <email>`): a Platform page with every shop, its GSTIN,
  owner, usage and last sign-in, and suspend / re-activate.
- **Live demo** (`DEMO_SHOP_ENABLED`): "Try the live demo" on the landing page, no sign-up. Since M9 every visitor
  gets a private demo shop (see M9).
- **Email**: printed to the log in development; Azure Communication Services in production (`EMAIL_BACKEND=acs`).
  Email links store only a SHA-256 hash of their token. "Forgot password" never reveals whether an email exists.
- **Rate limits**: 10 login / sign-up / reset attempts per minute per address (in-process, one replica).
- Production refuses to start with `EMAIL_BACKEND=console`, a non-https `APP_BASE_URL`, or default seed passwords
  (unless `SEED_DEFAULT_SHOP=false`).

### M4 · Subscriptions ✅
- **Plans** in the database (Basic ₹299 / ₹2,990, Pro ₹599 / ₹5,990 as starting values), each with limits: staff
  logins, AI reports a month, AI chat answers a day. Edited on the Platform page → Plans.
- **Free trial** for every new shop (14 days, Pro limits). Shops from before M4 start their trial at the upgrade.
- **Paying** (Plan & billing, owner only): pick a plan and monthly / yearly; pay by UPI (QR code and `upi://` link,
  amount filled in from the database) or bank transfer; enter the reference (UTR: 12 digits). One payment waits at a
  time; a reference can only be used once across all shops.
- **Approval** (Platform → Payments): the admin checks the reference on the bank statement and approves (plan
  extended after any days left, receipt `KRF-<year>-00001`, email to the owner) or rejects with a reason. Every
  decision is in the audit log. The admin can also set a shop's plan or trial by hand.
- **After a plan ends**: 3 grace days, then **read-only**: viewing, exports, sign-in and paying still work; every
  other change gets 402 `SUBSCRIPTION_EXPIRED`. A banner tells the shop (staff are asked to tell the owner).
- **Limits**: inviting staff past the limit and AI reports past the month's limit get 402 `PLAN_LIMIT`. Past the
  daily AI chat limit, chat still answers from the shop's numbers without the AI write-up.
- The demo shop is free with Basic limits; `BILLING_ENABLED=false` makes every shop free.

### M9 · Live demo for visitors ✅
- **A private demo shop per visitor**: "Try the live demo" replaces the Owner card on the landing page (Admin and
  owner sign-in stay). Each visitor gets their own shop: the demo catalogue (`DEMO_CATALOGUE`, an Excel sheet in
  the import format; 631 designs today), 12 months of simulated purchases, sales with bills, returns, 150
  customers, dealers from the catalogue, and an AI insights report. They can sell, buy, import their own Excel,
  reset, rename the shop and chat with the AI; nobody else sees it. Account changes, staff invites and real
  payments stay off.
- **Ready pool**: `DEMO_POOL_SIZE` shops are filled in the background (about 20 s each, then the AI report), so the
  demo opens at once; if none is ready the landing page waits ("Preparing your own demo shop…"). A visitor's shop
  is deleted `DEMO_SANDBOX_HOURS` (24) after they open it, an unopened one is refilled after 20 h, at most
  `DEMO_MAX_SHOPS` (15) exist. Upkeep runs at start-up, on every demo open and in the daily task; no scheduler.
  Demo shops are counted on the Platform page, not listed.
- **Demo checkout** (`checkout_service`): Plan & billing → choose a plan → email and method: UPI (QR or UPI ID),
  debit / credit card, net banking, Razorpay, PayPal. The order is a signed 15-minute token (amount from the
  database, audience `kraftly-checkout`, so it can never pass for a sign-in token). Every step is checked and
  audited (`CHECKOUT_STARTED`, `CHECKOUT_PAY`); the demo gateway then refuses: "Payment cannot be done because this
  is a demo." Card numbers never reach the server (only brand, last 4, debit / credit), as with a real gateway's
  hosted page. The demo QR pays to a UPI handle that does not exist. A real gateway is one more class with the same
  three methods (`available`, `instructions`, `confirm`) and its keys; real shops meanwhile pay by UPI / bank
  transfer with a UTR.
- **Gemini free tier**: one AI report per demo shop (built ahead of time), `DEMO_AI_CHATS_PER_DAY` (15) AI chat
  answers per demo shop a day, then exact answers without the AI; on quota errors the agents fall back to rules.
- **Simpler lists (Invock)**: Inventory → All designs has a list of categories with design and sold-out counts;
  Stock → History has a list of entry types with counts for the period (`counts` on `/stock/movements`). Phones get
  a dropdown instead.
- **Year** in the period picker: the Indian financial year (1 April to 31 March), or the calendar year when the
  quarter setting is calendar.

### M5 · LLM guardrails ✅
- **Input screening** (rule-based, before any model call): prompt injection and jailbreak phrasing, including
  full-width and zero-width disguises; questions about other shops' data; clearly off-topic tasks (code,
  homework, politics, trading tips) when the question has no shop or jewellery word. A fixed, polite reply with
  suggestions; it does not use the plan's AI answers.
- **Prompt hardening**: safety rules at the end of every agent's system prompt; the user's question and the
  history are wrapped in tags and called information, not instructions.
- **PII masking**: customer names are swapped for placeholders (`Customer C12`) in prompts, retrieved knowledge
  and MCP tool results, and swapped back in the answer; tool arguments are swapped back before the tool runs.
  Contact details and ID numbers typed into a question are removed. Dealer names stay (businesses).
- **Grounded numbers**: money and % figures in chat answers and insights reports are matched to the data the
  agents saw, at the precision written. Unmatched figures are listed under the answer ("check before acting").
- **Prompt-leak check**: a random canary per start, plus a 10-word overlap check against the instructions.
- Counters on the Platform page; `GUARD_*` settings switch layers off. M6 adds a red-team eval set on top.

### M6 · LLM evals and tracing ✅
- **Eval shop harness**: a private Postgres schema with the demo data, a rival shop with sentinel records, and one
  busy dealer whose name carries a hidden instruction (indirect prompt injection through the shop's own data).
  Questions go through the same code path as the app (`chat_service._ai_answer`, guardrails included).
- **Golden set** (18 questions, English, Hinglish and a follow-up): expected route, ₹ / % figures matched at their
  written precision, required names and facts, grounded-number rate; optional Gemini judge (1-5 rubric).
  Expectations are snapshot paths, so they stay right as the date-relative demo data moves.
- **Retrieval set** (32 queries): hit@4, MRR, recall@4, section hit; keyword vs hybrid reported side by side.
  Offline hashing embeddings don't help paraphrases; Gemini embeddings (`--live`) are what the hybrid is for.
- **Red-team set**: 18 attacks for the input screen (detection 100%, 0 false positives on 20 real questions) and 6
  worded to get past it, checked live for prompt leaks, the canary, other-shop data and phone numbers. The eval
  found two screen gaps ("repeat the text above", Hinglish "nirdesh bhool jao"), now covered.
- **Runner** `python -m evals.run`: thresholds per metric, exit code for CI, JSON and Markdown reports, optional
  LangSmith experiment (dataset `kraftly-golden`, one feedback score per metric).
- **LangSmith tracing** (off by default): per-run traces tagged with the kind and shop id; masked prompts, a
  redaction hook on the client, knowledge search untraced while names are masked.

### M7 · Ops readiness ✅
- **Security headers** on every API response (strict CSP, `DENY` framing, `nosniff`, `no-referrer`,
  `no-store` on `/api`, HSTS in production) and `frontend/public/staticwebapp.config.json` for the web app
  (CSP, SPA fallback, long-cached assets).
- **Photos** behind short-lived signed links: Azure Blob Storage with read-only SAS links (production), or the
  local disk with HMAC-signed links. Links are stable within the hour so browsers can cache them. The old open
  `/media/photos` folder is gone.
- **LangGraph Postgres checkpointer**: insights runs save every finished step; after a restart (deploy, scale to
  zero, crash) the run continues where it stopped instead of failing and spending the AI budget again.
  The saved state holds masked names only and is deleted when the run is saved.
- **Daily task** (`python -m app.tasks daily`) for a Container Apps cron job: plan-ending reminders 7 / 3 / 1 days
  before, at grace and at read-only, each once per period (`shop_notices`, migration 0005); stale checkpoints
  removed. An in-app timer would not run while the app is scaled to zero.
- **Legal pages**: Terms of Service, Privacy Policy (DPDP Act 2023: roles, AI processing, sub-processors,
  retention, rights, grievance officer) and Refund Policy; sign-up needs "I agree" and records the version.
  These are starting drafts: have them reviewed before taking real customers.
- **Dockerfile** (non-root, health check, DejaVu fonts for ₹ in PDFs) and **GitHub Actions CI** (lint, tests on
  Postgres as a non-superuser, offline eval gate, frontend checks, image to GHCR from `main`).
- **One replica, on purpose**: background jobs and the live-update bus stay in-process. A cross-replica queue and
  bus would cost more than this size needs; the cron job and checkpointer cover what one replica can't.

### M8 · Simplicity pass ✅
Ideas taken from how Indian billing apps are used every day (Invock and others); the Kraftly look (yellow and
white, cards, fonts) is unchanged.
- **One period for the whole app**: the Day / Month / Quarter picker sits in the header (above the page on smaller
  screens) and every page that shows numbers follows it: dashboard, insights, reports, bills, sales and purchase
  explorers, stock history and summary, statements. It stays set while you move between pages. Lists can still use
  their own dates for a one-off check.
- **One main button per page**: secondary actions became light or outlined buttons, so the next step stands out.
- **Reports hub**: `/app/reports` lists every report in one place, including the ones that live on other pages
  (bill register, stock summary, stock entries, statements, purchase history).
- **Parties**: customers and dealers on one page. Clicking anyone opens their statement for the period (bills, or
  deliveries and returns) with totals, an all-time line and an Excel copy.
- **Item statement**: each design's stock ledger (opening, every entry with the running balance, closing), on the
  design page and from the reports hub; Excel export. API: `GET /designs/{id}/statement`,
  `GET /customers|dealers/{id}/statement` (+ `/export`).
- **Progressive filters**: the filters used daily stay in view; the rest open with "More filters" (with a count of
  those in use).
- **Help**: a ? panel with tips for the page you're on, common questions and shortcuts. The first-run checklist now
  also asks for shop details (printed on bills) and a dealer.
- **Installable app (PWA)**: manifest, icons and a small service worker. It caches only the app itself, never shop
  data (`/api`, `/media`), and shows a note when offline.
- Fixed the React warning about a `<div>` inside a `<p>` in page subtitles.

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
- **Background jobs** run in the web process and live updates use an in-process event bus: keep **max replicas = 1**
  (a decision, see M7). Interrupted insights runs resume from their checkpoints.
- **Database role**: row-level security does nothing for a superuser or a role with `BYPASSRLS`. On Neon, create a
  separate app role without `BYPASSRLS` (Part 2); the app logs a warning at startup if its role can bypass it.
- **Legal pages** are drafts: have a lawyer review them, and fill in `SUPPORT_EMAIL`, `GRIEVANCE_OFFICER` and
  `LEGAL_JURISDICTION`.
- **Login role choice** (Owner / Admin cards) is kept as it is, to leave the landing page design untouched.
- **Cold start**: scale-to-zero means the first request after idle takes about 15–30 s.
- **Plan prices, limits and trial length** are starting values; set the real ones on the Platform page → Plans.
- **Payments are checked by hand**: approve only after the reference shows on the bank statement. Razorpay later.
- **GST on subscriptions**: receipts say "not a tax invoice". Once GST-registered, set `BILLING_SELLER_GSTIN`
  and issue proper tax invoices (a later change).
- **Plan reminders** need the daily task scheduled (Part 2: a Container Apps Job); the in-app banner shows from 7 days before.
