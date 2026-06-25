"""Tests for the deterministic dual-thinking runtime router (V1, shadow)."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from nanobot.agent.runtime_router import (
    PATH_DIRECT_LOCAL,
    PATH_SLOW_AGENT,
    RuntimeRouter,
    normalize,
)
from nanobot.config.schema import DirectLocalConfig, DualThinkingConfig
from nanobot.core.runtime_request import RuntimeRequest


def _request(
    text: str, *, output_mode: str | None = None, is_system: bool = False
) -> RuntimeRequest:
    return RuntimeRequest(
        session_key="voice:main",
        channel="system" if is_system else "voice",
        chat_id="voice:main",
        sender_id="user",
        message_id="msg-1",
        content=text,
        timestamp=datetime.now(timezone.utc),
        client_output_mode=output_mode,
        is_system=is_system,
    )


def _router(**overrides) -> RuntimeRouter:
    config = DualThinkingConfig(enabled=True, mode="shadow", **overrides)
    return RuntimeRouter(config)


# --- normalize() -----------------------------------------------------------


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("现在几点钟？", "现在几点钟"),
        ("  What time is it?  ", "what time is it"),
        ("现在几点钟，顺便提醒我", "现在几点钟,顺便提醒我"),  # interior comma preserved
        ("１２３", "123"),  # full-width digits -> half-width
        ("今天几号。", "今天几号"),  # CJK full stop stripped at boundary
        ("", ""),
    ],
)
def test_normalize(raw: str, expected: str) -> None:
    assert normalize(raw) == expected


# --- Phase 1 test matrix (design §13) --------------------------------------


@pytest.mark.parametrize(
    "text, expected_path, expected_intent",
    [
        ("现在几点钟？", PATH_DIRECT_LOCAL, "current_time"),
        ("几点了？", PATH_DIRECT_LOCAL, "current_time"),
        ("今天星期几？", PATH_DIRECT_LOCAL, "weekday"),
        ("今天几号？", PATH_DIRECT_LOCAL, "current_date"),
        ("What time is it?", PATH_DIRECT_LOCAL, "current_time"),
        ("请问现在几点了？", PATH_SLOW_AGENT, None),
        ("现在几点呀？", PATH_SLOW_AGENT, None),
        ("现在几点钟，顺便提醒我四点开会", PATH_SLOW_AGENT, None),
        ("我昨天设置的闹钟是几点？", PATH_SLOW_AGENT, None),
        ("现在天气怎么样？", PATH_SLOW_AGENT, None),
        ("取消文化的英文怎么说？", PATH_SLOW_AGENT, None),
        ("今天几号，天气怎么样？", PATH_SLOW_AGENT, None),
    ],
)
def test_route_matrix(
    text: str, expected_path: str, expected_intent: str | None
) -> None:
    decision = _router().decide_stage0(_request(text))
    assert decision is not None
    assert decision.path == expected_path
    if expected_intent is not None:
        assert decision.intents == (expected_intent,)
        assert decision.matched_rules  # at least one allowlist rule recorded
    else:
        # Slow turns carry no executable direct-local intent.
        assert decision.path == PATH_SLOW_AGENT


def test_hard_gate_runs_before_allowlist() -> None:
    # Contains a direct-local-looking phrase but also references past state.
    decision = _router().decide_stage0(_request("我昨天设置的闹钟是几点？"))
    assert decision is not None
    assert decision.path == PATH_SLOW_AGENT
    assert "memory_reference" in decision.blocked_reasons


def test_cancel_culture_avoids_bare_action_substring() -> None:
    decision = _router().decide_stage0(_request("取消文化的英文怎么说？"))
    assert decision is not None
    assert decision.path == PATH_SLOW_AGENT
    # Should be classified as a general question, not a bare 取消 action hit.
    assert "general_question" in decision.blocked_reasons
    assert "action_request" not in decision.blocked_reasons


# --- decision metadata / config gating -------------------------------------


def test_audio_output_adds_voice_reason() -> None:
    decision = _router().decide_stage0(_request("现在几点钟？", output_mode="audio"))
    assert decision is not None
    assert decision.path == PATH_DIRECT_LOCAL
    assert "voice_audio" in decision.reasons


def test_disabled_intent_falls_back_to_slow() -> None:
    router = _router(
        direct_local=DirectLocalConfig(enabled=True, intents=["current_date"])
    )
    decision = router.decide_stage0(_request("现在几点钟？"))
    assert decision is not None
    assert decision.path == PATH_SLOW_AGENT


def test_router_inactive_when_disabled() -> None:
    router = RuntimeRouter(DualThinkingConfig(enabled=False))
    assert router.active is False
    assert router.decide_stage0(_request("现在几点钟？")) is None


def test_router_inactive_when_mode_disabled() -> None:
    router = RuntimeRouter(DualThinkingConfig(enabled=True, mode="disabled"))
    assert router.active is False
    assert router.decide_stage0(_request("现在几点钟？")) is None


def test_system_message_is_not_routed() -> None:
    decision = _router().decide_stage0(_request("现在几点钟？", is_system=True))
    assert decision is None


def test_decision_has_route_id_and_normalized_text() -> None:
    decision = _router().decide_stage0(_request("现在几点钟？"))
    assert decision is not None
    assert decision.route_id.startswith("route-")
    assert decision.normalized_text == "现在几点钟"
    assert decision.rule_engine_version == 1
