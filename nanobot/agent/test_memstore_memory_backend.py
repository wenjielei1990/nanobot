"""Tests for MemstoreMemoryBackend."""

from __future__ import annotations

import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from memstore.types import (
    AddMemoryResult,
    MemorySearchResult,
    SourceItem,
)
from memstore.types import MemoryItem as StoreMemoryItem

from nanobot.agent.memstore_compressor import CompressResult
from nanobot.agent.memstore_memory_backend import (
    ChatTurnEntry,
    MemstoreMemoryBackend,
    _truncate_tool_results,
)
from nanobot.config.schema import MemstoreConfig
from nanobot.core.contracts import MemoryRetrievalPlan, TurnIngestStats

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_backend(
    *,
    compress_trigger_turns: int = 8,
    compress_batch_size: int = 2,
    compress_context_turns: int = 4,
    lookahead_turns: int = 0,
    queue_hard_limit: int = 64,
    l2_top_k: int = 5,
    tool_result_max_chars: int = 20,
    compress_l2_context_limit: int = 0,
) -> tuple[MemstoreMemoryBackend, MagicMock]:
    store = MagicMock()
    store.append_source_item.side_effect = lambda item: _assign_id(item, "src-1")
    store.add_memory_items.return_value = AddMemoryResult(
        items=[], inserted_count=0, lineage_edge_count=0
    )
    store.list_memory_items.return_value = []
    store.fetch_memory_items.return_value = []
    store.list_sessions.return_value = []
    store.create_session.return_value.session_id = "uuid-test-session"

    config = MemstoreConfig(
        compress_trigger_turns=compress_trigger_turns,
        compress_batch_size=compress_batch_size,
        compress_context_turns=compress_context_turns,
        lookahead_turns=lookahead_turns,
        queue_hard_limit=queue_hard_limit,
        l2_top_k=l2_top_k,
        tool_result_max_chars=tool_result_max_chars,
        compress_l2_context_limit=compress_l2_context_limit,
    )
    provider = MagicMock()
    backend = MemstoreMemoryBackend(store, config, provider, "test-model", user_id="u1")
    return backend, store


def _assign_id(item: SourceItem, id_: str) -> SourceItem:
    object.__setattr__(item, "id", id_) if hasattr(
        item, "__dataclass_fields__"
    ) else setattr(item, "id", id_)
    item.id = id_
    return item


def _make_entry(
    messages: list[dict],
    *,
    source_item_id: str = "x",
    compressed: bool = False,
) -> ChatTurnEntry:
    return ChatTurnEntry(
        messages=messages, source_item_id=source_item_id, compressed=compressed
    )


def _user_msg(text: str) -> dict:
    return {"role": "user", "content": text}


def _assistant_msg(text: str) -> dict:
    return {"role": "assistant", "content": text}


def _tool_msg(content: str) -> dict:
    return {"role": "tool", "content": content}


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


def _named_tool_msg(tool_call_id: str, name: str, content: str) -> dict:
    return {
        "role": "tool",
        "content": content,
        "tool_call_id": tool_call_id,
        "name": name,
    }


# ---------------------------------------------------------------------------
# _truncate_tool_results
# ---------------------------------------------------------------------------


def test_truncate_tool_results_short_passthrough():
    msgs = [_tool_msg("short")]
    result = _truncate_tool_results(msgs, max_chars=100)
    assert result[0]["content"] == "short"


def test_truncate_tool_results_long_truncated():
    msgs = [_tool_msg("x" * 30)]
    result = _truncate_tool_results(msgs, max_chars=10)
    assert len(result[0]["content"]) == 11  # 10 chars + "…"
    assert result[0]["content"].endswith("…")


def test_truncate_tool_results_non_tool_untouched():
    msgs = [_assistant_msg("a" * 30)]
    result = _truncate_tool_results(msgs, max_chars=5)
    assert result[0]["content"] == "a" * 30


# ---------------------------------------------------------------------------
# get_turn_history
# ---------------------------------------------------------------------------


def test_get_turn_history_empty_queue():
    backend, _ = _make_backend()
    result = backend.get_turn_history(session_key="s1", max_messages=100)
    assert result == []


