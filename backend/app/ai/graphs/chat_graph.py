"""Chat: a LangGraph supervisor that routes each question to one specialist agent.

    START ──► chat_supervisor ──┬──► inventory_specialist  (stock, labels, demand)          ─┐
              (keyword rules,   ├──► sales_specialist      (profit, sales, customers, regions)├──► END
               LLM when unsure) ├──► purchasing_specialist (restock, budget, costs, dealers)  │
                                ├──► knowledge_specialist  (RAG: trade knowledge + app guide) │
                                └──► general_assistant     (snapshot only)                   ─┘

Specialists are ReAct agents whose tools come from the shop MCP server; the knowledge specialist also gets the
retrieved passages (RAG) in its prompt and cites them. Common questions never reach this graph: they are
answered instantly from data (app/ai/instant_answers.py).
"""
from __future__ import annotations

import json
import re
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph

from app.ai.agents.base import run_agent
from app.ai.agents.teams import CHAT_SPECIALISTS, CHAT_SUPERVISOR, RouteDecision
from app.ai.outputs import ChatAnswer
from app.core.config import get_settings
from app.rag.knowledge import get_kb

LABEL_RE = re.compile(r"\b[A-Za-z]{1,5}-\d{2,}\b")
RULES: list[tuple[str, tuple[str, ...]]] = [
    ("knowledge", ("gst", "hallmark", "huid", "purity", "karat", "carat", "22k", "18k", "24k", "916", "925",
                   "kundan", "polki", "jadau", "american diamond", " ad ", "imitation", "oxidised", "oxidized",
                   "one gram", "festival", "dhanteras", "akshaya", "pitru", "shraddh", "wedding season",
                   "how do i", "how to use", "what is", "what does", "meaning", "kya hota", "kaise", "policy")),
    ("purchasing", ("restock", "reorder", "re-order", "purchase", "buy", "budget", "order more", "dealer",
                    "supplier", "vendor", "karigar", "kharid")),
    ("sales", ("profit", "revenue", "sales", "sold", "margin", "earn", "customer", "city", "state", "country",
               "payment", "upi", "trend", "compare", "munafa", "bikri")),
    ("inventory", ("stock", "sold out", "low", "dead", "design", "label", "selling", "demand", "pieces", "inventory")),
]


class ChatState(TypedDict, total=False):
    question: str
    history: list[str]
    role: str
    snapshot: dict[str, Any]
    route: str
    route_reason: str
    answer: dict


def rule_route(question: str) -> str | None:
    q = f" {question.lower()} "
    if LABEL_RE.search(question):
        return "inventory"
    for route, words in RULES:
        if any(w in q for w in words):
            return route
    return None


def _inputs(state: ChatState) -> dict:
    from app.core.clock import today

    snap = state["snapshot"]
    return {"shop_name": snap.get("shop", "the shop"), "user_role": state.get("role", "owner"),
            "today": str(today()), "question": state["question"],
            "chat_history": "\n".join(state.get("history") or []) or "(none)",
            "shop_snapshot": json.dumps(snap, default=str, ensure_ascii=False, separators=(",", ":"))}


def build_chat_graph(llm, callbacks: list | None = None):
    cb = callbacks or []

    async def chat_supervisor(state: ChatState) -> dict:
        route = rule_route(state["question"])
        if route:
            return {"route": route, "route_reason": "keyword rules"}
        if not get_settings().CHAT_ROUTER_LLM:
            return {"route": "general", "route_reason": "default"}
        try:
            decision = await run_agent(CHAT_SUPERVISOR, _inputs(state), llm, callbacks=cb)
            return {"route": decision.route, "route_reason": decision.reason or "LLM router"}
        except Exception:  # noqa: BLE001 - a routing hiccup should not lose the answer
            return {"route": "general", "route_reason": "router fallback"}

    def make_specialist(route: str):
        spec = CHAT_SPECIALISTS[route]

        async def specialist(state: ChatState) -> dict:
            knowledge = None
            hits = []
            if route in ("knowledge", "purchasing"):
                kb = get_kb()
                hits = kb.search(state["question"], k=4 if route == "knowledge" else 2)
                knowledge = "\n\n".join(f"[{n}] {h.title} › {h.section} ({h.source})\n{h.text}"
                                        for n, h in enumerate(hits, start=1)) or None
            ans: ChatAnswer = await run_agent(spec, _inputs(state), llm, knowledge=knowledge, callbacks=cb)
            if route == "knowledge" and hits:  # deterministic source list under the answer
                srcs = list(dict.fromkeys(h.source for h in hits))
                ans.answer_markdown = ans.answer_markdown.rstrip() + "\n\n_Sources: " + ", ".join(srcs) + "_"
            return {"answer": ans.model_dump()}

        return specialist

    g = StateGraph(ChatState)
    g.add_node("chat_supervisor", chat_supervisor)
    for route in CHAT_SPECIALISTS:
        g.add_node(f"{route}_specialist", make_specialist(route))
        g.add_edge(f"{route}_specialist", END)
    g.add_edge(START, "chat_supervisor")
    g.add_conditional_edges("chat_supervisor", lambda s: f"{s['route']}_specialist",
                            [f"{r}_specialist" for r in CHAT_SPECIALISTS])
    return g.compile(name="chat_supervisor")


async def answer_question(llm, callbacks, *, question: str, history: list[str], role: str,
                          snapshot: dict) -> tuple[ChatAnswer, str]:
    result = await build_chat_graph(llm, callbacks).ainvoke(
        {"question": question, "history": history, "role": role, "snapshot": snapshot},
        config={"callbacks": callbacks, "recursion_limit": 12})
    return ChatAnswer.model_validate(result["answer"]), result["route"]


__all__ = ["answer_question", "build_chat_graph", "rule_route", "RouteDecision"]
