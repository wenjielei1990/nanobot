from __future__ import annotations

import json
from pathlib import Path

from nanobot.core.json_trace_store import JsonTraceStore
from nanobot.core.turn_trace import TurnTrace


def _make_trace(
    *, session_key: str = "ws:chat-1", trace_id: str = "trace-123"
) -> TurnTrace:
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

    expected = tmp_path / "debug" / "turn_traces" / "ws_chat-1" / "trace-123.json"
    index_path = tmp_path / "debug" / "turn_traces" / "ws_chat-1" / "index.jsonl"
    assert path == expected
    assert path.exists()
    assert index_path.exists()

    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["session_key"] == "ws:chat-1"
    assert payload["trace_id"] == "trace-123"

    index_rows = [
        json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines()
    ]
    assert index_rows == [
        {
            "trace_id": "trace-123",
            "turn_id": "turn-123",
            "session_key": "ws:chat-1",
            "created_at": trace.created_at,
            "request_summary": "hello",
            "completed": True,
            "error_count": 0,
        }
    ]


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


def test_list_recent_returns_sorted_summaries_for_one_session(tmp_path: Path) -> None:
    store = JsonTraceStore(tmp_path)
    older = _make_trace(session_key="ws:chat-1", trace_id="trace-older")
    older.created_at = "2026-04-04T18:00:00+00:00"
    older.request_summary = "older"
    newer = _make_trace(session_key="ws:chat-1", trace_id="trace-newer")
    newer.created_at = "2026-04-04T19:00:00+00:00"
    newer.request_summary = "newer"
    newer.errors = ["oops"]
    store.save(older)
    store.save(newer)

    traces = store.list_recent(session_key="ws:chat-1")

    assert [item["trace_id"] for item in traces] == ["trace-older", "trace-newer"]
    assert traces[0]["session_key"] == "ws:chat-1"
    assert traces[1]["request_summary"] == "newer"
    assert traces[1]["error_count"] == 1
    assert traces[0]["error_count"] == 0


def test_list_recent_reads_index_without_parsing_trace_detail_files(
    tmp_path: Path,
) -> None:
    store = JsonTraceStore(tmp_path)
    trace = _make_trace(session_key="ws:chat-1", trace_id="trace-123")
    trace.created_at = "2026-04-04T19:00:00+00:00"
    store.save(trace)

    detail_path = tmp_path / "debug" / "turn_traces" / "ws_chat-1" / "trace-123.json"
    detail_path.write_text("{not-valid-json", encoding="utf-8")

    traces = store.list_recent(session_key="ws:chat-1")

    assert [item["trace_id"] for item in traces] == ["trace-123"]
    assert traces[0]["request_summary"] == "hello"


def test_list_recent_filters_by_session_key_and_limit(tmp_path: Path) -> None:
    store = JsonTraceStore(tmp_path)
    for idx in range(3):
        trace = _make_trace(session_key="ws:chat-1", trace_id=f"trace-{idx}")
        trace.created_at = f"2026-04-04T1{idx}:00:00+00:00"
        store.save(trace)
    other = _make_trace(session_key="ws:chat-2", trace_id="trace-other")
    other.created_at = "2026-04-04T22:00:00+00:00"
    store.save(other)

    traces = store.list_recent(session_key="ws:chat-1", limit=2)

    assert [item["trace_id"] for item in traces] == ["trace-1", "trace-2"]
    assert {item["session_key"] for item in traces} == {"ws:chat-1"}


def test_list_recent_requires_session_key(tmp_path: Path) -> None:
    store = JsonTraceStore(tmp_path)

    try:
        store.list_recent(session_key="")  # type: ignore[arg-type]
    except ValueError as exc:
        assert "session_key is required" in str(exc)
    else:
        raise AssertionError("Expected ValueError for missing session_key")


def test_delete_session_removes_persisted_trace_directory(tmp_path: Path) -> None:
    store = JsonTraceStore(tmp_path)
    store.save(_make_trace(session_key="ws:chat-1", trace_id="trace-1"))
    store.save(_make_trace(session_key="ws:chat-1", trace_id="trace-2"))

    deleted = store.delete_session("ws:chat-1")

    assert deleted is True
    assert not (tmp_path / "debug" / "turn_traces" / "ws_chat-1").exists()
    assert store.get("ws:chat-1", "trace-1") is None
