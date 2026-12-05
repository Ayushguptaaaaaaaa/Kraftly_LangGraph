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
2. **Hub and spoke.** A supervisor (the hub) decides which specialist agents (the spokes) run; specialists never call
   each other and always report back to the supervisor. Each specialist has a persona (YAML), skills (`SKILL.md`), a
   narrow set of MCP tools and a typed output (Pydantic).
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
│  routes → services (exact numbers) → SQLAlchemy → PostgreSQL                          │
│  jobs: insights run / chat answer (background threads)                                │
│                                                                                       │
│  ┌─────────────── app/ai ───────────────┐      ┌──────── app/mcp_server ─────────┐    │
│  │ graphs/insights  (LangGraph hub)     │ MCP  │ kraftly-shop (FastMCP)          │    │
│  │ graphs/chat      (supervisor agent)  │◄────►│  17 tools (shop data + RAG)     │    │
│  │ agents/<team> YAML + SKILL.md skills │      │  resources: knowledge docs      │    │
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
| A supervisor that dispatches specialists and gets their results back | `StateGraph`: workers have an edge back to the hub; a conditional edge out of the hub |
| Independent specialists at the same time | `Send` (orchestrator-worker): one worker per `Send`, all in the same step, then back to the hub |
| A team inside the team (planner → cost accountant) | a compiled **sub-graph** invoked by a worker |
| Shared, typed state between agents | `TypedDict` state with reducers (`outputs` merged, `models` appended) |
| Per-run dependencies (run id, job id, model) kept out of the state | runtime **context** (`context_schema`, `Runtime`) |
| Tool-using agents with typed answers | LangChain `create_agent` + `ToolStrategy` structured output (runs on LangGraph) |
| A chat supervisor that asks other agents | the **subagents-as-tools** pattern: specialists wrapped as tools of a `create_agent` supervisor, context via `ToolRuntime` |
| Future: pause for the owner, resume later | checkpointers and interrupts (human-in-the-loop) |

LangChain supplies the building blocks (Gemini chat models and embeddings, tools, retrievers, text splitters, rate
limiter); LangGraph orchestrates them.

---

## 4. Agent layer

### 4.1 Teams, personas and skills

```
backend/app/ai/agents/
├── _shared/skills/output-rules/SKILL.md          # every agent: exact numbers only, rupee format, plain words
├── inventory_team/  config/agents.yaml  config/tasks.yaml
│                    skills/stock-status-rules/SKILL.md, skills/demand-classification/SKILL.md
├── audit_team/      …  skills/anomaly-checks/SKILL.md
├── purchasing_team/ …  skills/reorder-quantity-rules/SKILL.md, skills/costing-rules/SKILL.md
├── reporting_team/  …  skills/report-style-guide/SKILL.md
├── chat_team/       config: personal_accountant, chat_supervisor + 4 specialists; skills: answering-guidelines, accountant-reasoning
├── skills.py        # SKILL.md loader: YAML frontmatter (name = folder name, description), validated at load
├── factory.py       # AgentSpec → ChatPromptTemplate → create_agent(..., response_format=ToolStrategy(Model))
└── registry.py      # the catalogue: agent → task → skills → MCP tools → output model
```

Skills use the **Agent Skills** layout: one folder per skill with a `SKILL.md` whose frontmatter has a lowercase-hyphen
`name` (same as the folder) and a `description` saying when it applies; the body holds the rules. The same skills are
published as MCP prompts.

`run_agent(spec, inputs, llm)`:
* **prompt** = `ChatPromptTemplate` built from the YAML: system = role + goal + backstory + `{skills}` + `{knowledge}`
  (RAG), human = task description with the exact facts + expected output. Skills and knowledge are template variables,
  so their text is never parsed for placeholders; a missing input raises immediately;
* **agent** = `create_agent(model, mcp_tools, system_prompt, response_format=ToolStrategy(OutputModel))`: the model
  calls its MCP tools as needed and finishes by "calling" the output schema; LangChain validates it (and sends a
  validation error back for one correction), and the result is `structured_response`, a Pydantic object.

### 4.2 Insights graph (`graphs/insights/`): orchestrator-worker hub

```
START ─► prepare ─► supervisor ─┬─Send─► stock_analyst ───┐
                     (hub)      ├─Send─► demand_analyst ──┤  analysis (parallel)
                       ▲        ├─Send─► stock_auditor ───┤
                       │        ├──────► purchasing_team ─┤  sub-graph: planner → cost accountant
                       │        ├──────► report_writer ───┤
                       │        └──────► save ─► END      │
                       └──── every worker reports back ───┘
```