def test_get_turn_history_returns_only_uncompressed():
    backend, _ = _make_backend()
    queue = backend._get_queue("s1")
    queue.append(_make_entry([_user_msg("old")], compressed=True))
    queue.append(
        _make_entry([_user_msg("new"), _assistant_msg("reply")], compressed=False)
    )

    result = backend.get_turn_history(session_key="s1", max_messages=100)
    assert len(result) == 2
    assert result[0]["content"] == "new"
    assert result[1]["content"] == "reply"


def test_get_turn_history_max_messages_truncates():
    backend, _ = _make_backend()
    queue = backend._get_queue("s1")
    for i in range(5):
        queue.append(_make_entry([_user_msg(f"msg{i}"), _assistant_msg(f"ans{i}")]))

    result = backend.get_turn_history(session_key="s1", max_messages=4)
    assert len(result) == 4
    assert result[0]["content"] == "msg3"


def test_get_turn_history_returns_empty_list_not_none():
    backend, _ = _make_backend()
    result = backend.get_turn_history(session_key="s1", max_messages=10)
    # Must be [] not None — signals backend owns its own history
    assert result is not None
    assert result == []


# ---------------------------------------------------------------------------
# ingest_turn
# ---------------------------------------------------------------------------


def test_ingest_turn_appends_to_queue():
    backend, store = _make_backend()
    msgs = [_user_msg("hello"), _assistant_msg("hi")]
    backend.ingest_turn(session_key="s1", messages=msgs)

    queue = backend._get_queue("s1")
    assert len(queue) == 1
    assert queue[0].messages[0]["content"] == "hello"
    assert not queue[0].compressed


def test_ingest_turn_returns_queue_stats():
    backend, store = _make_backend()
    msgs = [_user_msg("hello"), _assistant_msg("hi")]
    stats = backend.ingest_turn(session_key="s1", messages=msgs)

    assert isinstance(stats, TurnIngestStats)
    assert stats.queue_total == 1
    assert stats.uncompressed_turns == 1
    assert stats.compressed_turns == 0
    assert stats.compression_triggered is False


def test_ingest_turn_empty_returns_zero_stats():
    backend, store = _make_backend()
    stats = backend.ingest_turn(session_key="s1", messages=[])

    assert isinstance(stats, TurnIngestStats)
    assert stats.queue_total == 0
    assert stats.compression_triggered is False


def test_ingest_turn_calls_append_source_item():
    backend, store = _make_backend()
    msgs = [_user_msg("hello")]
    backend.ingest_turn(session_key="s1", messages=msgs)

    store.append_source_item.assert_called_once()
    item: SourceItem = store.append_source_item.call_args[0][0]
    assert item.session_id == "uuid-test-session"
    assert item.user_id == "u1"
    assert item.metadata["memory_compression"]["status"] == "pending"


def test_ingest_turn_preserves_source_item_metadata():
    backend, store = _make_backend()
    backend.ingest_turn(
        session_key="s1",
        messages=[_user_msg("hello")],
        source_item_metadata={"input_mode": "voice"},
    )

    item: SourceItem = store.append_source_item.call_args[0][0]
    assert item.metadata["input_mode"] == "voice"
    assert item.metadata["memory_compression"]["status"] == "pending"


def test_ingest_turn_truncates_tool_results():
    backend, store = _make_backend(tool_result_max_chars=5)
    msgs = [_user_msg("q"), _tool_msg("x" * 30)]
    backend.ingest_turn(session_key="s1", messages=msgs)

    queue = backend._get_queue("s1")
    tool_msg = queue[0].messages[1]
    assert len(tool_msg["content"]) == 6  # 5 chars + "…"


def test_ingest_turn_empty_is_noop():
    backend, store = _make_backend()
    backend.ingest_turn(session_key="s1", messages=[])

    store.append_source_item.assert_not_called()
    assert len(backend._get_queue("s1")) == 0


# ---------------------------------------------------------------------------
# _check_emergency
# ---------------------------------------------------------------------------


def test_check_emergency_no_action_under_limit():
    # queue_hard_limit=4 → compress_trigger_turns+compress_context_turns must be < 4
    backend, _ = _make_backend(
        queue_hard_limit=4, compress_trigger_turns=2, compress_context_turns=1
    )
    queue = backend._get_queue("s1")
    for _ in range(4):
        queue.append(_make_entry([_user_msg("x")]))

    backend._check_emergency("s1", queue)
    assert len(queue) == 4


