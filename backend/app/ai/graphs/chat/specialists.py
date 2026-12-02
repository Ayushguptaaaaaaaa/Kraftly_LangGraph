"""The chat specialists, exposed to the chat supervisor as tools ("subagents as tools").

Each tool runs one specialist agent (its own MCP tools, skills and structured output) on a self-contained request
written by the supervisor, and returns the specialist's answer to the supervisor. Shared, per-question data (the
model, the shop snapshot, what was consulted) comes from the runtime context, not from the model's arguments.
"""
import asyncio
from dataclasses import dataclass, field
from typing import Annotated, Any

from langchain.tools import ToolRuntime, tool
from langchain_core.tools import BaseTool

from app.ai.agents.factory import run_agent
from app.ai.agents.registry import CHAT_SPECIALISTS
from app.ai.outputs import ChatAnswer
from app.rag import format_docs, get_kb

# how many knowledge passages each specialist gets in its prompt (RAG); the rest use only data tools
KNOWLEDGE_K = {"knowledge": 4, "purchasing": 2}

DESCRIPTIONS = {
    "inventory": "Ask the inventory specialist about stock levels, a design label, sold-out, low or dead stock, "
                 "or demand (what is selling).",
    "sales": "Ask the sales specialist about sales, revenue, profit, margins, trends, customers, cities, states, "
             "countries or payment modes, for any day, month or quarter.",
    "purchasing": "Ask the purchasing specialist what to restock and how many, the purchase budget, purchase costs "
                  "or dealers (suppliers).",
    "knowledge": "Ask the knowledge specialist about jewellery trade knowledge (purity, hallmark and HUID, GST and "
                 "billing, imitation jewellery, seasons and festivals, dealer practice) or how to use Kraftly. "
                 "It answers from the knowledge base and cites passages like [1].",
}


@dataclass
class ChatContext:
    """Runtime context of one chat question (shared by the supervisor and the specialist tools)."""
    llm: Any
    inputs: dict[str, Any]                    # shop_name, user_role, today, chat_history, shop_snapshot
    callbacks: list = field(default_factory=list)
    consulted: list[str] = field(default_factory=list)
    answers: list[ChatAnswer] = field(default_factory=list)
    sources: list[str] = field(default_factory=list)


def make_specialist_tool(name: str) -> BaseTool:
    spec = CHAT_SPECIALISTS[name]

    async def ask_specialist(
        request: Annotated[str, "A clear, self-contained request for this specialist, in the user's language"],
        runtime: ToolRuntime[ChatContext],
    ) -> str:
        ctx = runtime.context
        knowledge = None
        if name in KNOWLEDGE_K:   # 2-step RAG: retrieve first, then the specialist answers with the passages
            docs = await asyncio.to_thread(get_kb().search, request, KNOWLEDGE_K[name])
            knowledge = format_docs(docs) or None
            if name == "knowledge":
                ctx.sources.extend(d.metadata.get("source", "") for d in docs)
        answer = await run_agent(spec, {**ctx.inputs, "question": request}, ctx.llm, knowledge=knowledge,
                                 callbacks=ctx.callbacks)
        ctx.consulted.append(name)
        ctx.answers.append(answer)
        return answer.model_dump_json(exclude_none=True)

    return tool(f"ask_{name}_agent", description=DESCRIPTIONS[name])(ask_specialist)


SPECIALIST_TOOLS: list[BaseTool] = [make_specialist_tool(n) for n in CHAT_SPECIALISTS]
