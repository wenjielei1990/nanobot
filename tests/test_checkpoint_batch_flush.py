"""Tests for session checkpoint batch-flush behavior in TurnPersistencePipeline."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, call

import pytest

from nanobot.agent.context import DefaultContextAssembler
from nanobot.agent.memory_coordinator import MemoryCoordinator
from nanobot.agent.turn_persistence import TurnPersistencePipeline
from nanobot.core.contracts import LLMOptions
from nanobot.core.runtime_messages import RuntimeMessage
from nanobot.core.runtime_request import RuntimeRequest
from nanobot.session.jsonl_session_store import JsonlSessionStore
from nanobot.session.session import Session


def _make_workspace(tmp_path: Path) -> Path:
    workspace = tmp_path / "workspace"
    workspace.mkdir(parents=True)
    return workspace


def _make_pipeline(
    session_store,
    *,
    checkpoint_save_interval: int = 3,
) -> TurnPersistencePipeline:
    memory_coordinator = MagicMock(spec=MemoryCoordinator)
    memory_coordinator.ingest_turns = MagicMock()
    memory_coordinator.maybe_trigger_consolidation = MagicMock()
    transcript_store = MagicMock()
    transcript_store.append_runtime_messages = MagicMock()

    return TurnPersistencePipeline(
        session_store=session_store,
        transcript_store=transcript_store,
        memory_coordinator=memory_coordinator,
        checkpoint_save_interval=checkpoint_save_interval,
    )


def _make_request(session_key: str = "cli:direct") -> RuntimeRequest:
    from datetime import datetime, timezone

    return RuntimeRequest(
        session_key=session_key,
        channel="cli",
        sender_id="user",
        chat_id="direct",
        message_id="msg-1",
        content="hello",
        timestamp=datetime.now(timezone.utc),
    )


def _make_runtime_messages() -> list[RuntimeMessage]:
    return [
        RuntimeMessage(role="system", content="system prompt"),
        RuntimeMessage(role="user", content="hello"),
        RuntimeMessage(role="assistant", content="hi there"),
    ]


def _persist_one_turn(
    pipeline: TurnPersistencePipeline,
    session,
    session_key: str = "cli:direct",
) -> None:
    pipeline.persist_completed_turn(
        session_key=session_key,
        session=session,
        request=_make_request(session_key),
        history_count=0,
        all_runtime_messages=_make_runtime_messages(),
        is_system=False,
    )


def test_saves_only_at_interval(tmp_path: Path) -> None:
    """With interval=3, first two turns defer; third triggers save."""
    workspace = _make_workspace(tmp_path)
    store = JsonlSessionStore(workspace)
    store.save = MagicMock(wraps=store.save)
    session = store.get_or_create("cli:direct")
    pipeline = _make_pipeline(store, checkpoint_save_interval=3)

    _persist_one_turn(pipeline, session)
    assert store.save.call_count == 0

    _persist_one_turn(pipeline, session)
    assert store.save.call_count == 0

    _persist_one_turn(pipeline, session)
    assert store.save.call_count == 1


def test_counter_resets_after_save(tmp_path: Path) -> None:
    """After a save, the counter resets and next batch starts fresh."""
    workspace = _make_workspace(tmp_path)
    store = JsonlSessionStore(workspace)
    store.save = MagicMock(wraps=store.save)
    session = store.get_or_create("cli:direct")
    pipeline = _make_pipeline(store, checkpoint_save_interval=2)

    # First batch: 2 turns -> 1 save
    _persist_one_turn(pipeline, session)
    _persist_one_turn(pipeline, session)
    assert store.save.call_count == 1

    # Second batch: 2 more turns -> 1 more save
    _persist_one_turn(pipeline, session)
    _persist_one_turn(pipeline, session)
    assert store.save.call_count == 2


def test_independent_counters_per_session(tmp_path: Path) -> None:
    """Different session keys maintain independent turn counters."""
    workspace = _make_workspace(tmp_path)
    store = JsonlSessionStore(workspace)
    store.save = MagicMock(wraps=store.save)
    session_a = store.get_or_create("cli:a")
    session_b = store.get_or_create("cli:b")
    pipeline = _make_pipeline(store, checkpoint_save_interval=2)

    _persist_one_turn(pipeline, session_a, session_key="cli:a")
    _persist_one_turn(pipeline, session_b, session_key="cli:b")
    assert store.save.call_count == 0

    _persist_one_turn(pipeline, session_a, session_key="cli:a")
    assert store.save.call_count == 1  # only session_a hit interval

    _persist_one_turn(pipeline, session_b, session_key="cli:b")
    assert store.save.call_count == 2  # now session_b also hit interval


def test_flush_pending_checkpoints_saves_all_dirty(tmp_path: Path) -> None:
    """flush_pending_checkpoints saves all sessions with unsaved turns."""
    workspace = _make_workspace(tmp_path)
    store = JsonlSessionStore(workspace)
    store.save = MagicMock(wraps=store.save)
    session_a = store.get_or_create("cli:a")
    session_b = store.get_or_create("cli:b")
    pipeline = _make_pipeline(store, checkpoint_save_interval=5)

    _persist_one_turn(pipeline, session_a, session_key="cli:a")
    _persist_one_turn(pipeline, session_b, session_key="cli:b")
    assert store.save.call_count == 0

    pipeline.flush_pending_checkpoints()
    assert store.save.call_count == 2


def test_flush_pending_checkpoints_clears_state(tmp_path: Path) -> None:
    """After flush, internal tracking state is fully cleared."""
    workspace = _make_workspace(tmp_path)
    store = JsonlSessionStore(workspace)
    store.save = MagicMock(wraps=store.save)
    session = store.get_or_create("cli:direct")
    pipeline = _make_pipeline(store, checkpoint_save_interval=5)

    _persist_one_turn(pipeline, session)
    pipeline.flush_pending_checkpoints()
    assert store.save.call_count == 1

    # After flush, counter is reset — next batch starts fresh
    pipeline.flush_pending_checkpoints()
    assert store.save.call_count == 1  # no additional saves


def test_flush_pending_is_noop_when_nothing_pending(tmp_path: Path) -> None:
    """flush_pending_checkpoints is safe to call when there's nothing to flush."""
    workspace = _make_workspace(tmp_path)
    store = JsonlSessionStore(workspace)
    store.save = MagicMock(wraps=store.save)
    pipeline = _make_pipeline(store, checkpoint_save_interval=3)

    pipeline.flush_pending_checkpoints()
    assert store.save.call_count == 0