def test_check_emergency_evicts_oldest_when_over_limit():
    # queue_hard_limit=3 → compress_trigger_turns+compress_context_turns must be < 3
    backend, _ = _make_backend(
        queue_hard_limit=3, compress_trigger_turns=2, compress_context_turns=0
    )
    queue = backend._get_queue("s1")
    for i in range(4):
        queue.append(_make_entry([_user_msg(f"msg{i}")]))

    backend._check_emergency("s1", queue)

    assert len(queue) == 3
    assert queue[0].messages[0]["content"] == "msg1"


def test_check_emergency_evicts_compressed_from_front():
    # queue_hard_limit=2 → use minimal compress params
    backend, _ = _make_backend(
        queue_hard_limit=2,
        compress_trigger_turns=1,
        compress_batch_size=1,
        compress_context_turns=0,
    )
    queue = backend._get_queue("s1")
    queue.append(_make_entry([_user_msg("oldest")], compressed=True))
    queue.append(_make_entry([_user_msg("mid")], compressed=False))
    queue.append(_make_entry([_user_msg("newest")], compressed=False))

    backend._check_emergency("s1", queue)

    assert len(queue) == 2
    assert queue[0].messages[0]["content"] == "mid"


def test_check_emergency_logs_error():
    backend, _ = _make_backend(
        queue_hard_limit=2,
        compress_trigger_turns=1,
        compress_batch_size=1,
        compress_context_turns=0,
    )
    queue = backend._get_queue("s1")
    for i in range(3):
        queue.append(_make_entry([_user_msg(f"m{i}")]))

    with patch("nanobot.agent.memstore_memory_backend.logger") as mock_logger:
        backend._check_emergency("s1", queue)
        mock_logger.error.assert_called_once()
        assert "hard limit" in mock_logger.error.call_args[0][0]


# ---------------------------------------------------------------------------
# get_context_memory
# ---------------------------------------------------------------------------


def test_get_context_memory_empty_user_text():
    backend, store = _make_backend()
    result = backend.get_context_memory(session_key="s1", user_text="", l1_history=[])
    assert result == []
    store.search_memory.assert_not_called()


def test_get_context_memory_calls_search_with_user_text():
    backend, store = _make_backend(l2_top_k=5)
    store.search_memory.return_value = []

    backend.get_context_memory(session_key="s1", user_text="find this", l1_history=[])

    store.search_memory.assert_called_once()
    call_kwargs = store.search_memory.call_args.kwargs
    assert call_kwargs["query"] == "find this"
    assert call_kwargs["top_k"] == 5


def test_get_context_memory_respects_plan_top_k():
    backend, store = _make_backend(l2_top_k=5)
    store.search_memory.return_value = []
    plan = MemoryRetrievalPlan(top_k=12)

    backend.get_context_memory(
        session_key="s1", user_text="query", l1_history=[], plan=plan
    )

    call_kwargs = store.search_memory.call_args.kwargs
    assert call_kwargs["top_k"] == 12


def test_get_context_memory_wraps_results_as_memory_items():
    backend, store = _make_backend()

    store_item = StoreMemoryItem(
        user_id="u1", source_item_id="s", memory_kind="episodic", text="remembered fact"
    )
    store_item.id = "mem-1"
    store.search_memory.return_value = [MemorySearchResult(item=store_item, score=0.9)]

    results = backend.get_context_memory(
        session_key="s1", user_text="query", l1_history=[]
    )

    assert len(results) == 1
    assert results[0].text == "remembered fact"
    assert results[0].tier == "l2"
    assert results[0].score == 0.9


def test_get_context_memory_returns_empty_on_store_exception():
    backend, store = _make_backend()
    store.search_memory.side_effect = RuntimeError("db error")

    result = backend.get_context_memory(
        session_key="s1", user_text="query", l1_history=[]
    )
    assert result == []


# ---------------------------------------------------------------------------
# capabilities
# ---------------------------------------------------------------------------


def test_capabilities_includes_expected_features():
    backend, _ = _make_backend()
    caps = backend.capabilities()
    assert "turn_history" in caps.features
    assert "l2_search" in caps.features
    assert "source_items" in caps.features
    assert caps.async_ingest is True


