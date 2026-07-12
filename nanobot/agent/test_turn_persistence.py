"""Tests for completed-turn persistence boundaries."""

from datetime import datetime, timezone

from nanobot.agent.turn_persistence import TurnPersistencePipeline
from nanobot.core.runtime_request import RuntimeRequest


def _request() -> RuntimeRequest:
    return RuntimeRequest(
        session_key="session:test",
        channel="ws",
        sender_id="user",
        chat_id="chat",
        message_id="msg-current-user",
        content="我是在谷歌工作，职业是程序员。",
        timestamp=datetime.now(timezone.utc),
        turn_id="turn-current",
        trace_id="trace-current",
    )


def test_persistence_combines_raw_user_with_isolated_turn_output() -> None:
    turn_messages = [
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": "call-1",
                    "type": "function",
                    "function": {"name": "remember_graph", "arguments": "{}"},
                }
            ],
        },
        {
            "role": "tool",
            "name": "remember_graph",
            "tool_call_id": "call-1",
            "content": '{"status":"written"}',
        },
        {"role": "assistant", "content": "已经记下了。"},
    ]

    persisted = TurnPersistencePipeline._build_turn_memory_ingest_entries(
        request=_request(),
        turn_message_dicts=turn_messages,
    )

    assert [message["role"] for message in persisted] == [
        "user",
        "assistant",
        "tool",
        "assistant",
    ]
    assert persisted[0]["content"] == _request().content
    assert persisted[-1]["content"] == "已经记下了。"


def test_persistence_carries_turn_trace_metadata_for_recovery() -> None:
    persisted = TurnPersistencePipeline._build_turn_memory_ingest_entries(
        request=_request(),
        turn_message_dicts=[{"role": "assistant", "content": "已经记下了。"}],
    )

    assert persisted[0]["metadata"] == {
        "turn_id": "turn-current",
        "trace_id": "trace-current",
    }
    assert persisted[1]["metadata"] == {
        "turn_id": "turn-current",
        "trace_id": "trace-current",
    }


def test_persistence_preserves_existing_message_metadata() -> None:
    persisted = TurnPersistencePipeline._build_turn_memory_ingest_entries(
        request=_request(),
        turn_message_dicts=[
            {
                "role": "assistant",
                "content": "ok",
                "metadata": {"provider": "test", "trace_id": "message-trace"},
            }
        ],
    )

    assert persisted[1]["metadata"] == {
        "provider": "test",
        "turn_id": "turn-current",
        "trace_id": "message-trace",
    }


def test_persistence_rejects_history_or_current_user_in_turn_output() -> None:
    persisted = TurnPersistencePipeline._build_turn_memory_ingest_entries(
        request=_request(),
        turn_message_dicts=[
            {"role": "user", "content": "old calendar request"},
            {"role": "assistant", "content": "old calendar action completed"},
        ],
    )

    assert persisted == []


def test_persistence_rejects_turn_without_assistant_handling() -> None:
    persisted = TurnPersistencePipeline._build_turn_memory_ingest_entries(
        request=_request(),
        turn_message_dicts=[
            {
                "role": "tool",
                "name": "remember_graph",
                "tool_call_id": "call-1",
                "content": '{"status":"written"}',
            }
        ],
    )

    assert persisted == []
