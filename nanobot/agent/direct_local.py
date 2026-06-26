"""Deterministic answer rendering for DIRECT_LOCAL turns (dual-thinking V1).

Renders narrow, fully-deterministic answers (current time / date / weekday)
straight from ``RuntimeRequest.timestamp`` and the client timezone, with no
LLM, tool, or retrieval. See design §6.1.

The renderer returns ``None`` when it cannot produce a safe answer (e.g. the
client timezone is missing or unresolvable). Callers must then fall back to the
normal slow path rather than guess — a wrong local time is a user-visible error.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo

if TYPE_CHECKING:
    from nanobot.agent.runtime_router import RouteDecision
    from nanobot.core.runtime_request import RuntimeRequest

_ZH_WEEKDAYS = (
    "星期一",
    "星期二",
    "星期三",
    "星期四",
    "星期五",
    "星期六",
    "星期日",
)


def render_direct_local_answer(
    decision: "RouteDecision", request: "RuntimeRequest"
) -> str | None:
    """Render the spoken/text answer for an eligible DIRECT_LOCAL decision.

    Returns the rendered text, or ``None`` when the turn must be downgraded to
    the slow path (missing/unresolvable timezone, or an unsupported intent).
    """
    if len(decision.intents) != 1:
        return None
    intent = decision.intents[0]

    local = _local_now(request)
    if local is None:
        return None

    language = _language_of(decision)
    if intent == "current_time":
        return _render_time(local, language)
    if intent == "current_date":
        return _render_date(local, language)
    if intent == "weekday":
        return _render_weekday(local, language)
    return None


def _local_now(request: "RuntimeRequest") -> datetime | None:
    """Convert the request timestamp into the client's local time.

    Returns ``None`` when the client timezone is missing or unresolvable, so the
    caller downgrades to the slow path instead of guessing.
    """
    tz_name = request.client_timezone
    if not tz_name:
        return None
    try:
        tz = ZoneInfo(tz_name)
    except Exception:
        return None

    ts = request.timestamp
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    return ts.astimezone(tz)


def _language_of(decision: "RouteDecision") -> str:
    """Answer language follows the matched allowlist rule (design §6.1)."""
    for rule_id in decision.matched_rules:
        if rule_id.endswith(".en"):
            return "en"
        if rule_id.endswith(".zh"):
            return "zh"
    # Fallback: infer from the normalized utterance.
    if any("一" <= ch <= "鿿" for ch in decision.normalized_text):
        return "zh"
    return "en"


def _render_time(local: datetime, language: str) -> str:
    if language == "en":
        hour12 = local.hour % 12 or 12
        meridiem = "AM" if local.hour < 12 else "PM"
        return f"It's {hour12}:{local.minute:02d} {meridiem}."

    hour12 = local.hour % 12 or 12
    period = _zh_period(local.hour)
    if local.minute == 0:
        return f"现在是{period}{hour12}点"
    return f"现在是{period}{hour12}点{local.minute}分"


def _render_date(local: datetime, language: str) -> str:
    if language == "en":
        return f"It's {local.strftime('%B')} {local.day}."
    return f"今天是{local.month}月{local.day}日"


def _render_weekday(local: datetime, language: str) -> str:
    if language == "en":
        return f"It's {local.strftime('%A')}."
    return f"今天是{_ZH_WEEKDAYS[local.weekday()]}"


def _zh_period(hour: int) -> str:
    """Map a 24-hour clock value to a Chinese spoken day period."""
    if hour < 5:
        return "凌晨"
    if hour < 12:
        return "上午"
    if hour == 12:
        return "中午"
    if hour < 18:
        return "下午"
    return "晚上"