# ---------------------------------------------------------------------------
# _compress_batch_async
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_compress_batch_marks_entries_compressed():
    backend, _ = _make_backend(compress_batch_size=2, compress_context_turns=4)
    backend._compressor.compress = AsyncMock(
        return_value=CompressResult(
            success=True,
            prompt_messages=[],
            raw_llm_output="",
            produced_items=[],
            latency_ms=0.0,
        )
    )

    queue = backend._get_queue("s1")
    for i in range(4):
        queue.append(_make_entry([_user_msg(f"m{i}")]))

    await backend._compress_batch_async("s1")

    compressed = [e for e in queue if e.compressed]
    uncompressed = [e for e in queue if not e.compressed]
    assert len(compressed) == 2
    assert len(uncompressed) == 2


@pytest.mark.asyncio
async def test_compress_batch_marks_source_items_metadata_compressed():
    backend, store = _make_backend(compress_batch_size=2)
    backend._compressor.compress = AsyncMock(
        return_value=CompressResult(
            success=True,
            prompt_messages=[],
            raw_llm_output="",
            produced_items=[{"text": "memory"}],
            filtered_items=[{"text": "filtered"}],
            latency_ms=0.0,
        )
    )

    queue = backend._get_queue("s1")
    queue.append(_make_entry([_user_msg("m0")], source_item_id="src-0"))
    queue.append(_make_entry([_user_msg("m1")], source_item_id="src-1"))

    await backend._compress_batch_async("s1")

    calls = store.update_source_item_metadata.call_args_list
    assert [call.kwargs["source_item_id"] for call in calls] == ["src-0", "src-1"]
    metadata = calls[0].kwargs["metadata_patch"]["memory_compression"]
    assert metadata["status"] == "compressed"
    assert metadata["produced_item_count"] == 1
    assert metadata["filtered_item_count"] == 1
    assert metadata["compression_id"]


@pytest.mark.asyncio
async def test_compress_batch_trims_old_compressed_entries():
    backend, _ = _make_backend(compress_batch_size=2, compress_context_turns=2)
    backend._compressor.compress = AsyncMock(
        return_value=CompressResult(
            success=True,
            prompt_messages=[],
            raw_llm_output="",
            produced_items=[],
            latency_ms=0.0,
        )
    )

    queue = backend._get_queue("s1")
    for i in range(3):
        queue.append(_make_entry([_user_msg(f"old{i}")], compressed=True))
    queue.append(_make_entry([_user_msg("new0")]))
    queue.append(_make_entry([_user_msg("new1")]))

    await backend._compress_batch_async("s1")

    compressed = [e for e in queue if e.compressed]
    # 3 pre-existing + 2 new = 5 total, trim to compress_context_turns=2
    assert len(compressed) == 2
    assert compressed[0].messages[0]["content"] == "new0"
    assert compressed[1].messages[0]["content"] == "new1"


@pytest.mark.asyncio
async def test_compress_batch_skips_marking_on_compressor_failure():
    backend, store = _make_backend(compress_batch_size=2)
    backend._compressor.compress = AsyncMock(
        return_value=CompressResult(
            success=False,
            prompt_messages=[],
            raw_llm_output="",
            produced_items=[],
            latency_ms=0.0,
            error="fail",
        )
    )

    queue = backend._get_queue("s1")
    queue.append(_make_entry([_user_msg("m0")], source_item_id="src-0"))
    queue.append(_make_entry([_user_msg("m1")], source_item_id="src-1"))

    await backend._compress_batch_async("s1")

    assert not any(e.compressed for e in queue)
    calls = store.update_source_item_metadata.call_args_list
    assert [call.kwargs["source_item_id"] for call in calls] == ["src-0", "src-1"]
    metadata = calls[0].kwargs["metadata_patch"]["memory_compression"]
    assert metadata["status"] == "failed"
    assert metadata["error"] == "fail"


@pytest.mark.asyncio
async def test_compress_batch_passes_prev_and_target_to_compressor():
    backend, _ = _make_backend(compress_batch_size=2, compress_context_turns=1)
    backend._compressor.compress = AsyncMock(
        return_value=CompressResult(
            success=True,
            prompt_messages=[],
            raw_llm_output="",
            produced_items=[],
            latency_ms=0.0,
        )
    )

    queue = backend._get_queue("s1")
    prev_entry = _make_entry([_user_msg("prev")], compressed=True)
    queue.append(prev_entry)
    queue.append(_make_entry([_user_msg("t0")]))
    queue.append(_make_entry([_user_msg("t1")]))

    await backend._compress_batch_async("s1")

    call_args = backend._compressor.compress.call_args
    assert call_args.args[1] == [prev_entry]  # prev_entries
    assert len(call_args.args[2]) == 2  # target_entries


