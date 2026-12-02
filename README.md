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
    API --> SVC["Services<br/>exact numbers"] --> DB[("SQLite")]
    API -- background job --> IG["Insights graph<br/>(LangGraph supervisor)"]
    API -- chat job --> CG["Chat graph<br/>(LangGraph supervisor)"]
    IG & CG -- "MCP client<br/>(langchain-mcp-adapters)" --> MCP["Kraftly MCP server<br/>15 tools · resources · prompts"]
    MCP --> SVC
    MCP --> RAG["Hybrid RAG<br/>BM25 + Chroma (Gemini embeddings)"]
    IG & CG --> RAG
    IG & CG --> LLM["Gemini<br/>primary → fallback → rule-based"]
    EXT["Claude Desktop · VS Code ·<br/>MCP Inspector"] -- "Streamable HTTP /mcp" --> MCP
```

**Design rule: code calculates, AI interprets.** Agents get exact facts and call **read-only MCP tools**; anything they
propose (a purchase plan) is re-validated and recalculated by code before it is saved.

### 1 · Insights: one supervisor, many specialists

```mermaid
flowchart LR
    S([start]) --> P["prepare<br/>facts pack + RAG<br/>per specialist"] --> SUP{"supervisor<br/>plans the run"}
    SUP --> A["stock_analyst"]
    SUP --> D["demand_analyst"]
    SUP -. "only if unusual entries" .-> AU["stock_auditor"]
    A & D & AU --> PT
    subgraph PT["purchasing_team (sub-graph)"]
      PP["procurement_planner"] --> CA["cost_accountant"]
    end
    PT --> R["report_writer"] --> SV["save<br/>+ add report to RAG memory"] --> E([end])
```

The supervisor dispatches the independent specialists **in parallel** (fan-out / fan-in), skips agents with nothing to do,
and every specialist degrades to an exact rule-based answer if Gemini is busy, so a run always finishes.

### 2 · Chat: a supervisor routes each question

```mermaid
flowchart LR
    Q([question]) --> IA{"instant answer?<br/>(common questions,<br/>&lt; 1 s from data)"}
    IA -- yes --> OUT([answer])
    IA -- no --> SUP{"chat_supervisor<br/>keyword rules → LLM router"}
    SUP --> I["inventory_specialist"] --> OUT
    SUP --> SA["sales_specialist"] --> OUT
    SUP --> PU["purchasing_specialist<br/>(+ RAG)"] --> OUT
    SUP --> K["knowledge_specialist<br/>(RAG, cites sources)"] --> OUT
    SUP --> G["general_assistant"] --> OUT
