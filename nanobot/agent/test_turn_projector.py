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
        '-l "Example City, EX" --timezone America/Los_Angeles'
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


def test_search_knowledge_predicate_inventory_is_preserved_without_values() -> None:
    projector = DeterministicTurnProjector()
    result = {
        "status": "predicate_not_found",
        "entities": [{"canonical_name": "Example Child Fullname"}],
        "properties": [],
        "relations": [],
        "requested_predicates": ["favorite_food"],
        "resolved_predicates": ["favorite_food"],
        "available_predicates": [
            {
                "predicate": "profile.birth_date",
                "value_type": "date",
                "sensitivity": "private",
                "count": 1,
            },
            {
                "predicate": "profile.nickname",
                "value_type": "string",
                "sensitivity": "normal",
                "count": 2,
            },
        ],
        "debug_value_that_must_not_leak": "2026-09-18",
    }
    turn = [
        {"role": "user", "content": "Baby Example likes what?"},
        _assistant_tool_call(
            "call-1",
            "search_knowledge",
            {"query": "Baby Example", "predicates": ["favorite_food"]},
        ),
        _tool_result("call-1", "search_knowledge", json.dumps(result)),
        {"role": "assistant", "content": "I do not know."},
    ]

    projection = projector.project(turn)
    prompt_text = "\n".join(str(m.get("content", "")) for m in projection.prompt_messages)
    compression_text = "\n".join(
        str(m.get("content", "")) for m in projection.compression_messages
    )

    for text in (prompt_text, compression_text):
        assert "search_knowledge predicate_not_found" in text
        assert "profile.birth_date(date, private, count=1)" in text
        assert "profile.nickname(string, normal, count=2)" in text
        assert "favorite_food" in text
        assert "2026-09-18" not in text


def test_search_knowledge_success_keeps_predicates_without_values() -> None:
    projector = DeterministicTurnProjector()
    result = {
        "status": "ok",
        "entities": [{"canonical_name": "Example Child Fullname"}],
        "properties": [
            {
                "key": "profile.birth_date",
                "value": "2026-09-18",
                "value_type": "date",
                "sensitivity": "private",
            },
            {
                "key": "profile.nickname",
                "value": "Little Bear",
                "value_type": "string",
                "sensitivity": "normal",
            },
            {
                "key": "profile.nickname",
                "value": "Example Nickname Alt",
                "value_type": "string",
                "sensitivity": "normal",
            },
        ],
        "relations": [],
    }
    turn = [
        {"role": "user", "content": "Baby Example profile?"},
        _assistant_tool_call("call-1", "search_knowledge", {"query": "Baby Example"}),
        _tool_result("call-1", "search_knowledge", json.dumps(result)),
        {"role": "assistant", "content": "I found the profile."},
    ]

    projection = projector.project(turn)
    prompt_text = "\n".join(str(m.get("content", "")) for m in projection.prompt_messages)
    compression_text = "\n".join(
        str(m.get("content", "")) for m in projection.compression_messages
    )

    for text in (prompt_text, compression_text):
        assert "search_knowledge ok" in text
        assert "profile.birth_date(date, private, count=1)" in text
        assert "profile.nickname(string, normal, count=2)" in text
        assert "2026-09-18" not in text
        assert "Little Bear" not in text
        assert "Example Nickname Alt" not in text


