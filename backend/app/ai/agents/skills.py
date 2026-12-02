"""Agent skills in the Agent Skills format: one folder per skill with a SKILL.md file.

    app/ai/agents/<team>/skills/<skill-name>/SKILL.md
    app/ai/agents/_shared/skills/<skill-name>/SKILL.md      (every agent gets these)

SKILL.md starts with YAML frontmatter:

    ---
    name: stock-status-rules          # lowercase-hyphen, same as the folder name
    description: When to use the skill (one line).
    ---
    # Markdown body: the rules the agent follows

The same skills are published by the MCP server as prompts (app/mcp_server/prompts.py).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import yaml

AGENTS_DIR = Path(__file__).parent
SHARED_TEAM = "_shared"
_FRONTMATTER = re.compile(r"^---\s*\n(.*?)\n---\s*\n?(.*)$", re.DOTALL)
_NAME = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


@dataclass(frozen=True)
class Skill:
    name: str
    description: str
    body: str
    team: str
    path: Path


def parse_skill(path: Path, team: str) -> Skill:
    m = _FRONTMATTER.match(path.read_text(encoding="utf-8"))
    if not m:
        raise ValueError(f"{path}: SKILL.md must start with YAML frontmatter")
    meta = yaml.safe_load(m.group(1)) or {}
    name, description = str(meta.get("name", "")), str(meta.get("description", "")).strip()
    if not _NAME.match(name) or name != path.parent.name:
        raise ValueError(f"{path}: name {name!r} must be lowercase-hyphen and match its folder")
    if not description:
        raise ValueError(f"{path}: description is required")
    return Skill(name=name, description=description, body=m.group(2).strip(), team=team, path=path)


@lru_cache
def all_skills() -> dict[str, Skill]:
    """Every skill by name (names are unique across teams)."""
    out: dict[str, Skill] = {}
    for path in sorted(AGENTS_DIR.glob("*/skills/*/SKILL.md")):
        skill = parse_skill(path, path.parents[2].name)
        if skill.name in out:
            raise ValueError(f"Duplicate skill name {skill.name!r}")
        out[skill.name] = skill
    return out


def get_skill(name: str) -> Skill:
    try:
        return all_skills()[name]
    except KeyError:
        raise KeyError(f"Unknown skill {name!r}") from None


def shared_skills() -> list[Skill]:
    return [s for s in all_skills().values() if s.team == SHARED_TEAM]


@lru_cache
def skills_prompt(names: tuple[str, ...]) -> str:
    """The skills an agent loads into its system prompt: its own skills, then the shared ones."""
    chosen = [get_skill(n) for n in names] + [s for s in shared_skills() if s.name not in names]
    return "\n\n".join(s.body for s in chosen)