```

### Agents and skills

| Team | Agents | MCP tools | Skills (`skills/*.md`) |
|---|---|---|---|
| `inventory_team` | Inventory Analyst, Demand & Trend Analyst | `get_label_details` | stock status rules, demand classification |
| `audit_team` | Stock Auditor | `get_label_details` | anomaly checks |
| `purchasing_team` | Purchase Planner → Cost Accountant | `get_label_details`, `calculate_purchase_cost` | reorder quantity rules, costing rules |
| `reporting_team` | Chief Accountant (report writer) | none | report style guide |
| `chat_team` | Chat supervisor → Inventory / Sales / Purchasing / Knowledge specialists, General assistant | per specialist | answering guidelines |

Each team keeps the familiar layout `backend/app/ai/agents/<team>/config/{agents,tasks}.yaml + skills/*.md`; shared output
rules live in `_shared_skills/`. `agents/teams.py` is the catalogue (agent → skills → tools → output schema).

### MCP (Model Context Protocol)

`backend/app/mcp_server/` is a real MCP server named **`kraftly-shop`**:

| Primitive | What it serves |
|---|---|
| **Tools** (15) | `get_shop_overview`, `search_designs`, `get_label_details`, `get_period_stock`, `get_sales_summary`, `compare_periods`, `get_stock_alerts`, `get_demand_classification`, `get_reorder_baseline`, `calculate_purchase_cost`, `get_anomaly_candidates`, `get_sales_trend`, `get_profitability`, `get_sales_breakdown`, `search_knowledge` (RAG) |
| **Resources** | the knowledge documents `kraftly://knowledge/<file>.md` |
| **Prompts** | every agent skill, so other MCP clients can reuse them |

Transports: **in-process** (default for the agents: real MCP protocol over memory streams), **Streamable HTTP at `/mcp`**
(bearer token: a Kraftly login token or `MCP_API_KEY`) and **stdio** (`python -m app.mcp_server`) for desktop clients.
Set `MCP_CLIENT_MODE=http` + `MCP_URL` to run the MCP server as a separate service (e.g. its own container on Azure).

### RAG (retrieval-augmented generation)

* **Corpus:** `backend/knowledge/*.md` (metals & purity, hallmark/HUID, GST & billing, imitation jewellery such as AD and
  Kundan, festivals & seasons, inventory & dealer practice, customers & regions, Kraftly user guide) **plus every
  finished AI insights report** (long-term memory).
* **Pipeline:** markdown-header split → 900-char chunks → **BM25** keyword index + **Chroma** vector store with **Gemini
  embeddings** (`gemini-embedding-001`) → **Reciprocal Rank Fusion** → top-k passages with sources.
* **Used by:** the knowledge specialist (answers and cites sources), the purchasing specialist, every insights specialist
  (role-specific retrieval instead of pasting all domain knowledge into every prompt), and the `search_knowledge` MCP tool.
* Offline / no key: local hashing embeddings + BM25 keep retrieval working.

---

## ✨ Features

| | |
|---|---|
| 🗂️ **Inventory, label by label** | Category → subcategory → design label → stock. Add 50 designs at once or import Excel (with dealer columns). Gold, silver, platinum and **imitation** (AD, Kundan, oxidised). |
| 🧾 **Bills with PDF** | Customer, several designs, discount and GST (CGST + SGST). Numbered bills with a downloadable PDF. |
| 👥 **Customers & dealers** | Customers by city, state, country; dealers with GSTIN; every purchase linked to its dealer. |
| 📊 **Excel-style explorer** | Filter, group, sort, drill down and export sales and purchases (e.g. *November + India → top customer*). |
| 📅 **Stock by day, month, quarter** | Opening, received, sold, closing, revenue and profit per design, its dealer and who bought it; sort by anything. |
| ⚡ **Live dashboard** | KPIs, stock health, trends and alerts over Server-Sent Events. |
| 🤖 **AI insights report** | LangGraph supervisor + 6 specialists: conclusion, actions, what sells, who buys and from where, stock risks, entries to check, purchase budget. |
| 💬 **AI accountant chat** | Instant answers for common questions; a LangGraph supervisor routes the rest to specialist agents (MCP tools, RAG with sources). |
| 🛒 **Purchase plan** | One plan at a time; owner edits any quantity and approves; budget-aware; costs recalculated by code. |
| 🔌 **MCP server** | Use the shop's tools and knowledge from Claude Desktop, VS Code or any MCP client. |
| 🛟 **Free-tier friendly** | Per-model rate limits, cooldowns on 429/503, Gemini primary → fallback → exact rule-based answers. |

---

## 📸 Screenshots

<table>
<tr>
<td width="50%"><b>Inventory: every label with live − / + stock</b><br/><img src="docs/screenshots/02-inventory.png" alt="Inventory" /></td>
<td width="50%"><b>AI Insights report + chatbot</b><br/><img src="docs/screenshots/03-insights.png" alt="Insights" /></td>
</tr>
<tr>
<td width="50%"><b>AI accountant chat</b><br/><img src="docs/screenshots/04-ai-chat.png" alt="AI chat" /></td>
<td width="50%"><b>AI purchase plan with owner approval</b><br/><img src="docs/screenshots/05-purchase-plan.png" alt="Purchase plan" /></td>
</tr>
</table>

---

## 🧰 Tech stack

**AI:** LangGraph 1.x (StateGraph, parallel fan-out, sub-graphs) · LangChain 1.x (`create_agent`, chat models, retrievers) ·
langchain-google-genai (Gemini chat + embeddings) · MCP Python SDK + langchain-mcp-adapters · Chroma · rank-bm25
**Backend:** Python 3.12 · FastAPI · SQLAlchemy 2 · SQLite · Pydantic v2 · sse-starlette · fpdf2 · openpyxl · pytest
**Frontend:** React 19 · TypeScript · Vite · Mantine 9 · mantine-datatable · TanStack Query · Zustand

---

## 🚀 Getting started

### 1. Backend
```powershell
cd backend
uv venv --python 3.12
.venv\Scripts\Activate.ps1
uv pip install -r requirements.txt
copy .env.example .env      # then put your Gemini API key in .env
uvicorn app.main:app --host 127.0.0.1 --port 8000
```
Free key: [Google AI Studio](https://aistudio.google.com) → *Get API key*. `LLM_MOCK_MODE=true` runs with no AI calls
(rule-based answers, offline RAG).

### 2. Frontend
```powershell
cd frontend
npm install
npm run dev
```

### 3. Open the app
**http://localhost:5173** → Owner `owner` / `owner`, Admin `admin` / `admin`. Click **Load demo data** for a 12-month sample shop.

### 4. Use the MCP server from an MCP client
* **HTTP:** `POST http://localhost:8000/mcp` with `Authorization: Bearer <MCP_API_KEY or a Kraftly login token>`.
* **Claude Desktop (stdio):**
```json
{ "mcpServers": { "kraftly": {
    "command": "D:/path/to/backend/.venv/Scripts/python.exe",
    "args": ["-m", "app.mcp_server"], "cwd": "D:/path/to/backend" } } }
```

---

## 🧪 Tests

```powershell
cd backend; .venv\Scripts\python.exe -m pytest -q     # 40 tests
cd frontend; npm run test; npm run build
```
`tests/test_langgraph_agents.py` drives the real graphs with a scripted fake chat model: supervisor fan-out, ReAct agents
calling MCP tools, the purchasing sub-graph, chat routing, RAG citations and the authenticated `/mcp` endpoint.

---

## 📁 Project structure

```
backend/
├── app/
│   ├── ai/
│   │   ├── graphs/            # LangGraph: insights_graph.py (supervisor + specialists), chat_graph.py (router)
│   │   ├── agents/            # teams: config/{agents,tasks}.yaml + skills/*.md; base.py; teams.py (catalogue)
│   │   ├── mcp_client.py      # agents ↔ MCP server (in-process or HTTP)
│   │   ├── llm.py runner.py   # Gemini models, rate limits, cooldowns, fallback runner
│   │   └── tools.py           # the read-only shop tools (served over MCP)
│   ├── mcp_server/            # MCP server: tools, resources, prompts; HTTP (/mcp) and stdio transports
│   ├── rag/                   # hybrid retrieval: BM25 + Chroma (Gemini embeddings) + RRF
│   ├── api/ services/ models/ # FastAPI routes, exact business logic, SQLAlchemy models
├── knowledge/                 # RAG corpus (markdown)
└── tests/
frontend/                      # React app (unchanged API)
```

---

<div align="center">
Built by <a href="https://github.com/Ayushguptaaaaaaaa">Ayush Gupta</a>. The AI gives insights; the owner decides.
</div>