@pytest.mark.asyncio
async def test_compress_batch_uses_projected_entries_for_compressor():
    backend, _ = _make_backend(compress_batch_size=1)
    backend._compressor.compress = AsyncMock(
        return_value=CompressResult(
            success=True,
            prompt_messages=[],
            raw_llm_output="",
            produced_items=[],
            latency_ms=0.0,
        )
    )

    raw_messages = [
        _user_msg("weather?"),
        _assistant_tool_call("call-1", "read_skill", {"name": "weather"}),
        _named_tool_msg(
            "call-1",
            "read_skill",
            "Skill: weather\n\n# Weather\n\n--units metric|imperial\n",
        ),
        _assistant_msg("I checked the weather."),
    ]
    queue = backend._get_queue("s1")
    queue.append(ChatTurnEntry(messages=raw_messages, source_item_id="src-raw"))

    await backend._compress_batch_async("s1")

    call_args = backend._compressor.compress.call_args
    projected_targets = call_args.args[2]
    assert len(projected_targets) == 1
    assert projected_targets[0].source_item_id == "src-raw"
    assert queue[0].messages == raw_messages

    projected_text = "\n".join(
        str(message.get("content", "")) for message in projected_targets[0].messages
    )
    assert "read_skill(weather) succeeded" in projected_text
    assert "SKILL.md content omitted" in projected_text
    assert "--units metric|imperial" not in projected_text
    assert all(
        message.get("role") != "tool" for message in projected_targets[0].messages
    )
    assert all(
        "tool_calls" not in message for message in projected_targets[0].messages
    )


# ---------------------------------------------------------------------------
# recover
# ---------------------------------------------------------------------------


def _make_source_item(
    messages: list[dict],
    *,
    id_: str,
    session_id: str = "s1",
    metadata: dict | None = None,
) -> SourceItem:
    item = SourceItem(
        source_type="chat_turn",
        user_id="u1",
        session_id=session_id,
        content=messages,
        metadata=metadata or {},
    )
    item.id = id_
    return item


def test_recover_populates_queue_as_uncompressed_without_compression_evidence():
    backend, store = _make_backend(compress_context_turns=4)
    # store returns desc order (newest first)
    store.list_source_items.return_value = [
        _make_source_item([_user_msg("b"), _assistant_msg("b reply")], id_="s2"),
        _make_source_item([_user_msg("a"), _assistant_msg("a reply")], id_="s1"),
    ]

    backend.recover("sess1")

    queue = list(backend._get_queue("sess1"))
    assert len(queue) == 2
    assert not any(e.compressed for e in queue)
    # after reverse: chronological order (oldest first)
    assert queue[0].source_item_id == "s1"
    assert queue[1].source_item_id == "s2"


def test_recover_uses_queue_hard_limit_as_limit():
    backend, store = _make_backend(compress_context_turns=3, queue_hard_limit=12)
    backend._session_id_cache["sess1"] = "sess1"
    store.list_source_items.return_value = []

    backend.recover("sess1")

    store.list_source_items.assert_called_once_with(
        user_id="u1",
        session_id="sess1",
        limit=12,
        order="desc",
    )


def test_recover_reverses_order_to_chronological():
    backend, store = _make_backend(compress_context_turns=4)
    # store returns desc order (newest first)
    store.list_source_items.return_value = [
        _make_source_item(
            [_user_msg("newest"), _assistant_msg("newest reply")], id_="s3"
        ),
        _make_source_item(
            [_user_msg("middle"), _assistant_msg("middle reply")], id_="s2"
        ),
        _make_source_item(
            [_user_msg("oldest"), _assistant_msg("oldest reply")], id_="s1"
        ),
    ]

    backend.recover("sess1")

    queue = list(backend._get_queue("sess1"))
    # after reverse: oldest first
    assert queue[0].source_item_id == "s1"
    assert queue[2].source_item_id == "s3"


def test_recover_is_noop_if_queue_already_populated():
    backend, store = _make_backend()
    backend._get_queue("sess1").append(_make_entry([_user_msg("existing")]))

    backend.recover("sess1")

    store.list_source_items.assert_not_called()