def test_remember_graph_projection_keeps_write_shape_without_values() -> None:
    projector = DeterministicTurnProjector()
    result = {
        "status": "written",
        "summary": {"written": 3},
        "entities": [
            {
                "ref": "child",
                "status": "resolved",
                "entity": {
                    "entity_id": "person_123",
                    "entity_type": "person",
                    "canonical_name": "Baby Example",
                },
            },
            {
                "ref": "doctor",
                "status": "resolved",
                "entity": {
                    "entity_id": "person_456",
                    "entity_type": "person",
                    "canonical_name": "Dr. Jordan Example",
                },
            },
        ],
        "results": [
            {
                "status": "written",
                "predicate": "profile.birth_date",
                "value": "2026-09-18",
                "subject_entity_id": "person_123",
                "object_entity_id": None,
                "sensitivity": "private",
                "input": {
                    "subject": "child",
                    "predicate": "profile.birth_date",
                    "value": "2026-09-18",
                },
            },
            {
                "status": "written",
                "predicate": "healthcare.pediatrician",
                "value": None,
                "subject_entity_id": "person_123",
                "object_entity_id": "person_456",
                "sensitivity": "private",
                "input": {
                    "subject": "child",
                    "predicate": "healthcare.pediatrician",
                    "object": "doctor",
                },
            },
        ],
        "delete_results": [],
    }
    turn = [
        {"role": "user", "content": "Please remember these family details."},
        _assistant_tool_call(
            "call-1",
            "remember_graph",
            {
                "graph_json": json.dumps(
                    {
                        "entities": [
                            {
                                "ref": "child",
                                "type": "person",
                                "name": "Baby Example",
                            }
                        ],
                        "set": {
                            "properties": [
                                {
                                    "entity_ref": "child",
                                    "key": "profile.birth_date",
                                    "value": "2026-09-18",
                                }
                            ]
                        },
                    }
                )
            },
        ),
        _tool_result("call-1", "remember_graph", json.dumps(result)),
        {"role": "assistant", "content": "Saved."},
    ]

    projection = projector.project(turn)
    prompt_text = "\n".join(str(m.get("content", "")) for m in projection.prompt_messages)
    compression_text = "\n".join(
        str(m.get("content", "")) for m in projection.compression_messages
    )

    for text in (prompt_text, compression_text):
        assert "remember_graph written" in text
        assert "summary={written=3}" in text
        assert "person:resolved x2" in text
        assert "profile.birth_date(literal, private, written, count=1)" in text
        assert "healthcare.pediatrician(entity_ref, private, written, count=1)" in text
        assert "Knowledge Store is the source of truth" in text
        assert "2026-09-18" not in text
        assert "Baby Example" not in text
        assert "Dr. Jordan Example" not in text


def test_confirm_knowledge_write_projection_omits_value() -> None:
    projector = DeterministicTurnProjector()
    result = {
        "status": "written",
        "predicate": "contact.ssn",
        "value": "123-45-6789",
        "subject_entity_id": "person_123",
        "object_entity_id": None,
        "sensitivity": "secret",
    }
    turn = [
        {"role": "user", "content": "Yes, confirm it."},
        _assistant_tool_call(
            "call-1",
            "confirm_knowledge_write",
            {"confirmation_id": "confirm-1"},
        ),
        _tool_result("call-1", "confirm_knowledge_write", json.dumps(result)),
        {"role": "assistant", "content": "Confirmed."},
    ]

    projection = projector.project(turn)
    prompt_text = "\n".join(str(m.get("content", "")) for m in projection.prompt_messages)
    compression_text = "\n".join(
        str(m.get("content", "")) for m in projection.compression_messages
    )

    for text in (prompt_text, compression_text):
        assert "confirm_knowledge_write written" in text
        assert "contact.ssn(literal, secret)" in text
        assert "123-45-6789" not in text


def test_failed_generic_tool_keeps_error_preview_in_history() -> None:
    projector = DeterministicTurnProjector()
    error = (
        "Error: File not found: /tmp/missing.txt\n"
        "Traceback (most recent call last):\n"
        '  File "/repo/tool.py", line 12, in run\n'
        "FileNotFoundError: missing"
    )
    turn = [
        {"role": "user", "content": "read it"},
        _assistant_tool_call("call-1", "read_file", {"path": "/tmp/missing.txt"}),
        _tool_result("call-1", "read_file", error),
        {"role": "assistant", "content": "I could not read it."},
    ]

    projection = projector.project(turn)
    prompt_text = "\n".join(str(m.get("content", "")) for m in projection.prompt_messages)
    compression_text = "\n".join(
        str(m.get("content", "")) for m in projection.compression_messages
    )

    for text in (prompt_text, compression_text):
        assert "read_file failed" in text
        assert "Error: File not found: /tmp/missing.txt" in text
        assert "FileNotFoundError: missing" in text
        assert 'File "/repo/tool.py"' not in text


def test_failed_exec_keeps_error_preview_in_prompt_projection() -> None:
    projector = DeterministicTurnProjector()
    turn = [
        {"role": "user", "content": "run command"},
        _assistant_tool_call("call-1", "exec", {"command": "cat missing.txt"}),
        _tool_result(
            "call-1",
            "exec",
            "COMMAND FAILED — exit code 1.\ncat: missing.txt: No such file or directory",
        ),
        {"role": "assistant", "content": "The command failed."},
    ]

    projection = projector.project(turn)
    prompt_text = "\n".join(str(m.get("content", "")) for m in projection.prompt_messages)

    assert "exec failed" in prompt_text
    assert "cat: missing.txt: No such file or directory" in prompt_text
    assert "cat missing.txt" not in prompt_text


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
