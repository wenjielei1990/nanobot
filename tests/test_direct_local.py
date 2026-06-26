"""Tests for DIRECT_LOCAL answer rendering (dual-thinking V1, Phase 2)."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from nanobot.agent.direct_local import render_direct_local_answer
from nanobot.agent.runtime_router import PATH_DIRECT_LOCAL, RouteDecision
from nanobot.core.runtime_request import RuntimeRequest

# UTC 2026-06-25 09:43 -> Asia/Shanghai (UTC+8) = 17:43 local, a Thursday.
_TS = datetime(2026, 6, 25, 9, 43, tzinfo=timezone.utc)


def _request(*, tz: str | None = "Asia/Shanghai", output_mode: str = "audio") -> RuntimeRequest:
    return RuntimeRequest(
        session_key="voice:main",
        channel="voice",
        chat_id="voice:main",
        sender_id="user",
        message_id="msg-1",
        content="现在几点钟",
        timestamp=_TS,
        client_timezone=tz,
        client_output_mode=output_mode,
    )


def _decision(intent: str, rule_id: str) -> RouteDecision:
    return RouteDecision(
        path=PATH_DIRECT_LOCAL,
        intents=(intent,),
        matched_rules=(rule_id,),
        reasons=("direct_local_allowlist",),
        shadow=False,
        normalized_text="现在几点钟",
    )


@pytest.mark.parametrize(
    "intent, rule_id, expected",
    [
        ("current_time", "direct_local.current_time.zh", "现在是下午5点43分"),
        ("current_time", "direct_local.current_time.en", "It's 5:43 PM."),
        ("current_date", "direct_local.current_date.zh", "今天是6月25日"),
        ("current_date", "direct_local.current_date.en", "It's June 25."),
        ("weekday", "direct_local.weekday.zh", "今天是星期四"),
        ("weekday", "direct_local.weekday.en", "It's Thursday."),
    ],
)
def test_render_answers(intent: str, rule_id: str, expected: str) -> None:
    answer = render_direct_local_answer(_decision(intent, rule_id), _request())
    assert answer == expected


def test_missing_timezone_downgrades_to_none() -> None:
    decision = _decision("current_time", "direct_local.current_time.zh")
    assert render_direct_local_answer(decision, _request(tz=None)) is None
    assert render_direct_local_answer(decision, _request(tz="")) is None


def test_unresolvable_timezone_downgrades_to_none() -> None:
    decision = _decision("current_time", "direct_local.current_time.zh")
    assert render_direct_local_answer(decision, _request(tz="Not/AZone")) is None


def test_multiple_intents_not_rendered() -> None:
    decision = RouteDecision(
        path=PATH_DIRECT_LOCAL,
        intents=("current_time", "current_date"),
        matched_rules=("direct_local.current_time.zh",),
        shadow=False,
    )
    assert render_direct_local_answer(decision, _request()) is None


def test_unknown_intent_not_rendered() -> None:
    decision = _decision("weather", "direct_local.weather.zh")
    assert render_direct_local_answer(decision, _request()) is None


def test_naive_timestamp_assumed_utc() -> None:
    # A tz-naive timestamp is treated as UTC, not local.
    naive_request = RuntimeRequest(
        session_key="voice:main",
        channel="voice",
        chat_id="voice:main",
        sender_id="user",
        message_id="msg-1",
        content="现在几点钟",
        timestamp=datetime(2026, 6, 25, 9, 43),  # naive
        client_timezone="Asia/Shanghai",
    )
    decision = _decision("current_time", "direct_local.current_time.zh")
    assert render_direct_local_answer(decision, naive_request) == "现在是下午5点43分"