def test_recover_is_noop_if_no_source_items():
    backend, store = _make_backend()
    store.list_source_items.return_value = []

    backend.recover("sess1")

    assert "sess1" not in backend._queues or len(backend._queues["sess1"]) == 0


def test_recover_handles_store_exception_gracefully():
    backend, store = _make_backend()
    store.list_source_items.side_effect = RuntimeError("db error")

    backend.recover("sess1")  # should not raise

    assert "sess1" not in backend._queues or len(backend._queues.get("sess1", [])) == 0


def test_recover_marks_metadata_compressed_source_items_compressed():
    backend, store = _make_backend(compress_context_turns=4)
    store.list_source_items.return_value = [
        _make_source_item([_user_msg("b"), _assistant_msg("b reply")], id_="s2"),
        _make_source_item(
            [_user_msg("a"), _assistant_msg("a reply")],
            id_="s1",
            metadata={"memory_compression": {"status": "compressed"}},
        ),
    ]

    backend.recover("sess1")

    queue = list(backend._get_queue("sess1"))
    assert [e.source_item_id for e in queue] == ["s1", "s2"]
    assert [e.compressed for e in queue] == [True, False]


def test_recover_does_not_leave_compressed_turn_after_uncompressed_gap():
    backend, store = _make_backend(compress_context_turns=4)
    store.list_source_items.return_value = [
        _make_source_item(
            [_user_msg("second"), _assistant_msg("second reply")],
            id_="s2",
            metadata={"memory_compression": {"status": "compressed"}},
        ),
        _make_source_item(
            [_user_msg("first"), _assistant_msg("first reply")], id_="s1"
        ),
    ]

    backend.recover("sess1")

    queue = list(backend._get_queue("sess1"))
    assert [e.source_item_id for e in queue] == ["s1", "s2"]
    assert [e.compressed for e in queue] == [False, False]


def test_recover_does_not_treat_memory_items_as_compression_state():
    backend, store = _make_backend(compress_context_turns=4)
    store.list_source_items.return_value = [
        _make_source_item([_user_msg("a"), _assistant_msg("reply")], id_="s1"),
    ]
    store.fetch_memory_items.return_value = [
        StoreMemoryItem(user_id="u1", source_item_id="s1", memory_kind="fact", text="a")
    ]

    backend.recover("sess1")

    queue = list(backend._get_queue("sess1"))
    assert len(queue) == 1
    assert queue[0].compressed is False
    store.fetch_memory_items.assert_not_called()


def test_recover_skips_incomplete_user_only_turns():
    backend, store = _make_backend(compress_context_turns=4)
    store.list_source_items.return_value = [
        _make_source_item([_user_msg("replay-prone request")], id_="broken"),
        _make_source_item(
            [_user_msg("complete"), _assistant_msg("done")], id_="complete"
        ),
    ]

    backend.recover("sess1")

    queue = list(backend._get_queue("sess1"))
    assert [entry.source_item_id for entry in queue] == ["complete"]
    history = backend.get_turn_history(session_key="sess1", max_messages=100)
    assert [message["content"] for message in history] == ["complete", "done"]


def test_get_turn_history_skips_incomplete_in_memory_turns():
    backend, _ = _make_backend()
    queue = backend._get_queue("sess1")
    queue.append(_make_entry([_user_msg("replay-prone request")]))
    queue.append(_make_entry([_user_msg("complete"), _assistant_msg("done")]))

    history = backend.get_turn_history(session_key="sess1", max_messages=100)

    assert [message["content"] for message in history] == ["complete", "done"]


def test_recover_get_turn_history_returns_recovered_uncompressed_messages():
    backend, store = _make_backend(compress_context_turns=4)
    store.list_source_items.return_value = [
        _make_source_item([_user_msg("a"), _assistant_msg("b")], id_="s1"),
    ]

    backend.recover("sess1")

    history = backend.get_turn_history(session_key="sess1", max_messages=100)
    assert [msg["content"] for msg in history] == ["a", "b"]


