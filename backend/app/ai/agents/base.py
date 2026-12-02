"""Specialist agents: YAML personas + task templates + skill files + RAG context + MCP tools.

Every team folder keeps the same shape as before:
    <team>/config/agents.yaml   role, goal, backstory per agent
    <team>/config/tasks.yaml    task description + expected output (with {placeholders})
    <team>/skills/*.md          the agent's skills (rules it must follow)
    _shared_skills/*.md         skills every agent gets (output rules)

`run_agent` builds the system prompt (persona + skills + retrieved knowledge), the task message (inputs + the
exact JSON schema to return) and runs it:
  * with tools: a ReAct agent (LangChain `create_agent`, which runs on LangGraph) whose tools come from the
    shop MCP server;
  * without tools: a single LLM call (facts are already in the prompt, free-tier friendly).
The final message is parsed and validated against the pydantic output model.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml
from langchain_core.messages import BaseMessage, HumanMessage, SystemMessage
from pydantic import BaseModel

from app.core.config import get_settings

AGENTS_DIR = Path(__file__).parent
SHARED_SKILLS = AGENTS_DIR / "_shared_skills"


class _SafeDict(dict):
    def __missing__(self, key: str) -> str:  # leave unknown {placeholders} as they are
        return "{" + key + "}"


def render(template: str, inputs: dict[str, Any]) -> str:
    return (template or "").strip().format_map(_SafeDict(inputs))


@lru_cache
def team_config(team: str) -> tuple[dict, dict]:
    cfg = AGENTS_DIR / team / "config"
    agents = yaml.safe_load((cfg / "agents.yaml").read_text(encoding="utf-8")) or {}
    tasks = yaml.safe_load((cfg / "tasks.yaml").read_text(encoding="utf-8")) or {}
    return agents, tasks


@lru_cache
def load_skills(team: str, names: tuple[str, ...]) -> str:
    parts = [(AGENTS_DIR / team / "skills" / n).read_text(encoding="utf-8").strip() for n in names]
    parts += [f.read_text(encoding="utf-8").strip() for f in sorted(SHARED_SKILLS.glob("*.md"))]
    return "\n\n".join(parts)


def _schema_hint(model: type[BaseModel]) -> str:
    return json.dumps(model.model_json_schema(), separators=(",", ":"))


def extract_json(text: str) -> str:
    t = (text or "").strip()
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t, flags=re.MULTILINE).strip()
    start, end = t.find("{"), t.rfind("}")
    return t[start:end + 1] if start != -1 and end > start else t


def message_text(content: Any) -> str:
    """LangChain message content can be a string or a list of parts (Gemini)."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(p.get("text", "") if isinstance(p, dict) else str(p) for p in content)
    return str(content or "")


@dataclass(frozen=True)
class AgentSpec:
    """One specialist: who it is (YAML agent), what it does (YAML task), its skills, tools and output."""
    team: str
    agent: str
    task: str
    output: type[BaseModel]
    skills: tuple[str, ...] = ()
    tools: tuple[str, ...] = ()           # MCP tool names this agent may call
    max_iter: int = field(default=0)      # 0 = settings.AGENT_MAX_ITER

    def persona(self) -> dict:
        return team_config(self.team)[0][self.agent]

    def task_cfg(self) -> dict:
        return team_config(self.team)[1][self.task]


def build_messages(spec: AgentSpec, inputs: dict[str, Any], knowledge: str | None = None) -> list[BaseMessage]:
    p, t = spec.persona(), spec.task_cfg()
    system = (f"You are the {render(p['role'], inputs)}.\nGoal: {render(p['goal'], inputs)}\n\n"
              f"{render(p['backstory'], inputs)}\n\n{load_skills(spec.team, spec.skills)}")
    if knowledge:
        system += ("\n\n# Relevant jewellery knowledge (retrieved for this task)\n"
                   "Use it for context and advice. Shop numbers still come only from the facts and tools.\n\n"
                   + knowledge)
    human = (f"{render(t['description'], inputs)}\n\nExpected output: {render(t['expected_output'], inputs)}\n\n"
             f"Reply with ONLY one JSON object (no markdown fences) that validates against this JSON schema:\n"
             f"{_schema_hint(spec.output)}")
    return [SystemMessage(content=system), HumanMessage(content=human)]


async def run_agent(spec: AgentSpec, inputs: dict[str, Any], llm, *, knowledge: str | None = None,
                    callbacks: list | None = None) -> BaseModel:
    """Run one specialist and return its validated output model (raises on unusable output)."""
    from app.ai.mcp_client import shop_tools

    messages = build_messages(spec, inputs, knowledge)
    config = {"callbacks": callbacks or [], "run_name": f"{spec.team}.{spec.agent}",
              "tags": [spec.team, spec.agent]}
    if spec.tools:
        from langchain.agents import create_agent

        max_iter = spec.max_iter or get_settings().AGENT_MAX_ITER
        async with shop_tools(spec.tools) as tools:
            agent = create_agent(llm, tools, system_prompt=messages[0].content, name=spec.agent)
            result = await agent.ainvoke({"messages": messages[1:]},
                                         config={**config, "recursion_limit": 2 * max_iter + 1})
        final = result["messages"][-1].content
    else:
        final = (await llm.ainvoke(messages, config=config)).content
    return spec.output.model_validate_json(extract_json(message_text(final)))
