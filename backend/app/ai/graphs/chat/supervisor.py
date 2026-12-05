"""Chat: a supervisor agent (hub) that calls specialist agents (spokes) as tools.

    question ─► chat_supervisor ─┬─► ask_inventory_agent  ─┐
                (create_agent)   ├─► ask_sales_agent      ─┤  each specialist answers with its own MCP
                    ▲            ├─► ask_purchasing_agent ─┤  tools and returns to the supervisor
                    │            └─► ask_knowledge_agent  ─┤  (several at once when a question spans areas)
                    └──────────────────────────────────────┘
               supervisor writes the final ChatAnswer (structured output)

The supervisor answers greetings and snapshot questions itself. Common questions never get here: they are
answered instantly from data (app/ai/instant_answers.py).
"""
from __future__ import annotations

import json

from app.ai.agents.factory import create_specialist, render_messages
from app.ai.agents.registry import AGENT_LABEL, CHAT_SPECIALISTS, CHAT_SUPERVISOR
from app.ai.graphs.chat.specialists import SPECIALIST_TOOLS, ChatContext
from app.ai.outputs import ChatAnswer


def build_chat_supervisor(llm, system_prompt):
    """The hub agent: a LangChain agent whose tools are the specialist agents."""
    return create_specialist(CHAT_SUPERVISOR, llm, SPECIALIST_TOOLS, system_prompt, context_schema=ChatContext)


def chat_inputs(*, question: str, history: list[str], role: str, snapshot: dict) -> dict:
    from app.core.clock import today

    return {"shop_name": snapshot.get("shop", "the shop"), "user_role": role, "today": str(today()),
            "question": question, "chat_history": "\n".join(history or []) or "(none)",
            "shop_snapshot": json.dumps(snapshot, default=str, ensure_ascii=False, separators=(",", ":"))}


def agents_label(consulted: list[str]) -> str:
    """'Sales agent', 'Sales agent + Purchasing agent', or 'Accountant' when the supervisor (or the single
    accountant agent) answered alone."""
    names = [n for n in CHAT_SPECIALISTS if n in consulted]   # fixed order: parallel calls finish in any order
    return " + ".join(AGENT_LABEL[n] for n in names) if names else AGENT_LABEL["supervisor"]


async def answer_question(llm, callbacks, *, question: str, history: list[str], role: str,
                          snapshot: dict) -> tuple[ChatAnswer, list[str]]:
    """Returns (answer, specialists consulted)."""
    inputs = chat_inputs(question=question, history=history, role=role, snapshot=snapshot)
    ctx = ChatContext(llm=llm, inputs=inputs, callbacks=callbacks)
    system, *task = render_messages(CHAT_SUPERVISOR, inputs)
    agent = build_chat_supervisor(llm, system)
    result = await agent.ainvoke({"messages": task}, context=ctx,
                                 config={"callbacks": callbacks, "run_name": "chat_supervisor",
                                         "recursion_limit": CHAT_SUPERVISOR.recursion_limit})
    answer = result.get("structured_response")
    if not isinstance(answer, ChatAnswer):
        raise ValueError("chat supervisor returned no ChatAnswer")
    # keep a specialist's table / chart if the supervisor did not carry it over
    for a in ctx.answers:
        answer.table = answer.table or a.table
        answer.chart = answer.chart or a.chart
    if ctx.sources:   # deterministic source list under knowledge answers
        srcs = ", ".join(dict.fromkeys(s for s in ctx.sources if s))
        answer.answer_markdown = f"{answer.answer_markdown.rstrip()}\n\n_Sources: {srcs}_"
    return answer, ctx.consulted
