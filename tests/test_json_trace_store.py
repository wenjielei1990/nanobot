from __future__ import annotations

import json
from pathlib import Path

from nanobot.core.json_trace_store import JsonTraceStore
from nanobot.core.turn_trace import TurnTrace


def _make_trace(*, session_key: str = "ws:chat-1", trace_id: str = "trace-123") -> TurnTrace:
    return TurnTrace(
        session_key=session_key,
        channel="ws",
        chat_id="chat-1",
        turn_id="turn-123",
        trace_id=trace_id,
        request={"content": "hello"},
        request_summary="hello",
        preflight={"history_count": 1},
        assembled_context={"runtime_messages": []},
        provider_calls=[{"model": "test-model"}],
        tool_steps=[{"name": "echo"}],
        final_event={"event_type": "assistant.final"},
        errors=[],
        completed=True,
    )


def test_save_writes_trace_under_workspace_debug_tree(tmp_path: Path) -> None:
    store = JsonTraceStore(tmp_path)
    trace = _make_trace()

    path = store.save(trace)

    expected = tmp_path / ".nanobot" / "debug" / "traces" / "ws_chat-1" / "trace-123.json"
    assert path == expected
    assert path.exists()

    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["session_key"] == "ws:chat-1"
    assert payload["trace_id"] == "trace-123"


def test_get_round_trips_persisted_trace(tmp_path: Path) -> None:
    store = JsonTraceStore(tmp_path)
    trace = _make_trace()
    store.save(trace)

    loaded = store.get("ws:chat-1", "trace-123")

    assert loaded is not None
    assert loaded.to_dict() == trace.to_dict()


def test_get_returns_none_for_missing_trace(tmp_path: Path) -> None:
    store = JsonTraceStore(tmp_path)

    assert store.get("ws:chat-1", "trace-missing") is None


def test_get_does_not_cross_read_other_session_directory(tmp_path: Path) -> None:
    store = JsonTraceStore(tmp_path)
    trace = _make_trace(session_key="ws:chat-a", trace_id="trace-shared")
    store.save(trace)

    assert store.get("ws:chat-b", "trace-shared") is None
