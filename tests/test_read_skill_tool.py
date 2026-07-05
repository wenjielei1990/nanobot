from __future__ import annotations

from pathlib import Path

import pytest

from nanobot.agent.context import DefaultContextAssembler
from nanobot.agent.tools.factory import build_default_tools
from nanobot.agent.tools.skill import ReadSkillTool
from nanobot.bus.queue import MessageBus


@pytest.mark.asyncio
async def test_read_skill_loads_builtin_skill(tmp_path: Path) -> None:
    tool = ReadSkillTool(workspace=tmp_path)

    result = await tool.execute(name="weather")

    assert "Skill: weather" in result
    assert "Source: builtin" in result
    assert "nanobot/skills/weather/SKILL.md" in result
    assert "Open-Meteo" in result


@pytest.mark.asyncio
async def test_read_skill_prefers_workspace_skill(tmp_path: Path) -> None:
    skill_dir = tmp_path / "skills" / "weather"
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text(
        "---\nname: weather\ndescription: custom weather\n---\n\ncustom body",
        encoding="utf-8",
    )
    tool = ReadSkillTool(workspace=tmp_path)

    result = await tool.execute(name="weather")

    assert "Source: workspace" in result
    assert "custom body" in result
    assert "wttr.in" not in result


@pytest.mark.asyncio
async def test_default_tools_register_read_skill(tmp_path: Path) -> None:
    tools = build_default_tools(workspace=tmp_path, bus=MessageBus())

    result = await tools.execute("read_skill", {"name": "weather"})

    assert "Skill: weather" in result
    assert "Source: builtin" in result


def test_context_prompt_prefers_read_skill(tmp_path: Path) -> None:
    prompt = DefaultContextAssembler(tmp_path).build_system_prompt()

    assert "call read_skill with the skill name" in prompt
    assert "Use read_skill instead of guessing paths" in prompt