| Node | Kind | What it does |
|---|---|---|
| `prepare` | code | builds the facts pack (KPIs, categories, designs of interest, reorder baseline, anomaly candidates, customers/regions/dealers) and retrieves knowledge for each specialist |
| `supervisor` | hub | looks at what is done and dispatches the next worker(s): analysts in parallel (the auditor only when there are unusual entries), then purchasing, then the report, then save |
| `stock_analyst` | agent | stock position (sold out, low, dead, category notes) |
| `demand_analyst` | agent | high / low demand with numbers, seasonal and trend notes |
| `stock_auditor` | agent | which rule-detected anomalies matter and what to check |
| `purchasing_team` | sub-graph | `procurement_planner` → `cost_accountant` (calls `calculate_purchase_cost`); code then builds the purchase plan |
| `report_writer` | agent | headline, conclusion, actions, money / customers view, risks |
| `save` | code | stores the run; adds the report to RAG memory |

Files: `state.py` (state, reducers, `InsightsContext`, progress steps), `nodes.py` (hub and workers),
`purchasing.py` (sub-graph), `graph.py` (wiring, compiled once). Run identifiers travel as runtime context, not state.
Each worker runs inside `run_agent_step`: job progress, model fallback, a retry on unusable output, cooldowns, and a
rule-based fallback with exact numbers. Tool calls stream to the UI ("Looking up design details…").

The supervisor's routing is rule-based on purpose: the data already decides the order, so on the Gemini free tier the
LLM budget goes to the workers' analysis rather than to choosing a route.

### 4.3 Chat (`graphs/chat/`): one accountant agent (default), or a supervisor with specialists

```
question + conversation + shop snapshot ─► personal_accountant (create_agent) ─► ChatAnswer
                                              │  ▲
                                              ▼  │   MCP tools, only when the snapshot doesn't hold the answer:
                                           tools     several per round, at most 2 rounds
```

1. **AI first.** Every question goes to the `personal_accountant` agent (`accountant.py`) with the shop snapshot, the
   last messages of the conversation and the `accountant-reasoning` skill: what "lowest selling" vs "low stock" mean,
   how to explain *why* (season, price point, availability, trend, material), sell-through, days of cover, turnover,
   GMROI, and how to handle corrections. "Why / should / season / GST" questions get 3 knowledge passages up front.
2. It answers from the snapshot in one model call when it can; otherwise it calls tools such as
   `rank_designs_by_sales` (either end, unsold designs included, per category), `get_label_details` or
   `get_inventory_health`. If it reaches its step limit, one last call answers from the tool results it already has.
3. **Rule-based answers** (`instant_answers.py`, exact numbers) are the backup when the AI is unavailable, over quota or
   the plan's AI answers are used up, and they say so. They never answer a "why" with an unrelated list.
   `CHAT_INSTANT_ANSWERS=true` puts them first again for common questions.

Why one agent: with a supervisor, each question took a supervisor call, a specialist's tool rounds and a second
supervisor call. On the free-tier model that cost seconds per hop, sometimes looped past the step limit, and the
specialist never saw the conversation. The **team mode** (`CHAT_AGENT_MODE=team`) keeps the subagents-as-tools design:
`chat_supervisor` asks `ask_inventory_agent` / `ask_sales_agent` / `ask_purchasing_agent` / `ask_knowledge_agent`
(`specialists.py`), with per-question data in a `ChatContext` read through `ToolRuntime`.

---

## 5. MCP (Model Context Protocol)

`app/mcp_server/` is an MCP server **`kraftly-shop`** built with the official Python SDK's **FastMCP**:

| File | Primitive | Contents |
|---|---|---|
| `tools.py` | tools (model-controlled) | 14 read-only shop tools + `search_knowledge` (RAG). Typed functions: the signature (with `Annotated` field descriptions and `Literal` choices) is the input schema, the docstring the description. Marked `readOnlyHint`. Blocking work runs in a worker thread. Errors are raised and returned as MCP `isError` results |
| `resources.py` | resources (application-controlled) | `kraftly://knowledge/<file>.md`, the knowledge documents |
| `prompts.py` | prompts (user-controlled) | every agent skill (`SKILL.md`) |
| `server.py` | | `build_server()` registers all three; `get_server()` is the shared in-process instance |
| `http.py` | | Streamable HTTP at `/mcp`: stateless, JSON responses, bearer token, DNS-rebinding protection (`MCP_ALLOWED_HOSTS`) |
| `__main__.py` | | stdio: `python -m app.mcp_server` |

