"""Chat: one accountant agent with every data tool (the default; CHAT_AGENT_MODE=team uses the supervisor).

    question + conversation + shop snapshot ─► personal_accountant (create_agent) ─► ChatAnswer
                                                  │  ▲
                                                  ▼  │  MCP data tools / knowledge search, only when the
                                               tools    snapshot does not already hold the answer

Why not the supervisor here: on a small free-tier model every extra agent hop costs seconds, and passing the
question from a supervisor to a specialist loses the conversation. One agent that sees the whole snapshot and the
chat so far answers most questions in a single model call and still looks things up when needed. The insights
report keeps its team of specialists, where the work really splits.
"""
from __future__ import annotations

import asyncio
import logging

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langgraph.errors import GraphRecursionError

from app.ai.agents.factory import create_specialist, render_messages
from app.ai.agents.registry import CHAT_ACCOUNTANT
from app.ai.graphs.chat.supervisor import chat_inputs
from app.ai.outputs import ChatAnswer

log = logging.getLogger("app.ai.chat")

# trade-knowledge passages are fetched up front for these (saves a tool round); the agent can still search
KNOWLEDGE_WORDS = ("why", "should", "how ", "season", "festival", "wedding", "diwali", "gst", "hallmark", "huid",
                   "purity", "karat", "carat", "imitation", "kundan", "polki", "advice", "suggest", "improve",
                   "kyun", "kya karu", "tips", "strategy", "plan")


async def answer_as_accountant(llm, callbacks, *, question: str, history: list[str], role: str,
                               snapshot: dict) -> tuple[ChatAnswer, list[str]]:
    """Returns (answer, ["accountant"])."""
    knowledge, sources = None, []
    q = f" {question.lower()} "
    if any(w in q for w in KNOWLEDGE_WORDS):
        from app.rag import format_docs, get_kb

        try:
            docs = await asyncio.to_thread(get_kb().search, question, 3)
            knowledge = format_docs(docs) or None
            sources = [d.metadata.get("source", "") for d in docs]
        except Exception:  # noqa: BLE001 - knowledge is a bonus; the shop's numbers still answer
            knowledge = None
    inputs = chat_inputs(question=question, history=history, role=role, snapshot=snapshot)
    answer = await _run(inputs, llm, knowledge, callbacks)
    if sources and "[" in answer.answer_markdown:   # it cited a passage: say which files
        srcs = ", ".join(dict.fromkeys(s for s in sources if s))
        answer.answer_markdown = f"{answer.answer_markdown.rstrip()}\n\n_Sources: {srcs}_"
    return answer, ["accountant"]


async def _run(inputs: dict, llm, knowledge: str | None, callbacks: list | None) -> ChatAnswer:
    """Run the accountant, keeping every step. A small model sometimes keeps calling tools; when it reaches the
    step limit it answers from what it has already looked up instead of the whole answer being lost."""
    from app.ai.mcp_client import shop_tools

    spec = CHAT_ACCOUNTANT
    system, *task = render_messages(spec, inputs, knowledge)
    config = {"run_name": spec.agent, "tags": [spec.team, spec.agent], "recursion_limit": spec.recursion_limit}
    if callbacks:
        config["callbacks"] = callbacks
    state: dict = {"messages": task}
    async with shop_tools(spec.tools) as tools:
        agent = create_specialist(spec, llm, tools, system)
        try:
            async for step in agent.astream({"messages": task}, config=config, stream_mode="values"):
                state = step   # keep the latest state: on the step limit it still holds every tool result
        except GraphRecursionError:
            log.warning("Chat accountant hit its step limit after %s; answering from what it found",
                        _tools_called(state.get("messages", [])))
            return await _answer_now(llm, system, state.get("messages", task), config)
    log.info("Chat accountant used tools: %s", _tools_called(state.get("messages", [])) or "none")
    output = state.get("structured_response")
    if not isinstance(output, ChatAnswer):
        return await _answer_now(llm, system, state.get("messages", task), config)
    return output


def _tools_called(messages) -> list[str]:
    return [c["name"] for m in messages if isinstance(m, AIMessage) for c in (m.tool_calls or [])]


async def _answer_now(llm, system, messages, config) -> ChatAnswer:
    """One last model call with no tools: the question and everything the tools returned, then the answer."""
    found = "\n\n".join(f"{m.name}: {str(m.content)[:3000]}" for m in messages if isinstance(m, ToolMessage))
    task = [m for m in messages if isinstance(m, HumanMessage)][:1]
    prompt = [system, *task, HumanMessage(content=(
        "You have looked up enough. Do not call any more tools. Using the snapshot and these tool results, "
        "answer the question now as the shop's accountant.\n\n" + (found or "(no tool results)")))]
    structured = llm.with_structured_output(ChatAnswer)
    return await structured.ainvoke(prompt, config={k: v for k, v in config.items() if k != "recursion_limit"})

