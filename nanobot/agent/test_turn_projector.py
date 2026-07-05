"""Tests for deterministic turn history projection."""

from __future__ import annotations

import json

from nanobot.agent.turn_projector import DeterministicTurnProjector


def _assistant_tool_call(
    tool_call_id: str, name: str, arguments: dict[str, object]
) -> dict:
    return {
        "role": "assistant",
        "content": None,
        "tool_calls": [
            {
                "id": tool_call_id,
                "type": "function",
                "function": {
                    "name": name,
                    "arguments": json.dumps(arguments),
                },
            }
        ],
    }


def _tool_result(tool_call_id: str, name: str, content: str) -> dict:
    return {
        "role": "tool",
        "content": content,
        "tool_call_id": tool_call_id,
        "name": name,
    }


def test_read_skill_result_is_omitted_from_prompt_projection() -> None:
    projector = DeterministicTurnProjector()
    skill_content = (
        "Skill: weather\n\n# Weather\n\n"
        "Use this very long skill document.\n"
        "--units metric|imperial\n"
    )
    turn = [
        {"role": "user", "content": "weather?"},
        _assistant_tool_call("call-1", "read_skill", {"name": "weather"}),
        _tool_result("call-1", "read_skill", skill_content),
        {"role": "assistant", "content": "I checked the weather."},
    ]

    projection = projector.project(turn)

    assert [m["role"] for m in projection.prompt_messages] == ["user", "assistant"]
    prompt_text = "\n".join(str(m.get("content", "")) for m in projection.prompt_messages)
    assert "read_skill(weather) succeeded" in prompt_text
    assert "SKILL.md content omitted" in prompt_text
    assert "--units metric|imperial" not in prompt_text
    assert all("tool_calls" not in m for m in projection.prompt_messages)


def test_skill_script_exec_command_is_omitted_from_prompt_projection() -> None:
    projector = DeterministicTurnProjector()
    command = (
        "python3 /repo/nanobot/skills/weather/scripts/weather.py brief "
        '-l "Santa Clara, CA" --timezone America/Los_Angeles'
    )
    turn = [
        {"role": "user", "content": "weather?"},
        _assistant_tool_call("call-1", "exec", {"command": command}),
        _tool_result("call-1", "exec", '{"high": 72, "low": 55}'),
        {"role": "assistant", "content": "Done."},
    ]

    projection = projector.project(turn)
    prompt_text = "\n".join(str(m.get("content", "")) for m in projection.prompt_messages)

    assert "exec ran weather skill script and succeeded" in prompt_text
    assert "weather.py" not in prompt_text
    assert '"high": 72' not in prompt_text
    assert all(m["role"] != "tool" for m in projection.prompt_messages)


def test_projection_is_deterministic() -> None:
    projector = DeterministicTurnProjector()
    turn = [
        {"role": "user", "content": "weather?"},
        _assistant_tool_call("call-1", "read_skill", {"name": "weather"}),
        _tool_result("call-1", "read_skill", "Skill: weather\n# Weather\n..."),
        {"role": "assistant", "content": "Done."},
    ]

    first = projector.project(turn)
    second = projector.project(turn)

    assert first == second
