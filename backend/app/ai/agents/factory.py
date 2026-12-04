"""Agent factory: turns an AgentSpec (YAML persona + task + SKILL.md skills + MCP tools + output model) into a
LangChain agent and runs it.

    system prompt = persona (role, goal, backstory) + skills + retrieved knowledge (RAG)
    human prompt  = task description with the exact facts + expected output
    agent         = langchain.agents.create_agent(model, tools, response_format=ToolStrategy(OutputModel))

`create_agent` is LangChain's standard tool-calling (ReAct) agent; it runs on LangGraph. Structured output uses
ToolStrategy: the model "calls" a tool shaped like the Pydantic output model, LangChain validates the arguments
and, on a validation error, sends the error back so the model can correct itself. The validated object comes back
as `structured_response`, so no agent ever returns free text that has to be parsed.
"""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from typing import Any

import yaml
from langchain.agents import create_agent
from langchain.agents.structured_output import ToolStrategy
from langchain_core.messages import BaseMessage, SystemMessage
from langchain_core.prompts import ChatPromptTemplate
from langchain_core.tools import BaseTool
from pydantic import BaseModel

from app.ai.agents.skills import AGENTS_DIR, skills_prompt
from app.core.config import get_settings


@lru_cache
def team_config(team: str) -> tuple[dict, dict]:
    """(agents, tasks) from <team>/config/agents.yaml and tasks.yaml."""
    cfg = AGENTS_DIR / team / "config"
    agents = yaml.safe_load((cfg / "agents.yaml").read_text(encoding="utf-8")) or {}
    tasks = yaml.safe_load((cfg / "tasks.yaml").read_text(encoding="utf-8")) or {}
    return agents, tasks


@dataclass(frozen=True)
class AgentSpec:
    """One specialist: who it is (YAML agent), what it does (YAML task), its skills, MCP tools and output."""
    team: str
    agent: str
    task: str
    output: type[BaseModel]
    skills: tuple[str, ...] = ()
    tools: tuple[str, ...] = ()      # MCP tool names this agent may call
    max_iter: int = 0                # tool-calling rounds; 0 = settings.AGENT_MAX_ITER

    @property
    def persona(self) -> dict:
        return team_config(self.team)[0][self.agent]

    @property
    def task_cfg(self) -> dict:
        return team_config(self.team)[1][self.task]

    @property
    def recursion_limit(self) -> int:
        # each round is a model step + a tool step; +3 leaves room for one structured-output correction
        return 2 * (self.max_iter or get_settings().AGENT_MAX_ITER) + 3


@lru_cache
def build_prompt(spec: AgentSpec) -> ChatPromptTemplate:
    """The agent's prompt template. Skills and knowledge are template *variables*, so text inside them is never
    parsed as a placeholder."""
    from app.ai.guardrails.output_guard import SAFETY_RULES

    p, t = spec.persona, spec.task_cfg
    system = (f"You are the {p['role'].strip()}.\nGoal: {p['goal'].strip()}\n\n{p['backstory'].strip()}"
              "\n\n{skills}{knowledge}" + SAFETY_RULES.replace("{", "{{").replace("}", "}}"))
    human = f"{t['description'].strip()}\n\nExpected output: {t['expected_output'].strip()}"
    return ChatPromptTemplate.from_messages([("system", system), ("human", human)]).partial(
        skills=skills_prompt(spec.skills), knowledge="")


def knowledge_block(knowledge: str | None) -> str:
    if not knowledge:
        return ""
    return ("\n\n# Relevant jewellery knowledge (retrieved for this task)\n"
            "Use it for context and advice. Shop numbers still come only from the facts and tools.\n\n" + knowledge)


def render_messages(spec: AgentSpec, inputs: dict[str, Any], knowledge: str | None = None) -> list[BaseMessage]:
    """[SystemMessage, HumanMessage] for this spec. Raises KeyError if an input the templates need is missing.
    With an active PII vault, customer names in the inputs and knowledge become placeholders (guardrails.pii)."""
    from app.ai.guardrails import pii

    inputs = pii.mask_inputs({**inputs, "knowledge": knowledge_block(knowledge)})
    return build_prompt(spec).invoke(inputs).to_messages()


def create_specialist(spec: AgentSpec, llm, tools: list[BaseTool], system_prompt: SystemMessage | str, **kwargs):
    """A LangChain agent (compiled LangGraph graph) for this spec, with typed structured output.

    checkpointer=False: one agent run is one step of the outer graph, so it is never checkpointed on its own
    (inside a durable insights run it would otherwise inherit the run's Postgres checkpointer)."""
    kwargs.setdefault("checkpointer", False)
    return create_agent(llm, tools, system_prompt=system_prompt, response_format=ToolStrategy(spec.output),
                        name=spec.agent, **kwargs)


async def run_agent(spec: AgentSpec, inputs: dict[str, Any], llm, *, knowledge: str | None = None,
                    callbacks: list | None = None) -> BaseModel:
    """Run one specialist with its MCP tools and return its validated output model."""
    from app.ai.mcp_client import shop_tools

    system, *task = render_messages(spec, inputs, knowledge)
    config: dict[str, Any] = {"run_name": spec.agent, "tags": [spec.team, spec.agent],
                              "recursion_limit": spec.recursion_limit}
    if callbacks:   # otherwise callbacks are inherited from the calling graph's run
        config["callbacks"] = callbacks
    async with shop_tools(spec.tools) as tools:
        agent = create_specialist(spec, llm, tools, system)
        result = await agent.ainvoke({"messages": task}, config=config)
    output = result.get("structured_response")
    if not isinstance(output, spec.output):
        raise ValueError(f"{spec.agent} returned no {spec.output.__name__}")
    return output
