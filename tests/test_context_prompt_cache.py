"""Tests for cache-friendly prompt construction."""

from __future__ import annotations

import datetime as datetime_module
from datetime import datetime as real_datetime
from pathlib import Path

from nanobot.agent.context import DefaultContextAssembler
from nanobot.core.contracts import (
    MemoryItem,
    ReferenceSearchPlan,
    ReferenceSnippet,
    UserContext,
)


class _FakeDatetime(real_datetime):
    current = real_datetime(2026, 2, 24, 13, 59)

    @classmethod
    def now(cls, tz=None):  # type: ignore[override]
        return cls.current


def _make_workspace(tmp_path: Path) -> Path:
    workspace = tmp_path / "workspace"
    workspace.mkdir(parents=True)
    return workspace


def test_system_prompt_stays_stable_when_clock_changes(tmp_path, monkeypatch) -> None:
    """System prompt should not change just because wall clock minute changes."""
    monkeypatch.setattr(datetime_module, "datetime", _FakeDatetime)

    workspace = _make_workspace(tmp_path)
    builder = DefaultContextAssembler(workspace)

    _FakeDatetime.current = real_datetime(2026, 2, 24, 13, 59)
    prompt1 = builder.build_system_prompt()

    _FakeDatetime.current = real_datetime(2026, 2, 24, 14, 0)
    prompt2 = builder.build_system_prompt()

    assert prompt1 == prompt2


def test_runtime_context_is_separate_untrusted_user_message(tmp_path) -> None:
    """Runtime metadata should be merged with the user message."""
    workspace = _make_workspace(tmp_path)
    builder = DefaultContextAssembler(workspace)

    messages = builder.build_runtime_messages(
        history=[],
        current_message="Return exactly: OK",
        channel="cli",
        chat_id="direct",
    )

    assert messages[0].role == "system"
    assert "## Current Session" not in messages[0].content

    # Runtime context is now merged with user message into a single message
    assert messages[-1].role == "user"
    user_content = messages[-1].content
    assert isinstance(user_content, str)
    assert "<runtime_context>" in user_content
    assert "</runtime_context>" in user_content
    assert "<user_message>" in user_content
    assert "</user_message>" in user_content
    assert DefaultContextAssembler._RUNTIME_CONTEXT_TAG in user_content
    assert "Current Time:" in user_content
    assert "Channel: cli" in user_content
    assert "Chat ID: direct" in user_content
    assert "<user_message>\nReturn exactly: OK\n</user_message>" in user_content


def test_default_context_assembler_runtime_context_format_is_stable(tmp_path) -> None:
    workspace = _make_workspace(tmp_path)

    current = DefaultContextAssembler(workspace)

    runtime_context = current._build_runtime_context("cli", "direct")

    assert DefaultContextAssembler._RUNTIME_CONTEXT_TAG in runtime_context
    assert "Channel: cli" in runtime_context
    assert "Chat ID: direct" in runtime_context


def test_system_prompt_has_audio_output_guidelines_without_ack_rule(tmp_path) -> None:
    workspace = _make_workspace(tmp_path)
    builder = DefaultContextAssembler(workspace)

    system_prompt = builder.build_system_prompt()

    assert "When the runtime context says `Assistant Output Mode: audio`" in system_prompt
    assert "answer directly in one short sentence" in system_prompt
    assert "give only the local clock time" in system_prompt
    assert "acknowledge briefly" not in system_prompt


def test_system_prompt_has_personal_context_retrieval_policy(tmp_path) -> None:
    workspace = _make_workspace(tmp_path)
    system_prompt = DefaultContextAssembler(workspace).build_system_prompt()

    assert "## Personal Context Retrieval" in system_prompt
    assert "retrieve it before answering instead of guessing" in system_prompt
    assert "Use `search_knowledge` for current structured facts" in system_prompt
    assert "Use `search_memory` for prior events, decisions" in system_prompt
    assert "Treat Knowledge as authoritative" in system_prompt


