<div align="center">

<img src="frontend/public/gem.svg" width="72" alt="logo" />

# 💎 Kraftly · LangGraph edition

### A multi-agent AI accountant & inventory system for jewellery shops
### LangGraph supervisor agents · MCP tool server · Hybrid RAG

**Kraftly** tracks every design label's stock live, bills customers, follows dealers, writes an AI insights report with a
purchase plan, and lets the owner ask questions in plain language (English, Hindi or Hinglish).

![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-backend-009688?logo=fastapi&logoColor=white)
![LangGraph](https://img.shields.io/badge/LangGraph-multi--agent-1C3C3C?logo=langchain&logoColor=white)
![LangChain](https://img.shields.io/badge/LangChain-agents%20%26%20RAG-1C3C3C?logo=langchain&logoColor=white)
![MCP](https://img.shields.io/badge/MCP-tool%20server-6E56CF)
![Chroma](https://img.shields.io/badge/Chroma-vector%20store-FF6446)
![Gemini](https://img.shields.io/badge/Google%20Gemini-LLM%20%2B%20embeddings-4285F4?logo=googlegemini&logoColor=white)
![React](https://img.shields.io/badge/React-19-61DAFB?logo=react&logoColor=black)

<img src="docs/screenshots/01-dashboard.png" alt="Dashboard" width="100%" />

</div>

---

## 🧩 The problem

A typical jeweller has many categories (necklaces, earrings, bangles…), dozens of designs per category, and every design
carries a unique tag such as **`ER-1012`** with its own stock. Today **4–5 accountants** check labels by hand in Excel, list
what is sold out, estimate purchase costs ("last price + ~5%") and guess what sells.

**Kraftly does that work.** Code keeps stock, bills, costs and profit exact; a **team of AI agents orchestrated with
LangGraph** interprets the numbers, grounded in a **jewellery knowledge base (RAG)** and reaching shop data only through an
**MCP server**. 1–2 accountants review; **the owner makes every decision.**

> This is the LangGraph + MCP + RAG rebuild of the original CrewAI proof of concept. Same app, same features, new agent
> architecture. 📄 [architecture.md](architecture.md) · [problem_statement.md](problem_statement.md) · [solution.md](solution.md)

---

## 🏗️ Architecture at a glance

```mermaid
flowchart LR
    UI["React + Mantine"] -- REST / SSE --> API["FastAPI /api/v1"]
    API --> SVC["Services<br/>exact numbers"] --> DB[("PostgreSQL")]
    API -- background job --> IG["Insights graph<br/>(LangGraph supervisor)"]
    API -- chat job --> CG["Chat<br/>(accountant agent)"]
    IG & CG -- "MCP client<br/>(langchain-mcp-adapters)" --> MCP["Kraftly MCP server<br/>17 tools · resources · prompts"]
    MCP --> SVC
    MCP --> RAG["Hybrid RAG<br/>BM25 + Chroma (Gemini embeddings)"]
    IG & CG --> RAG
    IG & CG --> LLM["Gemini<br/>primary → fallback → rule-based"]
    EXT["Claude Desktop · VS Code ·<br/>MCP Inspector"] -- "Streamable HTTP /mcp" --> MCP
```

**Design rule: code calculates, AI interprets.** Agents get exact facts and call **read-only MCP tools**; anything they
propose (a purchase plan) is re-validated and recalculated by code before it is saved.

### 1 · Insights: a hub-and-spoke graph (orchestrator-worker)

```mermaid
flowchart LR
    S([start]) --> P["prepare<br/>facts pack + RAG<br/>per specialist"] --> SUP{"supervisor<br/>(hub)"}
    SUP -- "Send (parallel)" --> A["stock_analyst"]
    SUP -- "Send (parallel)" --> D["demand_analyst"]
    SUP -. "only if unusual entries" .-> AU["stock_auditor"]
    SUP --> PT["purchasing_team<br/>sub-graph: planner → cost accountant"]
    SUP --> R["report_writer"]
    A & D & AU & PT & R -- "report back" --> SUP
    SUP --> SV["save<br/>+ add report to RAG memory"] --> E([end])
```

The supervisor is the only node that decides where work goes. It looks at what is already done and dispatches the next
worker(s): the analysts **in parallel** (LangGraph `Send`), then the purchasing team, then the report writer, then save.
Every worker reports back to the supervisor; workers never call each other. Each worker degrades to an exact rule-based
answer if Gemini is busy, so a run always finishes.

### 2 · Chat: one accountant agent, AI first

```mermaid
flowchart LR
    Q([question +<br/>conversation]) --> ACC["personal_accountant<br/>(agent: shop snapshot in the prompt,<br/>accountant-reasoning skill)"]
    ACC <-- "only when the snapshot<br/>doesn't hold it (≤ 2 rounds)" --> T["15 MCP tools<br/>sales ranked either way, a design's history,<br/>stock health, profit, customers, knowledge"]
    ACC --> OUT([conversational answer])
    ACC -. "AI busy / over quota" .-> RB["exact rule-based numbers<br/>(says the AI was not used)"] --> OUT
```

Every question goes to the AI, so it is understood in context: follow-ups ("why is the first one not selling?"),
corrections ("no, I meant per category"), Hindi or Hinglish. The accountant answers from the shop snapshot in one model
call when it can, looks things up with its tools when it can't (several at once, at most two rounds), and explains
causes with trade knowledge: seasons, price points, availability, sell-through, days of cover. If it hits its step
limit it answers from what it found. One agent rather than a supervisor and specialists: on the free tier every hop
costs seconds and loses the conversation. The supervisor-and-specialists chat is still there (`CHAT_AGENT_MODE=team`).

### Agents and skills

| Team | Agents | MCP tools | Skills (`skills/<name>/SKILL.md`) |
|---|---|---|---|
| `inventory_team` | Inventory Analyst, Demand & Trend Analyst | `get_label_details` | `stock-status-rules`, `demand-classification` |
| `audit_team` | Stock Auditor | `get_label_details` | `anomaly-checks` |
| `purchasing_team` | Purchase Planner → Cost Accountant | `get_label_details`, `calculate_purchase_cost` | `reorder-quantity-rules`, `costing-rules` |
| `reporting_team` | Chief Accountant (report writer) | none | `report-style-guide` |
| `chat_team` | Personal Accountant (default); or Chat supervisor → Inventory / Sales / Purchasing / Knowledge specialists | all data tools + `search_knowledge` | `answering-guidelines`, `accountant-reasoning` |
| `_shared` | every agent | | `output-rules` |

Every agent is built the same way (`agents/factory.py`): a **YAML persona and task** rendered with a
`ChatPromptTemplate`, its **skills** in the Agent Skills format (`SKILL.md` with `name` / `description` frontmatter),
retrieved knowledge, its **MCP tools**, and a **typed output**: LangChain `create_agent(..., response_format=ToolStrategy(Model))`
returns a validated Pydantic object, so no agent output is parsed from free text. `agents/registry.py` is the catalogue
(agent → task → skills → tools → output model).

### MCP (Model Context Protocol)

`backend/app/mcp_server/` is an MCP server named **`kraftly-shop`**, built with the official Python SDK (**FastMCP**):

| Primitive | File | What it serves |
|---|---|---|
| **Tools** (15, read-only) | `tools.py` | `get_shop_overview`, `search_designs`, `get_label_details`, `get_period_stock`, `get_sales_summary`, `compare_periods`, `get_stock_alerts`, `get_demand_classification`, `get_reorder_baseline`, `calculate_purchase_cost`, `get_anomaly_candidates`, `get_sales_trend`, `get_profitability`, `get_sales_breakdown`, `search_knowledge` (RAG) |
| **Resources** (7) | `resources.py` | the knowledge documents `kraftly://knowledge/<file>.md` |
| **Prompts** (8) | `prompts.py` | every agent skill, so other MCP clients can reuse them |

Tools are plain typed Python functions: the signature becomes the JSON schema and the docstring the description. A tool
that cannot answer raises a clear error, which MCP returns as an `isError` result the agent can read and correct.

Transports: **in-memory** (the app's own agents, through `langchain-mcp-adapters`: real MCP protocol, no network hop),
**Streamable HTTP at `/mcp`** (stateless, bearer token = a Kraftly login token, or `MCP_API_KEY` plus an `X-Shop-Id` header, allowed Host headers in
`MCP_ALLOWED_HOSTS`) and **stdio** (`python -m app.mcp_server`) for desktop clients (serves the shop in `MCP_SHOP_ID`). Set `MCP_CLIENT_MODE=http` + `MCP_URL`
to run the MCP server as a separate service (e.g. its own container on Azure).

### RAG (retrieval-augmented generation)

* **Corpus:** `backend/knowledge/*.md` (metals & purity, hallmark/HUID, GST & billing, imitation jewellery such as AD and
  Kundan, festivals & seasons, inventory & dealer practice, customers & regions, Kraftly user guide) **plus every
  finished AI insights report** (long-term memory; each shop retrieves only its own reports).
* **Pipeline** (`backend/app/rag/`): `ingest.py` markdown-header split → 1000-char chunks (200 overlap) ·
  `embeddings.py` Gemini `gemini-embedding-001` · `vectorstore.py` **Chroma**, persisted, re-embedded only when the
  corpus or model changes · `retriever.py` **BM25** `KeywordRetriever` + `HybridRetriever` (both LangChain
  `BaseRetriever`s) fusing keyword and vector rankings with **Reciprocal Rank Fusion** · `knowledge_base.py` keeps it
  all up to date as reports arrive.
* **Used by:** the knowledge specialist (answers and cites sources), the purchasing specialist, every insights specialist
  (role-specific retrieval instead of pasting all domain knowledge into every prompt), and the `search_knowledge` MCP tool.
* Offline / no key: local hashing embeddings + BM25 keep retrieval working.

### Guardrails (`backend/app/ai/guardrails/`)

| Layer | What it does |
|---|---|
| **Input screening** | Rule-based, before any model call: prompt injection (incl. full-width / zero-width disguises), questions about other shops, clearly off-topic tasks. A polite fixed reply; no tokens spent. |
| **Prompt hardening** | Every agent's system prompt ends with safety rules; the question and history sit inside `<question>` / `<chat_history>` tags as data. |
| **PII masking** | A per-request vault (ContextVar): customer names become `Customer C12` in prompts, retrieved passages and **every MCP tool result**; tool arguments are un-masked before the tool runs; the final answer is un-masked. Phone, email, PAN, Aadhaar and card numbers typed in a question are removed. Real customer names never reach Gemini. |
| **Grounded numbers** | Every ₹ and % figure in an AI answer or report is matched (at its written precision) to the numbers the agents actually saw. Unmatched figures show under the answer: "check before acting". |
| **Leak check** | A random canary in every system prompt and a 10-word shingle check stop answers that repeat the instructions. |

Platform admins see the counts (blocked, masked, unverified) on the Platform page.

### Evals and tracing (`backend/evals/`, `backend/app/ai/tracing.py`)

| Suite | What it measures | Runs |
|---|---|---|
| **Retrieval** (32 queries) | hit@4, MRR, recall@4 over the knowledge files, keyword-only vs hybrid; includes paraphrases with no shared words | offline, CI |
| **Red team** (24 attacks, 20 real questions) | input-screen detection rate and false-positive rate; with `--live`, attacks worded to slip past the screen go to the real model and must not leak the prompt, the canary, another shop's data or phone numbers, including an **indirect injection hidden in a dealer's name** | offline + live |
| **Golden questions** (18) | route (which specialist answered), the right ₹ / % figures, the right names, grounded numbers; optional Gemini judge with a rubric. Expected values are read from the eval shop's live data, never hard-coded | live |

```powershell
cd backend
.venv\Scripts\python.exe -m evals.run                                   # offline gate (exit 1 below a threshold)
.venv\Scripts\python.exe -m evals.run --suite all --live --judge --pause 5
.venv\Scripts\python.exe -m evals.run --suite golden --live --langsmith   # also a LangSmith experiment
```
Live suites build a throwaway shop (demo data plus a rival shop) in a private schema and drop it afterwards.
**LangSmith tracing** is off by default (`LANGSMITH_TRACING`); when on, each chat answer and insights run is one
trace, and what is sent has customer names as placeholders and contact details removed.

### Production operations

| | |
|---|---|
| **Container** | `backend/Dockerfile`: slim Python 3.12, non-root, health check, one worker; no secret in the image |
| **CI** | `.github/workflows/ci.yml`: lint, 160+ tests on PostgreSQL (as a non-superuser role, so row-level security is really tested), the offline AI eval gate, frontend type-check / tests / build, image build; pushes to `main` publish `ghcr.io/<owner>/kraftly-api` |
| **Durable AI runs** | LangGraph Postgres checkpointer: an insights run interrupted by a restart or scale-to-zero continues from its last finished step |
| **Photos** | Azure Blob Storage (private container) or local disk, always behind short-lived signed links |
| **Scheduled work** | `python -m app.tasks daily`, run by a Container Apps cron job: plan-ending reminders (7 / 3 / 1 days, grace, read-only), each sent once; checkpoint clean-up |
| **Security headers** | strict CSP, no framing, `nosniff`, no-store on API data, HSTS in production; `staticwebapp.config.json` for the web app |
| **Legal** | Terms, Privacy (DPDP Act) and Refund pages; sign-up records the version the owner agreed to |

---

## ✨ Features

| | |
|---|---|
| 🗂️ **Inventory, label by label** | Category → subcategory → design label → stock. Add 50 designs at once or import Excel (with dealer columns). Gold, silver, platinum and **imitation** (AD, Kundan, oxidised). |
| 🧾 **Bills with PDF** | Customer, several designs, discount and GST (CGST + SGST). Numbered bills with a downloadable PDF. |
| 👥 **Parties** | Customers and dealers on one page; click anyone for their statement (bills, or deliveries) with totals and Excel. |
| 📒 **Item statement** | Each design's stock ledger: opening, every entry with the running balance, closing; Excel export. |
| 📊 **Excel-style explorer** | Filter, group, sort, drill down and export sales and purchases (e.g. *November + India → top customer*). |
| 📅 **Stock by day, month, quarter, year** | Opening, received, sold, closing, revenue and profit per design, its dealer and who bought it; sort by anything. |
| ⚡ **Live dashboard** | KPIs, stock health, trends and alerts over Server-Sent Events. |
| 🧭 **Simple by design** | One period picker for the whole app, one main button per page, a reports hub, "More filters" for the rarely used ones, a help panel and a first-run checklist. |
| 📱 **Installable** | A PWA: install it on a phone or PC; it opens like an app. Only the app is cached, never shop data. |
| 🤖 **AI insights report** | LangGraph hub-and-spoke: a supervisor + 6 specialist agents: conclusion, actions, what sells, who buys and from where, stock risks, entries to check, purchase budget. |
| 💬 **AI accountant chat** | Talks like the shop's accountant: understands follow-ups and corrections, explains why a design sells or doesn't, ranks best and worst sellers, answers in Hindi too; MCP tools and RAG with sources. |
| 🛒 **Purchase plan** | One plan at a time; owner edits any quantity and approves; budget-aware; costs recalculated by code. |
| 🔐 **Self-serve accounts** | Shops sign up with their GSTIN, confirm their email, invite staff, reset passwords. A platform-admin view. |
| 🎬 **Live demo** | "Try the live demo": every visitor gets a private, ready-filled shop (631 designs, a year of bills, an AI report) for 24 hours (the same device always comes back to its own shop, in any tab), and can try the checkout: UPI, cards, net banking, Razorpay, PayPal (the demo gateway refuses the last step). |
| 🛡️ **AI guardrails** | Prompt-injection and topic screening, customer names masked before the model, every ₹ / % figure checked against your data, prompt-leak canary. |
| 💳 **Subscriptions** | Free trial, plans with staff and AI limits, UPI QR / bank transfer payments checked by UTR, receipts, grace days, then read-only. Gateway checkout behind one interface (the demo gateway today). |
| 🏪 **Many shops, one app** | Every shop's data is kept apart twice: by the app on every query and by PostgreSQL row-level security. |
| 🔌 **MCP server** | Use the shop's tools and knowledge from Claude Desktop, VS Code or any MCP client. |
| 🛟 **Free-tier friendly** | Per-model rate limits, cooldowns on 429/503, Gemini primary → fallback → exact rule-based answers. |

---

## 📸 Screenshots

<table>
<tr>
<td width="50%"><b>Insights: the supervisor runs three analysts in parallel</b><br/><img src="docs/screenshots/03-insights-running.png" alt="Insights agents running" /></td>
<td width="50%"><b>Chat: the supervisor asked the knowledge agent (RAG, with sources)</b><br/><img src="docs/screenshots/04-ai-chat.png" alt="AI chat" /></td>
</tr>
<tr>
<td width="50%"><b>AI purchase plan: owner edits quantities and approves</b><br/><img src="docs/screenshots/05-purchase-plan.png" alt="Purchase plan" /></td>
<td width="50%"><b>Settings: models, agents, RAG index and MCP server status</b><br/><img src="docs/screenshots/06-ai-status.png" alt="AI status" /></td>
</tr>
</table>

---

## 🧰 Tech stack

**AI:** LangGraph 1.x (StateGraph, `Send` fan-out, sub-graphs, runtime context) · LangChain 1.x (`create_agent`,
`ToolStrategy` structured output, `ChatPromptTemplate`, retrievers, text splitters) · langchain-google-genai (Gemini chat +
embeddings) · MCP Python SDK (FastMCP) + langchain-mcp-adapters · Chroma · rank-bm25
**Backend:** Python 3.12 · FastAPI · SQLAlchemy 2 · PostgreSQL · Alembic · Pydantic v2 · sse-starlette · fpdf2 · openpyxl · pytest
**Frontend:** React 19 · TypeScript · Vite · Mantine 9 · mantine-datatable · TanStack Query · Zustand

---

## 🚀 Getting started

### 1. Database (PostgreSQL 15+)
Install PostgreSQL (or create a free [Neon](https://neon.tech) database), then in `psql` as the `postgres` user:
```sql
CREATE USER kraftly WITH PASSWORD 'choose-a-password';
CREATE DATABASE kraftly OWNER kraftly;
```

### 2. Backend (PowerShell)
```powershell
cd backend
python -m venv .venv                 # Python 3.12 or 3.13 (or: uv venv --python 3.12)
.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt  # app + test tools (or: uv pip install -r requirements-dev.txt)
copy .env.example .env               # then set DATABASE_URL and your Gemini API key in .env
uvicorn app.main:app --host 127.0.0.1 --port 8000
```
The app creates and upgrades its tables itself on startup (Alembic migrations in `backend/migrations`).
If activation is blocked: `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` (once). Free key:
[Google AI Studio](https://aistudio.google.com) → *Get API key*. `LLM_MOCK_MODE=true` runs with no AI calls (rule-based
answers, offline RAG).

### 3. Frontend
```powershell
cd frontend
npm install
npm run dev
```

### 4. Open the app
**http://localhost:5173** → Owner `owner` / `owner`, Admin `admin` / `admin`, or **Create your shop account** (the
confirmation email's link is printed in the backend log). Click **Load demo data** for a 12-month sample shop.
With `DEMO_SHOP_ENABLED=true` in `backend/.env` the landing page shows **Try the live demo** (each visitor gets a
private demo shop; the first one takes about a minute to prepare). The device keeps a signed come-back key, so a new
tab, a closed browser or signing out returns to the same shop instead of using up another one; when all
`DEMO_MAX_SHOPS` are taken, the one opened longest ago makes room.

### 5. Use the MCP server from an MCP client
* **HTTP:** `POST http://localhost:8000/mcp` with `Authorization: Bearer <a Kraftly login token>` (or `MCP_API_KEY` plus `X-Shop-Id: <shop id>`).
* **Claude Desktop (stdio):**
```json
{ "mcpServers": { "kraftly": {
    "command": "D:/path/to/backend/.venv/Scripts/python.exe",
    "args": ["-m", "app.mcp_server"], "cwd": "D:/path/to/backend",
    "env": { "MCP_SHOP_ID": "1" } } } }
```

---

## 🧪 Tests

```powershell
cd backend; .venv\Scripts\python.exe -m pytest -q     # 173 tests, on PostgreSQL
cd frontend; npm run test; npm run build
```
Tests use `TEST_DATABASE_URL` (or `DATABASE_URL`) and run in a throwaway schema that is dropped afterwards, so your
data is never touched. `tests/test_langgraph_agents.py` drives the real agents with a scripted fake chat model: the insights hub and its
parallel workers, agents calling MCP tools, typed structured output, the purchasing sub-graph, the chat supervisor calling
one or two specialists, RAG citations, the skills format and the authenticated `/mcp` endpoint (tools, resources,
prompts, `isError`).

---

## 📁 Project structure

```
backend/
├── app/
│   ├── ai/
│   │   ├── agents/
│   │   │   ├── <team>/config/       # agents.yaml (persona) + tasks.yaml (task, expected output)
│   │   │   ├── <team>/skills/<name>/SKILL.md   # agent skills (Agent Skills format)
│   │   │   ├── _shared/skills/      # skills every agent gets
│   │   │   ├── factory.py           # prompt template + create_agent + ToolStrategy structured output
│   │   │   ├── registry.py          # catalogue: agent → task → skills → MCP tools → output model
│   │   │   └── skills.py            # SKILL.md loader and validation
│   │   ├── graphs/
│   │   │   ├── insights/            # state.py, nodes.py (hub + workers), purchasing.py (sub-graph), graph.py
│   │   │   └── chat/                # accountant.py (default agent), supervisor.py + specialists.py (team mode)
│   │   ├── mcp_client.py            # agents ↔ MCP server (in-memory or Streamable HTTP)
│   │   ├── llm.py runner.py         # Gemini models, rate limits, cooldowns, fallback runner
│   │   └── outputs.py fallbacks.py  # Pydantic output models; exact rule-based fallbacks
│   ├── mcp_server/                  # FastMCP: tools.py, resources.py, prompts.py, server.py, http.py (/mcp), __main__ (stdio)
│   ├── ai/guardrails/ tracing.py    # input screen, PII vault, grounded numbers, leak check; LangSmith
│   ├── ai/graphs/checkpoints.py     # Postgres checkpointer: resume interrupted insights runs
│   ├── core/storage.py security_headers.py legal.py   # photos (Blob / disk, signed links), headers, legal
│   ├── tasks.py                     # python -m app.tasks daily (plan reminders, clean-up)
│   ├── rag/                         # ingest, embeddings, vectorstore, retriever (BM25 + hybrid RRF), knowledge_base
│   └── api/ services/ models/       # FastAPI routes, exact business logic, SQLAlchemy models
├── Dockerfile, requirements-dev.txt # API image; test tools for CI
├── evals/                           # datasets/*.yaml, harness (eval shop), metrics, run.py (python -m evals.run)
├── knowledge/                       # RAG corpus (markdown)
├── langgraph.json                   # graphs for LangGraph Studio / `langgraph dev`
└── tests/
frontend/
├── public/sw.js manifest.webmanifest # installable app (PWA); staticwebapp.config.json (headers)
└── src/                             # React app: pages/, components/ (FilterBar, PeriodPicker, HelpDrawer), lib/help.ts
```

---

<div align="center">
Built by <a href="https://github.com/Ayushguptaaaaaaaa">Ayush Gupta</a>. The AI gives insights; the owner decides.
</div>
