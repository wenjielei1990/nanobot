"""Skill tools for loading nanobot skill instructions by name."""

from pathlib import Path
from typing import Any

from nanobot.agent.skills import SkillsLoader
from nanobot.agent.tools.base import Tool


class ReadSkillTool(Tool):
    """Read a registered skill's SKILL.md without guessing its filesystem path."""

    def __init__(self, workspace: Path):
        self._loader = SkillsLoader(workspace)

    @property
    def name(self) -> str:
        return "read_skill"

    @property
    def description(self) -> str:
        return (
            "Read a nanobot skill by name. Use this before using a skill; it "
            "resolves workspace and built-in skill paths automatically."
        )

    @property
    def parameters(self) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "name": {
                    "type": "string",
                    "description": "The skill name, e.g. weather, calendar, baby-tracker.",
                }
            },
            "required": ["name"],
        }

    async def execute(self, name: str, **kwargs: Any) -> str:
        del kwargs
        skill_name = name.strip()
        if not skill_name:
            return "Error: skill name is required"

        skill = self._find_skill(skill_name)
        if skill is None:
            available = ", ".join(s["name"] for s in self._loader.list_skills(False))
            return f"Error: Skill not found: {skill_name}. Available skills: {available}"

        skill_path = Path(skill["path"])
        try:
            content = skill_path.read_text(encoding="utf-8")
        except Exception as exc:
            return f"Error reading skill {skill_name}: {exc}"

        return (
            f"Skill: {skill['name']}\n"
            f"Source: {skill['source']}\n"
            f"Path: {skill_path}\n\n"
            f"{content}"
        )

    def _find_skill(self, name: str) -> dict[str, str] | None:
        """Find a skill by exact name, preserving workspace-over-builtin priority."""
        for skill in self._loader.list_skills(filter_unavailable=False):
            if skill["name"] == name:
                return skill
        return None
