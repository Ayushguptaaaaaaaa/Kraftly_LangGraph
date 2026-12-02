# Architecture
### Kraftly · LangGraph edition: multi-agent AI accountant & inventory system for jewellers

Companion to [README.md](README.md), [problem_statement.md](problem_statement.md) and [solution.md](solution.md).
This repository is the **LangGraph + MCP + RAG** rebuild of the original CrewAI proof of concept: the product, API and
UI are the same; the agent layer is new.

---

## 1. Principles

1. **Code calculates, AI interprets.** Stock, profit, costs, budgets and plan totals are computed by Python services.
   Agents receive exact facts, call read-only tools, and explain. Anything an agent proposes is validated and
   recalculated by code before it is saved.
2. **One orchestrator, many specialists.** A supervisor agent decides which specialist agents run; each specialist has a
   persona (YAML), rules (skill files), a narrow tool set and a typed output (Pydantic).
3. **Tools through a protocol.** Agents never import the database: every data access goes through the **MCP server**,
   so the same tools serve the in-app agents and any external MCP client.
4. **Grounded knowledge.** Trade knowledge is **retrieved (RAG)** for the task at hand instead of being pasted into
   every prompt; past reports become searchable memory.
5. **Always finishes.** Per-model rate limits, cooldowns on quota (429) and overload (503), primary → fallback model →
   rule-based answer. The owner never sees a failed report.

---

## 2. System overview

```
┌──────────────────────────── React + Mantine (frontend) ─────────────────────────────┐
│ Dashboard · Inventory · Stock · Sales & Bills · Purchases · Insights + Chat · Settings│
└───────────────┬──────────────────────────────────────────────▲───────────────────────┘
                │ REST /api/v1                                 │ SSE (live data, job steps, tool events)
┌───────────────▼──────────────────────────────────────────────┴───────────────────────┐
│ FastAPI                                                                               │
│  routes → services (exact numbers) → SQLAlchemy → SQLite                              │
│  jobs: insights run / chat answer (background threads)                                │
│                                                                                       │
│  ┌─────────────── app/ai ───────────────┐      ┌──────── app/mcp_server ─────────┐    │
│  │ graphs/insights_graph.py (LangGraph) │ MCP  │ kraftly-shop                    │    │
│  │ graphs/chat_graph.py     (LangGraph) │◄────►│  15 tools (shop data + RAG)     │    │
│  │ agents/<team> YAML + skills          │      │  resources: knowledge docs      │    │
│  │ llm.py runner.py (Gemini, fallback)  │      │  prompts: agent skills          │    │
│  └───────────────┬──────────────────────┘      └───────┬─────────────────────────┘    │
│                  │                                      │  /mcp (Streamable HTTP, auth)│
│  ┌───────────────▼──────────── app/rag ─────────────────▼─────────┐                    │
│  │ BM25 + Chroma (Gemini embeddings) → reciprocal rank fusion      │                   │
│  │ corpus: backend/knowledge/*.md + past insight reports           │                   │
│  └─────────────────────────────────────────────────────────────────┘                   │
└───────────────────────────────────────────────────────────────────────────────────────┘
```

---

## 3. Why LangGraph (and where LangChain fits)

| Need in Kraftly | LangGraph gives |
|---|---|
| A supervisor that calls several specialists | `StateGraph` with conditional edges (routing) |
| Independent specialists at the same time | fan-out to several nodes, automatic fan-in before the next node |
| A team inside the team (planner → cost accountant) | compiled **sub-graphs** |
| Shared, typed state between agents | `TypedDict` state with reducers (`outputs` merged, `models` appended) |
| Tool-using agents | LangChain `create_agent` (a ReAct agent that runs on LangGraph) |
| Future: pause for the owner, resume later | checkpointers and interrupts (human-in-the-loop) |

LangChain supplies the building blocks (Gemini chat models and embeddings, tools, retrievers, text splitters, rate
limiter); LangGraph orchestrates them.

---

## 4. Agent layer

### 4.1 Teams, personas and skills

```
backend/app/ai/agents/
├── _shared_skills/output_rules.md          # every agent: exact numbers only, rupee format, JSON only
├── inventory_team/  config/agents.yaml  config/tasks.yaml  skills/stock_status_rules.md, demand_classification.md
├── audit_team/      …                                       skills/anomaly_checks.md
├── purchasing_team/ …                                       skills/reorder_quantity_rules.md, costing_rules.md
├── reporting_team/  …                                       skills/report_style_guide.md
├── chat_team/       config: chat_supervisor + 5 specialists skills/answering_guidelines.md
├── base.py          # AgentSpec, prompt building, run_agent()
└── teams.py         # the catalogue: agent → task → skills → MCP tools → output model
```

`run_agent(spec, inputs, llm)` builds:
* **system prompt** = role + goal + backstory (YAML, `{placeholders}` filled) + skills + retrieved knowledge (RAG);
* **task message** = task description with the exact facts + expected output + the output **JSON schema**;
* runs a **ReAct agent** (`create_agent`) with the agent's MCP tools, or a single LLM call when it needs no tools;
* validates the final JSON against the Pydantic output model.

### 4.2 Insights graph (`graphs/insights_graph.py`)