| Transport | Used by | How |
|---|---|---|
| In-memory | the in-app agents (default) | `mcp.shared.memory` session → `langchain-mcp-adapters` converts MCP tools to LangChain tools |
| Streamable HTTP `/mcp` | external clients, a separate MCP container | FastMCP session manager (stateless, JSON), bearer token = `MCP_API_KEY` or a Kraftly login token |
| stdio | Claude Desktop and similar | `python -m app.mcp_server` |

`MCP_CLIENT_MODE=http` + `MCP_URL` makes the agents use a remote MCP server instead (same code path, different
transport).

---

## 6. RAG (`app/rag/`)

| Stage | Module | Implementation |
|---|---|---|
| Load + split | `ingest.py` | `backend/knowledge/*.md` (7 documents) → `MarkdownHeaderTextSplitter` (title / section metadata) → `RecursiveCharacterTextSplitter` (1000 chars, 200 overlap); one document per finished insights report |
| Embed | `embeddings.py` | Gemini `models/gemini-embedding-001`; local hashing embeddings offline |
| Store | `vectorstore.py` | **Chroma**, cosine, persisted in `data/rag/<provider>/`; re-embedded only when the corpus or model changes (fingerprint) |
| Retrieve | `retriever.py` | `KeywordRetriever` (**BM25**: exact terms such as HUID, 916, Pitru Paksha, CGST) and `HybridRetriever`, both LangChain `BaseRetriever`s; **Reciprocal Rank Fusion** (k = 60) of BM25 and vector rankings; each result carries its score and which retrievers matched |
| Serve | `knowledge_base.py` | `KnowledgeBase`: loads the corpus, builds the index in the background at startup, adds reports as they finish, `as_retriever()`, `search()`, `context()` (numbered passages to cite) |

Two retrieval styles are used, as in the LangChain RAG guide: **2-step RAG** (retrieve, then the agent answers with the
passages in its prompt: insights specialists, knowledge and purchasing specialists) and **agentic RAG** (the
`search_knowledge` MCP tool, which an agent calls when it decides it needs to).

---

## 7. Models and resilience (`ai/llm.py`, `ai/runner.py`)

* `primary` (deep analysis), `fallback`, `chat` (fast) Gemini models via `ChatGoogleGenerativeAI`, each with an
  `InMemoryRateLimiter` sized to its free-tier RPM.
* Errors are classified (quota / daily quota / overload / auth); MCP task-group `ExceptionGroup`s are unwrapped first.
  The failing model cools down (65 s, 10 min, until the Pacific-time quota reset) and the next model is tried.
* Only one insights run at a time (`AI_LOCK`); chat never waits for it.

---

## 8. Data, API and frontend

PostgreSQL via SQLAlchemy 2 and psycopg 3, schema managed by Alembic migrations (designs, stock movements, bills, customers, dealers, purchase
plans, insight runs, chat), FastAPI routes under `/api/v1`, Server-Sent Events for live updates, and the React +
Mantine frontend. The settings page now also shows the agent orchestration, RAG index and MCP endpoint status.

---

## 9. Testing

* 52 backend tests on PostgreSQL (a throwaway schema per run, emptied before each test; AI in mock mode,
  in-memory vector store). `test_platform.py` checks that migrations match the models, the health probes, request ids
  and the production settings guard.
* `test_langgraph_agents.py` runs the real agents with a **scripted fake chat model** that answers through
  structured-output tool calls: the insights hub with parallel workers, tool calls through MCP (`get_label_details`,
  `calculate_purchase_cost`), the purchasing sub-graph, the chat supervisor calling one or two specialists as tools, RAG
  citations, report memory, the skills format and the authenticated `/mcp` endpoint (tools, resources, prompts,
  `isError`).
* `backend/langgraph.json` exposes the insights graph and the purchasing team for LangGraph Studio (`langgraph dev`).

---

## 10. Path to Azure

| Concern | Plan |
|---|---|
| Hosting | Azure Container Apps (API + static frontend), or App Service for the API and Static Web Apps for the UI |
| MCP | same container at `/mcp` (add the app's host to `MCP_ALLOWED_HOSTS`), or a second Container App with `MCP_CLIENT_MODE=http` |
| Database | PostgreSQL on Neon (free tier); Alembic migrations run at startup |
| Vector store | Azure AI Search (LangChain retriever swap) or Chroma on an Azure Files volume |
| Secrets | Key Vault / Container Apps secrets for `GEMINI_API_KEY`, `JWT_SECRET`, `MCP_API_KEY` |
| Observability | Application Insights; LangSmith tracing optional |