def test_fetch_l2_context_includes_legacy_session_key_items():
    backend, store = _make_backend(compress_l2_context_limit=2)
    backend._session_id_cache["sess1"] = "uuid-sess1"
    uuid_item = StoreMemoryItem(
        user_id="u1",
        source_item_id="src-uuid",
        memory_kind="conversation",
        text="uuid memory",
        session_id="uuid-sess1",
    )
    legacy_item = StoreMemoryItem(
        user_id="u1",
        source_item_id="src-legacy",
        memory_kind="conversation",
        text="legacy memory",
        session_id="sess1",
    )
    store.list_memory_items.side_effect = [[uuid_item], [legacy_item]]

    items = backend._fetch_l2_context("sess1")

    assert [item.text for item in items] == ["uuid memory", "legacy memory"]
    assert store.list_memory_items.call_args_list[0].kwargs["session_id"] == "uuid-sess1"
    assert store.list_memory_items.call_args_list[1].kwargs["session_id"] == "sess1"


# ---------------------------------------------------------------------------
# _maybe_trigger_compression (task scheduling)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_maybe_trigger_compression_launches_task():
    import asyncio

    backend, _ = _make_backend(compress_trigger_turns=2, compress_batch_size=2)
    backend._compressor.compress = AsyncMock(
        return_value=CompressResult(
            success=True,
            prompt_messages=[],
            raw_llm_output="",
            produced_items=[],
            latency_ms=0.0,
        )
    )

    queue = backend._get_queue("s1")
    for i in range(3):
        queue.append(_make_entry([_user_msg(f"m{i}")]))

    backend._maybe_trigger_compression("s1", queue)
    assert "s1" in backend._compressing

    await asyncio.sleep(0)
    await asyncio.sleep(0)

    backend._compressor.compress.assert_called_once()


@pytest.mark.asyncio
async def test_maybe_trigger_compression_launches_at_exact_threshold():
    import asyncio

    backend, _ = _make_backend(compress_trigger_turns=2, compress_batch_size=1)
    backend._compressor.compress = AsyncMock(
        return_value=CompressResult(
            success=True,
            prompt_messages=[],
            raw_llm_output="",
            produced_items=[],
            latency_ms=0.0,
        )
    )

    queue = backend._get_queue("s1")
    for i in range(2):
        queue.append(_make_entry([_user_msg(f"m{i}")]))

    triggered = backend._maybe_trigger_compression("s1", queue)
    assert triggered is True

    await asyncio.sleep(0)
    await asyncio.sleep(0)

    backend._compressor.compress.assert_called_once()


@pytest.mark.asyncio
async def test_maybe_trigger_compression_no_duplicate_task():
    backend, _ = _make_backend(compress_trigger_turns=2)
    backend._compressor.compress = AsyncMock(
        return_value=CompressResult(
            success=True,
            prompt_messages=[],
            raw_llm_output="",
            produced_items=[],
            latency_ms=0.0,
        )
    )

    queue = backend._get_queue("s1")
    for i in range(3):
        queue.append(_make_entry([_user_msg(f"m{i}")]))

    backend._maybe_trigger_compression("s1", queue)
    task_count = len(backend._compression_tasks)
    backend._maybe_trigger_compression("s1", queue)  # already compressing
    assert len(backend._compression_tasks) == task_count


# ---------------------------------------------------------------------------
# _drain_session
# ---------------------------------------------------------------------------


def _ok_compress_result() -> CompressResult:
    return CompressResult(
        success=True,
        prompt_messages=[],
        raw_llm_output="",
        produced_items=[],
        latency_ms=0.0,
    )


def _fail_compress_result() -> CompressResult:
    return CompressResult(
        success=False,
        prompt_messages=[],
        raw_llm_output="",
        produced_items=[],
        latency_ms=0.0,
        error="fail",
    )


@pytest.mark.asyncio
async def test_drain_session_no_queue_is_noop():
    backend, _ = _make_backend()
    # session "unknown" has no queue — must not raise
    await backend._drain_session("unknown")


@pytest.mark.asyncio
async def test_drain_session_already_compressed_skips_compressor():
    backend, _ = _make_backend(compress_batch_size=2)
    backend._compressor.compress = AsyncMock(return_value=_ok_compress_result())
    queue = backend._get_queue("s1")
    for i in range(3):
        queue.append(_make_entry([_user_msg(f"m{i}")], compressed=True))

    await backend._drain_session("s1")

    backend._compressor.compress.assert_not_called()


@pytest.mark.asyncio
async def test_drain_session_compresses_all_turns():
    backend, _ = _make_backend(compress_batch_size=2, lookahead_turns=0)
    backend._compressor.compress = AsyncMock(return_value=_ok_compress_result())
    queue = backend._get_queue("s1")
    for i in range(6):
        queue.append(_make_entry([_user_msg(f"m{i}")]))

    await backend._drain_session("s1")

    assert all(e.compressed for e in queue)


