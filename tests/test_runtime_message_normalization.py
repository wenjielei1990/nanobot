from __future__ import annotations

from nanobot.agent.context import DefaultContextAssembler
from nanobot.core.runtime_messages import MessageNormalizer, RuntimeMessage


def test_to_provider_messages_keeps_runtime_semantics_but_drops_transport_fields() -> (
    None
):
    messages = [
        RuntimeMessage(
            role="assistant",
            message_id="msg-1",
            content="hello",
            timestamp="2026-04-01T12:00:00",
            metadata={"trace_id": "trace-1"},
            tool_calls=[
                {
                    "id": "call_1",
                    "type": "function",
                    "function": {"name": "search", "arguments": "{}"},
                }
            ],
            reasoning_content="reasoning",
            thinking_blocks=[
                {"signature": "abc", "thought": "..."},
            ],
            extras={"unexpected": "value"},
        )
    ]

    provider_messages = MessageNormalizer.to_provider_messages(messages)

    assert provider_messages == [
        {
            "role": "assistant",
            "content": "hello",
            "tool_calls": [
                {
                    "id": "call_1",
                    "type": "function",
                    "function": {"name": "search", "arguments": "{}"},
                }
            ],
            "reasoning_content": "reasoning",
            "thinking_blocks": [{"signature": "abc", "thought": "..."}],
        }
    ]


def test_to_session_entries_strips_runtime_context_and_normalizes_images() -> None:
    runtime = DefaultContextAssembler._RUNTIME_CONTEXT_TAG + "\nCurrent Time: now (UTC)"

    messages = [
        RuntimeMessage(
            role="user",
            message_id="msg-user",
            content=[
                {"type": "text", "text": runtime},
                {
                    "type": "image_url",
                    "image_url": {"url": "data:image/png;base64,abc"},
                },
            ],
        )
    ]

    entries = MessageNormalizer.to_session_entries(
        messages,
        runtime_context_tag=DefaultContextAssembler._RUNTIME_CONTEXT_TAG,
        tool_result_max_chars=500,
    )

    assert len(entries) == 1
    assert entries[0]["role"] == "user"
    assert entries[0]["message_id"] == "msg-user"
    assert entries[0]["content"] == [{"type": "text", "text": "[image]"}]
    assert isinstance(entries[0]["timestamp"], str)


def test_to_session_entries_unwraps_structured_runtime_context() -> None:
    runtime = DefaultContextAssembler._build_runtime_context("ws", "chat-1")
    content = DefaultContextAssembler._wrap_current_user_message(runtime, "现在呢")

    entries = MessageNormalizer.to_session_entries(
        [RuntimeMessage(role="user", message_id="msg-user", content=content)],
        runtime_context_tag=DefaultContextAssembler._RUNTIME_CONTEXT_TAG,
        tool_result_max_chars=500,
    )

    assert len(entries) == 1
    assert entries[0]["content"] == "现在呢"


def test_to_session_entries_unwraps_structured_multimodal_user_text() -> None:
    runtime = DefaultContextAssembler._build_runtime_context("ws", "chat-1")
    content = [
        {
            "type": "text",
            "text": DefaultContextAssembler._wrap_runtime_context_block(runtime),
        },
        {"type": "image_url", "image_url": {"url": "data:image/png;base64,abc"}},
        {
            "type": "text",
            "text": DefaultContextAssembler._wrap_user_message_block("看这张图"),
        },
    ]

    entries = MessageNormalizer.to_session_entries(
        [RuntimeMessage(role="user", message_id="msg-user", content=content)],
        runtime_context_tag=DefaultContextAssembler._RUNTIME_CONTEXT_TAG,
        tool_result_max_chars=500,
    )

    assert len(entries) == 1
    assert entries[0]["content"] == [
        {"type": "text", "text": "[image]"},
        {"type": "text", "text": "看这张图"},
    ]


def test_to_session_entries_truncates_tool_results_and_keeps_extras() -> None:
    entries = MessageNormalizer.to_session_entries(
        [
            RuntimeMessage(
                role="tool",
                message_id="msg-tool",
                content="x" * 600,
                name="bash",
                tool_call_id="call_1",
                extras={"source": "test"},
            )
        ],
        runtime_context_tag=DefaultContextAssembler._RUNTIME_CONTEXT_TAG,
        tool_result_max_chars=50,
    )

    assert entries[0]["message_id"] == "msg-tool"
    assert entries[0]["name"] == "bash"
    assert entries[0]["tool_call_id"] == "call_1"
    assert entries[0]["source"] == "test"
    assert entries[0]["content"].endswith("\n... (truncated)")