def test_system_sections_put_stable_skills_before_dynamic_memory_and_reference(
    tmp_path, monkeypatch
) -> None:
    workspace = _make_workspace(tmp_path)
    builder = DefaultContextAssembler(workspace)
    monkeypatch.setattr(builder.skills, "get_always_skills", lambda: [])
    monkeypatch.setattr(
        builder.skills,
        "build_skills_summary",
        lambda: "<skills><skill><name>weather</name></skill></skills>",
    )

    sections = builder._build_system_sections(
        external_memory=[MemoryItem(text="Remembered preference")],
        reference_search_plan=ReferenceSearchPlan(level="hard"),
        reference_snippets=[
            ReferenceSnippet(
                text="Grounded source", source_type="transcript", source_ref="trace-1"
            )
        ],
    )
    names = [name for name, _ in sections]

    assert names.index("system.skills.list") < names.index("system.memory.l2")
    assert names.index("system.memory.l2") < names.index("system.reference.snippets")


def test_runtime_context_includes_output_mode_when_audio(tmp_path) -> None:
    workspace = _make_workspace(tmp_path)
    builder = DefaultContextAssembler(workspace)

    messages = builder.build_runtime_messages(
        history=[],
        current_message="现在几点钟",
        user_context=UserContext(input_mode="voice", output_mode="audio"),
    )

    user_content = messages[-1].content
    assert isinstance(user_content, str)
    assert "User Input Mode: voice" in user_content
    assert "Assistant Output Mode: audio" in user_content


def test_runtime_context_includes_text_output_mode_without_audio_instruction(
    tmp_path,
) -> None:
    workspace = _make_workspace(tmp_path)
    builder = DefaultContextAssembler(workspace)

    messages = builder.build_runtime_messages(
        history=[],
        current_message="现在几点钟",
        user_context=UserContext(input_mode="voice", output_mode="text"),
    )

    user_content = messages[-1].content
    assert isinstance(user_content, str)
    assert "User Input Mode: voice" in user_content
    assert "Assistant Output Mode: text" in user_content
    assert "Assistant Output Mode: audio" not in user_content


def test_build_runtime_messages_profiled_attributes_components(tmp_path) -> None:
    workspace = _make_workspace(tmp_path)
    builder = DefaultContextAssembler(workspace)

    history = [
        {"role": "user", "content": "weather?", "message_id": "h1"},
        {"role": "assistant", "content": "It's sunny."},
    ]
    messages, profile = builder.build_runtime_messages_profiled(
        history=history,
        current_message="thanks",
        channel="cli",
        chat_id="direct",
    )

    assert messages[0].role == "system"
    assert messages[-1].role == "user"

    names = {c.name for c in profile.components}
    # System is split into sub-components (not one opaque system.total), and the
    # current turn + history are attributed.
    assert "system.base" in names
    assert "current.runtime_context" in names
    assert "current.user" in names
    assert "history.l1.user" in names
    assert "history.l1.assistant" in names

    # rollup: the system level equals the sum of its sub-components.
    levels = profile.rollup()
    assert levels["system"]["estimated_tokens"] == sum(
        c.estimated_tokens for c in profile.components if c.name.startswith("system.")
    )


def test_knowledge_block_becomes_a_dynamic_system_section(tmp_path) -> None:
    workspace = _make_workspace(tmp_path)
    builder = DefaultContextAssembler(workspace)
    block = "# Personal Knowledge\n\n- Home city: Example City"

    messages, profile = builder.build_runtime_messages_profiled(
        history=[], current_message="weather?", knowledge_block=block,
        channel="cli", chat_id="direct",
    )

    assert "Home city: Example City" in messages[0].content
    assert "system.knowledge" in {c.name for c in profile.components}

    # No block → no section (nothing injected when there's nothing relevant).
    _, empty = builder.build_runtime_messages_profiled(history=[], current_message="hi")
    assert "system.knowledge" not in {c.name for c in empty.components}
