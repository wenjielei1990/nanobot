from __future__ import annotations

import json
from pathlib import Path

import pytest

from nanobot.core.turn_compression_trace import TurnCompressionTrace
from nanobot.core.turn_compression_trace_store import TurnCompressionTraceStore


def _make_trace(
    *,
    session_key: str = "ws:chat-1",
    compression_id: str = "cmp-123",
) -> TurnCompressionTrace:
    return TurnCompressionTrace(
        session_key=session_key,
        compression_id=compression_id,
        started_at="2026-06-01T10:00:00+00:00",
        finished_at="2026-06-01T10:00:01+00:00",
        prev_turns=[{"role": "user", "content": "prev"}],
        target_turns=[
            {"role": "user", "content": "a"},
            {"role": "assistant", "content": "b"},
        ],
        l2_context=[{"text": "existing memory"}],
        prompt_messages=[{"role": "user", "content": "compress this"}],
        raw_llm_output="- item one\n- item two",
        produced_items=[{"text": "item one"}, {"text": "item two"}],
        model="claude-opus-4-8",
        latency_ms=1234.5,
        success=True,
        error=None,
    )


def test_save_writes_trace_under_workspace_debug_tree(tmp_path: Path) -> None:
    store = TurnCompressionTraceStore(tmp_path)
    trace = _make_trace()

    path = store.save(trace)

    expected = (
        tmp_path
        / "debug"
        / "memory_traces"
        / "turn_compression"
        / "ws_chat-1"
        / "cmp-123.json"
    )
    index_path = (
        tmp_path
        / "debug"
        / "memory_traces"
        / "turn_compression"
        / "ws_chat-1"
        / "index.jsonl"
    )
    assert path == expected
    assert path.exists()
    assert index_path.exists()

    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["session_key"] == "ws:chat-1"
    assert payload["compression_id"] == "cmp-123"
    assert payload["success"] is True


def test_save_writes_summary_row_to_index(tmp_path: Path) -> None:
    store = TurnCompressionTraceStore(tmp_path)
    trace = _make_trace()

    store.save(trace)

    index_path = (
        tmp_path
        / "debug"
        / "memory_traces"
        / "turn_compression"
        / "ws_chat-1"
        / "index.jsonl"
    )
    rows = [
        json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines()
    ]
    assert rows == [
        {
            "compression_id": "cmp-123",
            "session_key": "ws:chat-1",
            "started_at": "2026-06-01T10:00:00+00:00",
            "finished_at": "2026-06-01T10:00:01+00:00",
            "target_turn_count": 2,
            "produced_item_count": 2,
            "success": True,
            "latency_ms": 1234.5,
        }
    ]


def test_get_round_trips_persisted_trace(tmp_path: Path) -> None:
    store = TurnCompressionTraceStore(tmp_path)
    trace = _make_trace()
    store.save(trace)

    loaded = store.get("ws:chat-1", "cmp-123")

    assert loaded is not None
    assert loaded.to_dict() == trace.to_dict()


def test_get_returns_none_for_missing_trace(tmp_path: Path) -> None:
    store = TurnCompressionTraceStore(tmp_path)

    assert store.get("ws:chat-1", "cmp-missing") is None


def test_get_does_not_cross_read_other_session_directory(tmp_path: Path) -> None:
    store = TurnCompressionTraceStore(tmp_path)
    trace = _make_trace(session_key="ws:chat-a", compression_id="cmp-shared")
    store.save(trace)

    assert store.get("ws:chat-b", "cmp-shared") is None


def test_list_recent_returns_summaries_in_insertion_order(tmp_path: Path) -> None:
    store = TurnCompressionTraceStore(tmp_path)
    first = _make_trace(session_key="ws:chat-1", compression_id="cmp-1")
    first.started_at = "2026-06-01T10:00:00+00:00"
    second = _make_trace(session_key="ws:chat-1", compression_id="cmp-2")
    second.started_at = "2026-06-01T11:00:00+00:00"
    store.save(first)
    store.save(second)

    summaries = store.list_recent(session_key="ws:chat-1")

    assert [s["compression_id"] for s in summaries] == ["cmp-1", "cmp-2"]
    assert summaries[0]["target_turn_count"] == 2
    assert summaries[1]["produced_item_count"] == 2


def test_list_recent_respects_limit(tmp_path: Path) -> None:
    store = TurnCompressionTraceStore(tmp_path)
    for i in range(5):
        t = _make_trace(session_key="ws:chat-1", compression_id=f"cmp-{i}")
        store.save(t)

    summaries = store.list_recent(session_key="ws:chat-1", limit=3)

    assert len(summaries) == 3
    assert [s["compression_id"] for s in summaries] == ["cmp-2", "cmp-3", "cmp-4"]


def test_list_recent_returns_empty_for_unknown_session(tmp_path: Path) -> None:
    store = TurnCompressionTraceStore(tmp_path)

    assert store.list_recent(session_key="ws:nobody") == []


def test_list_recent_requires_session_key(tmp_path: Path) -> None:
    store = TurnCompressionTraceStore(tmp_path)

    with pytest.raises(ValueError, match="session_key is required"):
        store.list_recent(session_key="")


def test_list_recent_reads_index_without_parsing_detail_files(tmp_path: Path) -> None:
    store = TurnCompressionTraceStore(tmp_path)
    trace = _make_trace()
    store.save(trace)

    detail_path = (
        tmp_path
        / "debug"
        / "memory_traces"
        / "turn_compression"
        / "ws_chat-1"
        / "cmp-123.json"
    )
    detail_path.write_text("{not-valid-json", encoding="utf-8")

    summaries = store.list_recent(session_key="ws:chat-1")
    assert [s["compression_id"] for s in summaries] == ["cmp-123"]
