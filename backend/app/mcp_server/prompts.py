"""MCP prompts: every agent skill (SKILL.md), so another assistant can apply the same rules.

Prompts are user-controlled templates: an MCP client lists them and the user picks one.
"""
from __future__ import annotations

from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.prompts import Prompt

from app.ai.agents.skills import Skill, all_skills


def _prompt(skill: Skill) -> Prompt:
    def render() -> str:
        return skill.body

    return Prompt.from_function(render, name=skill.name, title=skill.name.replace("-", " ").capitalize(),
                                description=skill.description)


def register(mcp: FastMCP) -> None:
    for skill in all_skills().values():
        mcp.add_prompt(_prompt(skill))
