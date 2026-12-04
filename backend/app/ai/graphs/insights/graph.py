"""Insights: a hub-and-spoke LangGraph (orchestrator-worker).

    START ─► prepare ─► supervisor ─┬─Send─► stock_analyst ───┐
                         (hub)      ├─Send─► demand_analyst ──┤  analysis (parallel)
                           ▲        ├─Send─► stock_auditor ───┤
                           │        ├──────► purchasing_team ─┤  sub-graph: planner -> cost accountant
                           │        ├──────► report_writer ───┤
                           │        └──────► save ─► END      │
                           └──── every worker reports back ───┘

* prepare     builds the exact facts pack (code) and retrieves knowledge for each specialist (RAG).
* supervisor  the hub: looks at what is done and dispatches the next worker(s); see nodes.supervisor.
* workers     specialist agents (LangChain create_agent with MCP tools and typed output). They never call each
              other: each reports back to the supervisor.
* save        stores the run and adds the report to the knowledge base.

The graph is compiled once; per-run identifiers travel as runtime context (InsightsContext).
"""
from __future__ import annotations

from langgraph.graph import END, START, StateGraph

from app.ai.graphs.insights.nodes import WORKERS, assign_workers, prepare, save, supervisor
from app.ai.graphs.insights.state import InsightsContext, InsightsState


def build_insights_graph(checkpointer=None):
    g = StateGraph(InsightsState, context_schema=InsightsContext)
    g.add_node("prepare", prepare)
    g.add_node("supervisor", supervisor)
    for name, worker in WORKERS.items():
        g.add_node(name, worker)
        g.add_edge(name, "supervisor")            # spokes always return to the hub
    g.add_node("save", save)
    g.add_edge(START, "prepare")
    g.add_edge("prepare", "supervisor")
    g.add_conditional_edges("supervisor", assign_workers, [*WORKERS, "save"])
    g.add_edge("save", END)
    return g.compile(name="insights_supervisor", checkpointer=checkpointer)


graph = build_insights_graph()          # no checkpointer: LangGraph Studio / `langgraph dev` bring their own

_durable: dict[int, object] = {}


def durable_graph():
    """The same graph with the Postgres checkpointer (one per database)."""
    from app.ai.graphs import checkpoints

    saver = checkpoints.saver()
    if id(saver) not in _durable:
        _durable[id(saver)] = build_insights_graph(checkpointer=saver)
    return _durable[id(saver)]


def run_insights(run_id: int, job_id: str, user_id: int | None, period_type: str, anchor: str,
                 resume: bool = False) -> int:
    """Run the graph. With checkpoints on, every finished step is saved; resume=True continues a saved run
    from where it stopped (a run with nothing saved yet starts from the beginning)."""
    from app.ai.graphs import checkpoints

    context = InsightsContext(run_id=run_id, job_id=job_id, user_id=user_id)
    start = {"period_type": period_type, "anchor": anchor, "outputs": {}, "models": []}
    if not checkpoints.enabled():
        graph.invoke(start, context=context, config={"recursion_limit": 30})
        return run_id
    config = {"recursion_limit": 30, "configurable": {"thread_id": checkpoints.thread_id(run_id)}}
    g = durable_graph()
    if not (resume and checkpoints.pending(run_id)):
        checkpoints.forget(run_id)            # a fresh start never mixes with an old thread
    else:
        start = None                          # None = continue from the last checkpoint
    # default durability ("async"): each step is saved while the next one starts, so a hard stop can repeat at
    # most the last step. ("sync" is passed down to the nested agents, which don't checkpoint, and breaks them.)
    g.invoke(start, context=context, config=config)
    checkpoints.forget(run_id)                # saved in insight_runs; the graph state is not needed any more
    return run_id
