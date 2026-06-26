"""Tests for the AgentLoop DIRECT_LOCAL execution branch (Phase 2)."""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

from nanobot.agent.loop import AgentLoop
from nanobot.agent.runtime_router import (
    PATH_DIRECT_LOCAL,
    PATH_SLOW_AGENT,
    RouteDecision,
)
from nanobot.core.runtime_request import RuntimeRequest

_TS = datetime(2026, 6, 25, 9, 43, tzinfo=timezone.utc)


def _loop() -> AgentLoop:
    """Build an AgentLoop shell with only the deps _try_direct_local touches."""
    loop = object.__new__(AgentLoop)
    loop.turn_persistence_pipeline = MagicMock()
    loop.turn_persistence_pipeline.persist_completed_turn.return_value = None
    return loop


def _request(*, tz: str | None = "Asia/Shanghai") -> RuntimeRequest:
    return RuntimeRequest(
        session_key="voice:main",
        channel="voice",
        chat_id="voice:main",
        sender_id="user",
        message_id="msg-1",
        content="现在几点钟",
        timestamp=_TS,
        client_timezone=tz,
        client_output_mode="audio",
    )


def _decision(*, path: str = PATH_DIRECT_LOCAL, shadow: bool = False) -> RouteDecision:
    return RouteDecision(
        path=path,
        intents=("current_time",) if path == PATH_DIRECT_LOCAL else (),
        matched_rules=("direct_local.current_time.zh",),
        reasons=("direct_local_allowlist",),
        shadow=shadow,
        normalized_text="现在几点钟",
    )


def test_enabled_direct_local_executes_persists_and_emits() -> None:
    loop = _loop()
    session = SimpleNamespace(key="voice:main")
    request = _request()

    event = loop._try_direct_local(_decision(), request, session, None)

    assert event is not None
    assert event.event_type == "assistant.final"
    assert event.content == "现在是下午5点43分"
    assert event.turn_id == request.turn_id

    loop.turn_persistence_pipeline.persist_completed_turn.assert_called_once()
    kwargs = loop.turn_persistence_pipeline.persist_completed_turn.call_args.kwargs
    assert kwargs["history_count"] == 0
    assert kwargs["is_system"] is False
    roles = [m.role for m in kwargs["all_runtime_messages"]]
    assert roles == ["system", "user", "assistant"]
    assert kwargs["all_runtime_messages"][-1].content == "现在是下午5点43分"


def test_shadow_decision_does_not_execute() -> None:
    loop = _loop()
    event = loop._try_direct_local(
        _decision(shadow=True), _request(), SimpleNamespace(key="s"), None
    )
    assert event is None
    loop.turn_persistence_pipeline.persist_completed_turn.assert_not_called()


def test_slow_path_decision_does_not_execute() -> None:
    loop = _loop()
    event = loop._try_direct_local(
        _decision(path=PATH_SLOW_AGENT), _request(), SimpleNamespace(key="s"), None
    )
    assert event is None
    loop.turn_persistence_pipeline.persist_completed_turn.assert_not_called()


def test_missing_timezone_falls_through_without_persisting() -> None:
    loop = _loop()
    event = loop._try_direct_local(
        _decision(), _request(tz=None), SimpleNamespace(key="s"), None
    )
    assert event is None
    loop.turn_persistence_pipeline.persist_completed_turn.assert_not_called()