def test_interval_one_saves_every_turn(tmp_path: Path) -> None:
    """interval=1 preserves the legacy behavior of saving every turn."""
    workspace = _make_workspace(tmp_path)
    store = JsonlSessionStore(workspace)
    store.save = MagicMock(wraps=store.save)
    session = store.get_or_create("cli:direct")
    pipeline = _make_pipeline(store, checkpoint_save_interval=1)

    _persist_one_turn(pipeline, session)
    assert store.save.call_count == 1

    _persist_one_turn(pipeline, session)
    assert store.save.call_count == 2

    _persist_one_turn(pipeline, session)
    assert store.save.call_count == 3


def test_interval_clamped_to_minimum_one() -> None:
    """interval <= 0 is clamped to 1 to prevent division-by-zero or infinite deferral."""
    store = MagicMock()
    pipeline = _make_pipeline(store, checkpoint_save_interval=0)
    assert pipeline._checkpoint_save_interval == 1

    pipeline2 = _make_pipeline(store, checkpoint_save_interval=-5)
    assert pipeline2._checkpoint_save_interval == 1


def test_checkpoint_data_persists_correctly_after_batched_save(tmp_path: Path) -> None:
    """Verify that the actual checkpoint file content is correct after a batched save."""
    workspace = _make_workspace(tmp_path)
    store = JsonlSessionStore(workspace)
    session = store.get_or_create("cli:direct")
    pipeline = _make_pipeline(store, checkpoint_save_interval=2)

    # Turn 1: deferred
    _persist_one_turn(pipeline, session)
    store.invalidate("cli:direct")
    reloaded = store.get_or_create("cli:direct")
    assert len(reloaded.messages) == 0  # not yet saved to disk

    # Restore the in-memory session for turn 2
    store.invalidate("cli:direct")
    store._cache["cli:direct"] = session

    # Turn 2: triggers save (each turn adds user + assistant = 2 messages)
    _persist_one_turn(pipeline, session)
    store.invalidate("cli:direct")
    reloaded = store.get_or_create("cli:direct")
    assert len(reloaded.messages) == 4  # 2 turns × 2 messages each
    assert [m["role"] for m in reloaded.messages] == ["user", "assistant", "user", "assistant"]