| Node | Kind | What it does |
|---|---|---|
| `prepare` | code | builds the facts pack (KPIs, categories, designs of interest, reorder baseline, anomaly candidates, customers/regions/dealers) and retrieves knowledge for each specialist |
| `supervisor` | orchestrator | dispatches `stock_analyst` + `demand_analyst` (+ `stock_auditor` only when there are unusual entries) in parallel |
| `stock_analyst` | ReAct agent | stock position (sold out, low, dead, category notes) |
| `demand_analyst` | ReAct agent | high / low demand with numbers, seasonal and trend notes |
| `stock_auditor` | ReAct agent | which rule-detected anomalies matter and what to check |
| `purchasing_team` | sub-graph | `procurement_planner` → `cost_accountant` (calls `calculate_purchase_cost`); code then builds the purchase plan |
| `report_writer` | LLM agent | headline, conclusion, actions, money / customers view, risks |
| `save` | code | stores the run; adds the report to RAG memory |

Each specialist node runs inside `run_agent_step`: job progress, model fallback, retries on invalid JSON, cooldowns,
and a rule-based fallback with exact numbers. Tool calls stream to the UI ("Looking up design details…").

The supervisor's routing is deterministic on purpose: on the Gemini free tier the LLM budget is better spent on the
specialists' analysis than on deciding a route that the data already decides.

### 4.3 Chat graph (`graphs/chat_graph.py`)

1. **Instant answers** (code, < 1 s) for common questions: restock budget, profit by category, today's sales, sold out…
2. Otherwise the **chat supervisor** routes: keyword rules first (a label → inventory; GST / hallmark / Kundan /
   festival → knowledge; restock / dealer → purchasing; profit / customer / city → sales); when unsure, an **LLM router**
   returns a typed `RouteDecision`.
3. The chosen **specialist** answers with its own MCP tools and the shop snapshot; the knowledge and purchasing
   specialists also get retrieved passages, and knowledge answers list their sources.

---

## 5. MCP (Model Context Protocol)

`app/mcp_server/server.py` builds a low-level MCP server **`kraftly-shop`**.

* **Tools:** the 14 read-only shop tools (`app/ai/tools.py`, each with a Pydantic argument schema exported as JSON
  Schema) + `search_knowledge` (RAG).
* **Resources:** `kraftly://knowledge/<file>.md`, the knowledge documents.
* **Prompts:** every skill file, so another assistant can adopt the same rules.

| Transport | Used by | How |
|---|---|---|
| In-memory | the in-app agents (default) | `mcp.shared.memory` session → `langchain-mcp-adapters` converts MCP tools to LangChain tools |
| Streamable HTTP `/mcp` | external clients, a separate MCP container | `StreamableHTTPSessionManager` (stateless, JSON), bearer token = `MCP_API_KEY` or a Kraftly login token |
| stdio | Claude Desktop and similar | `python -m app.mcp_server` |

`MCP_CLIENT_MODE=http` + `MCP_URL` makes the agents use a remote MCP server instead (same code path, different
transport).

---

## 6. RAG

| Stage | Implementation |
|---|---|
| Corpus | `backend/knowledge/*.md` (7 documents) + one document per finished insights report |
| Split | `MarkdownHeaderTextSplitter` (title / section) → `RecursiveCharacterTextSplitter` (900 chars, 120 overlap) |
| Index 1 | **BM25** (`rank-bm25`): exact terms such as HUID, 916, Pitru Paksha, CGST |
| Index 2 | **Chroma** vector store, cosine, **Gemini embeddings** `models/gemini-embedding-001`, persisted in `data/rag/`; re-embedded only when the corpus or model changes (fingerprint) |
| Fusion | **Reciprocal Rank Fusion** (k = 60) of both rankings → top-k with source, section and which retriever matched |
| Fallback | no key / mock / quota → local hashing embeddings (no network) + BM25 |

Consumers: knowledge specialist (answers + cites), purchasing specialist, insights specialists (role-specific queries,
e.g. the demand analyst asks about the upcoming season), and the `search_knowledge` MCP tool.

---

## 7. Models and resilience (`ai/llm.py`, `ai/runner.py`)

* `primary` (deep analysis), `fallback`, `chat` (fast) Gemini models via `ChatGoogleGenerativeAI`, each with an
  `InMemoryRateLimiter` sized to its free-tier RPM.
* Errors are classified (quota / daily quota / overload / auth); MCP task-group `ExceptionGroup`s are unwrapped first.
  The failing model cools down (65 s, 10 min, until the Pacific-time quota reset) and the next model is tried.
* Only one insights run at a time (`AI_LOCK`); chat never waits for it.

---

## 8. Data, API and frontend

Unchanged from the original: SQLite via SQLAlchemy 2 (designs, stock movements, bills, customers, dealers, purchase
plans, insight runs, chat), FastAPI routes under `/api/v1`, Server-Sent Events for live updates, and the React +
Mantine frontend. The settings page now also shows the agent orchestration, RAG index and MCP endpoint status.

---

## 9. Testing

* 40 backend tests (SQLite per test, AI in mock mode, in-memory vector store).
* `test_langgraph_agents.py` runs the real graphs with a **scripted fake chat model**: supervisor fan-out, ReAct tool
  calls through MCP (`get_label_details`, `calculate_purchase_cost`), the purchasing sub-graph, chat routing (rules and
  LLM router), RAG citations, report memory and the authenticated `/mcp` endpoint.

---

## 10. Path to Azure

| Concern | Plan |
|---|---|
| Hosting | Azure Container Apps (API + static frontend), or App Service for the API and Static Web Apps for the UI |
| MCP | same container at `/mcp`, or a second Container App with `MCP_CLIENT_MODE=http` |
| Database | Azure Database for PostgreSQL (SQLAlchemy URL change) |
| Vector store | Azure AI Search (LangChain retriever swap) or Chroma on an Azure Files volume |
| Secrets | Key Vault / Container Apps secrets for `GEMINI_API_KEY`, `JWT_SECRET`, `MCP_API_KEY` |
| Observability | Application Insights; LangSmith tracing optional |