@pytest.mark.asyncio
async def test_drain_session_last_batch_has_no_lookahead():
    """Simulates a realistic drain: 8 turns, batch=2, lookahead=1, prev_context=3, l2_context=2.

    Expected batches:
      call 1: prev=[],         target=[m0,m1], lookahead=[m2], l2=[fact0,fact1]
      call 2: prev=[m0,m1],    target=[m2,m3], lookahead=[m4], l2=[fact0,fact1]
      call 3: prev=[m1,m2,m3], target=[m4,m5], lookahead=[m6], l2=[fact0,fact1]
      call 4: prev=[m3,m4,m5], target=[m6,m7], lookahead=[],   l2=[fact0,fact1]  ← last batch
    """
    backend, store = _make_backend(
        compress_batch_size=2,
        lookahead_turns=1,
        compress_context_turns=3,
        compress_l2_context_limit=2,
    )

    # _fetch_l2_context looks up session_id from this cache; normally populated by ingest_turn
    backend._session_id_cache["s1"] = "uuid-test-session"

    l2_item_0 = StoreMemoryItem(
        user_id="u1", source_item_id="x", memory_kind="fact", text="fact0"
    )
    l2_item_1 = StoreMemoryItem(
        user_id="u1", source_item_id="x", memory_kind="fact", text="fact1"
    )
    store.list_memory_items.return_value = [l2_item_0, l2_item_1]

    def _text(entries: list) -> list[str]:
        return [e.messages[0]["content"] for e in entries]

    def _l2_text(items: list) -> list[str]:
        return [item.text for item in items]

    captured: list[dict] = []
    captured_session_ids: list[str | None] = []

    async def _capture(session_key, prev, target, l2, lookahead, *, session_id=None):
        captured_session_ids.append(session_id)
        captured.append(
            {
                "prev": _text(prev),
                "target": _text(target),
                "lookahead": _text(lookahead),
                "l2": _l2_text(l2),
            }
        )
        return _ok_compress_result()

    backend._compressor.compress = _capture
    queue = backend._get_queue("s1")
    for i in range(8):
        queue.append(_make_entry([_user_msg(f"m{i}")]))

    await backend._drain_session("s1")

    assert all(e.compressed for e in queue)
    assert len(captured) == 4
    assert captured_session_ids == ["uuid-test-session"] * 4
    l2_expected = ["fact0", "fact1"]
    assert captured[0] == {
        "prev": [],
        "target": ["m0", "m1"],
        "lookahead": ["m2"],
        "l2": l2_expected,
    }
    assert captured[1] == {
        "prev": ["m0", "m1"],
        "target": ["m2", "m3"],
        "lookahead": ["m4"],
        "l2": l2_expected,
    }
    assert captured[2] == {
        "prev": ["m1", "m2", "m3"],
        "target": ["m4", "m5"],
        "lookahead": ["m6"],
        "l2": l2_expected,
    }
    assert captured[3] == {
        "prev": ["m3", "m4", "m5"],
        "target": ["m6", "m7"],
        "lookahead": [],
        "l2": l2_expected,
    }


@pytest.mark.asyncio
async def test_drain_session_stops_on_compression_failure():
    backend, _ = _make_backend(compress_batch_size=2)
    backend._compressor.compress = AsyncMock(return_value=_fail_compress_result())
    queue = backend._get_queue("s1")
    for i in range(4):
        queue.append(_make_entry([_user_msg(f"m{i}")]))

    await backend._drain_session("s1")

    assert not any(e.compressed for e in queue)


@pytest.mark.asyncio
async def test_drain_session_max_iters_logs_warning():
    backend, _ = _make_backend(compress_batch_size=2)
    queue = backend._get_queue("s1")
    for i in range(4):
        queue.append(_make_entry([_user_msg(f"m{i}")]))

    # Return True but never mark entries compressed → loop runs to max_iters
    with patch.object(
        backend, "_compress_batch_async", new=AsyncMock(return_value=True)
    ):
        with patch("nanobot.agent.memstore_memory_backend.logger") as mock_logger:
            await backend._drain_session("s1")
            warning_calls = [c[0][0] for c in mock_logger.warning.call_args_list]
            assert any("gave up" in msg for msg in warning_calls)
