"""Deterministic runtime router (dual-thinking V1).

A pure, dependency-light classifier that decides — before heavyweight query
preflight — whether a turn can take a narrow deterministic fast path
(``DIRECT_LOCAL``) or must fall back to the full agent (``SLOW_AGENT``).

The router never calls an LLM, never touches memory/tools/providers, and is
intentionally biased toward the slow path: any uncertainty routes to
``SLOW_AGENT``. See ``docs/dual-thinking-runtime-router-v1-design.md``.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Literal, Pattern
from uuid import uuid4

if TYPE_CHECKING:
    from nanobot.config.schema import DualThinkingConfig
    from nanobot.core.runtime_request import RuntimeRequest

# Route path identifiers (kept as plain strings to match trace/config wire form).
PATH_DIRECT_LOCAL = "direct_local"
PATH_FAST_MODEL = "fast_model"
PATH_SLOW_AGENT = "slow_agent"

# Bump when matcher semantics change so old traces stay interpretable.
RULE_ENGINE_VERSION = 1

# Boundary punctuation/fillers stripped from the start/end during normalization.
# Interior punctuation is intentionally preserved (e.g. clause-separating commas).
_BOUNDARY_STRIP = " \t\r\n?.!,。"


def normalize(text: str) -> str:
    """Normalize raw user text for deterministic matching (see design §7.1).

    Steps: full-width -> half-width, lowercase ASCII, collapse internal
    whitespace, strip boundary sentence punctuation/fillers. Interior
    punctuation (clause-separating commas) is preserved on purpose so the
    compound-request gate can still fire.
    """
    if not text:
        return ""

    converted: list[str] = []
    for ch in text:
        code = ord(ch)
        if 0xFF01 <= code <= 0xFF5E:
            # Full-width ASCII variants -> half-width (？->?, １->1, ，->,).
            converted.append(chr(code - 0xFEE0))
        elif code == 0x3000:
            # Full-width (ideographic) space -> ASCII space.
            converted.append(" ")
        else:
            converted.append(ch)
    s = "".join(converted)

    s = s.lower()
    s = re.sub(r"\s+", " ", s)
    return s.strip(_BOUNDARY_STRIP)


@dataclass(frozen=True)
class IntentRule:
    """One declarative routing rule (see design §7.4).

    ``kind="hard_gate"`` rules force ``SLOW_AGENT`` on a substring/phrase match.
    ``kind="allowlist"`` rules permit ``DIRECT_LOCAL`` only on a full-utterance
    match. Each rule declares at most one ``intent``; the router aggregates
    matched rules into a ``RouteDecision``.
    """

    rule_id: str
    kind: Literal["hard_gate", "allowlist"]
    intent: str | None
    reason: str
    priority: int
    patterns: tuple[Pattern[str], ...]
    examples: tuple[str, ...] = ()

    def matches(self, normalized_text: str) -> bool:
        """Return whether this rule fires on the normalized text."""
        if self.kind == "allowlist":
            return any(p.fullmatch(normalized_text) for p in self.patterns)
        return any(p.search(normalized_text) for p in self.patterns)


@dataclass(frozen=True)
class RouteDecision:
    """Outcome of a Stage-0 routing decision (see design §7, §11).

    V1 has no continuous ``confidence``: a deterministic router should not
    fabricate a probability. Explanation lives in the rule-evidence fields.
    """

    path: str
    intents: tuple[str, ...] = ()
    matched_rules: tuple[str, ...] = ()
    blocked_reasons: tuple[str, ...] = ()
    reasons: tuple[str, ...] = ()
    shadow: bool = True
    normalized_text: str = ""
    route_id: str = field(default_factory=lambda: f"route-{uuid4().hex}")
    latency_ms: float = 0.0
    rule_engine_version: int = RULE_ENGINE_VERSION


def _compile(*patterns: str) -> tuple[Pattern[str], ...]:
    return tuple(re.compile(p) for p in patterns)


# --- Hard slow gates (design §7.2) -----------------------------------------
# Evaluated first, in ascending priority. Any hit forces SLOW_AGENT. Patterns
# are matched against normalized text; English keywords use word boundaries to
# avoid substring traps, Chinese keywords use named phrases.
_HARD_GATES: tuple[IntentRule, ...] = (
    IntentRule(
        rule_id="hard_gate.memory_reference",
        kind="hard_gate",
        intent=None,
        reason="memory_reference",
        priority=10,
        patterns=_compile(
            r"上次",
            r"之前",
            r"刚才",
            r"我们说过",
            r"昨天",
            r"前天",
            r"那个",
            r"\blast time\b",
            r"\bearlier\b",
            r"\bthat one\b",
            r"\bwhat did i say\b",
        ),
    ),
    IntentRule(
        rule_id="hard_gate.external_freshness",
        kind="hard_gate",
        intent=None,
        reason="external_freshness",
        priority=20,
        patterns=_compile(
            r"天气",
            r"新闻",
            r"价格",
            r"股票",
            r"汇率",
            r"最新",
            r"\bweather\b",
            r"\bnews\b",
            r"\bprice\b",
            r"\bstock\b",
            r"\bexchange rate\b",
            r"\blatest\b",
        ),
    ),
    IntentRule(
        rule_id="hard_gate.compound_request",
        kind="hard_gate",
        intent=None,
        reason="compound_request",
        priority=30,
        # Interior clause separators survive normalization; 顺便/还有/另外 and
        # multiple question marks signal more than one ask.
        patterns=_compile(r"[,、;]", r"顺便", r"还有", r"另外", r"\?.*\?"),
    ),
    IntentRule(
        rule_id="hard_gate.general_question",
        kind="hard_gate",
        intent=None,
        reason="general_question",
        priority=40,
        # "X的英文怎么说" / "什么意思" / depth requests. Runs before the action
        # gate so e.g. "取消文化的英文怎么说" gets a clean reason, not a bare
        # 取消 substring action hit.
        patterns=_compile(
            r"怎么说",
            r"什么意思",
            r"的英文",
            r"的中文",
            r"为什么",
            r"解释",
            r"\bexplain in detail\b",
            r"\bcompare\b",
            r"\banalyze\b",
            r"\bthink carefully\b",
            r"\bwhat does\b.*\bmean\b",
        ),
    ),
    IntentRule(
        rule_id="hard_gate.action_request",
        kind="hard_gate",
        intent=None,
        reason="action_request",
        priority=50,
        patterns=_compile(
            r"创建",
            r"设置",
            r"删除",
            r"修改",
            r"发送",
            r"取消",
            r"安排",
            r"提醒",
            r"预订",
            r"\bcreate\b",
            r"\bset\b",
            r"\bdelete\b",
            r"\bupdate\b",
            r"\bsend\b",
            r"\bcancel\b",
            r"\bschedule\b",
            r"\bbuy\b",
            r"\bremind\b",
        ),
    ),
    IntentRule(
        rule_id="hard_gate.high_stakes",
        kind="hard_gate",
        intent=None,
        reason="high_stakes",
        priority=60,
        patterns=_compile(
            r"医疗",
            r"诊断",
            r"法律",
            r"投资",
            r"理财",
            r"\bmedical\b",
            r"\blegal\b",
            r"\bdiagnos",
            r"\binvest",
        ),
    ),
)


# --- Direct-local allowlist (design §7.3) ----------------------------------
# Full-utterance match only. If extra intent appears the utterance won't match
# and falls through to SLOW_AGENT.
_ALLOWLIST: tuple[IntentRule, ...] = (
    IntentRule(
        rule_id="direct_local.current_time.zh",
        kind="allowlist",
        intent="current_time",
        reason="direct_local_allowlist",
        priority=10,
        patterns=_compile(
            r"现在几点钟", r"现在几点", r"几点了", r"现在时间", r"当前时间"
        ),
        examples=("现在几点钟", "几点了"),
    ),
    IntentRule(
        rule_id="direct_local.current_time.en",
        kind="allowlist",
        intent="current_time",
        reason="direct_local_allowlist",
        priority=11,
        patterns=_compile(r"what time is it", r"what'?s the time"),
        examples=("what time is it",),
    ),
    IntentRule(
        rule_id="direct_local.current_date.zh",
        kind="allowlist",
        intent="current_date",
        reason="direct_local_allowlist",
        priority=20,
        patterns=_compile(r"今天几号", r"今天日期", r"今天几月几号"),
        examples=("今天几号",),
    ),
    IntentRule(
        rule_id="direct_local.current_date.en",
        kind="allowlist",
        intent="current_date",
        reason="direct_local_allowlist",
        priority=21,
        patterns=_compile(r"what date is it", r"what'?s the date", r"what is the date"),
        examples=("what's the date",),
    ),
    IntentRule(
        rule_id="direct_local.weekday.zh",
        kind="allowlist",
        intent="weekday",
        reason="direct_local_allowlist",
        priority=30,
        patterns=_compile(r"今天星期几", r"今天周几", r"今天礼拜几"),
        examples=("今天星期几",),
    ),
    IntentRule(
        rule_id="direct_local.weekday.en",
        kind="allowlist",
        intent="weekday",
        reason="direct_local_allowlist",
        priority=31,
        patterns=_compile(r"what day is it", r"what day is it today"),
        examples=("what day is it",),
    ),
)


class RuntimeRouter:
    """Stage-0 deterministic router (see design §7, §9).

    Constructed with the ``dual_thinking`` config. ``decide_stage0`` returns a
    ``RouteDecision`` when the router is enabled, or ``None`` when disabled so
    callers can cheaply skip it.
    """

    def __init__(self, config: "DualThinkingConfig") -> None:
        self._config = config
        self._hard_gates = sorted(_HARD_GATES, key=lambda r: r.priority)
        self._allowlist = sorted(_ALLOWLIST, key=lambda r: r.priority)

    @property
    def active(self) -> bool:
        """Whether the router should run for this configuration."""
        return self._config.enabled and self._config.mode != "disabled"

    @property
    def shadow(self) -> bool:
        """Whether the router is in record-only (shadow) mode."""
        return self._config.mode != "enabled"

    def decide_stage0(self, request: "RuntimeRequest") -> RouteDecision | None:
        """Classify one turn into a route. Returns None when router is inactive.

        Pure and IO-free: looks only at request text and client context.
        """
        if not self.active or request.is_system:
            return None

        started = time.perf_counter()
        normalized = normalize(request.content)
        decision = self._classify(normalized, request)
        latency_ms = (time.perf_counter() - started) * 1000.0

        from dataclasses import replace

        return replace(decision, latency_ms=round(latency_ms, 4))

    def _classify(self, normalized: str, request: "RuntimeRequest") -> RouteDecision:
        shadow = self.shadow

        # 1. Hard slow gates always run first; highest-priority match wins
        #    (design §7.4 returns SLOW_AGENT on the first matching gate).
        for rule in self._hard_gates:
            if rule.matches(normalized):
                return RouteDecision(
                    path=PATH_SLOW_AGENT,
                    intents=(),
                    matched_rules=(rule.rule_id,),
                    blocked_reasons=(rule.reason,),
                    reasons=(rule.reason,),
                    shadow=shadow,
                    normalized_text=normalized,
                )

        # 2. Direct-local allowlist (full-utterance match only).
        allow_hits = [rule for rule in self._allowlist if rule.matches(normalized)]
        intents = tuple(dict.fromkeys(r.intent for r in allow_hits if r.intent))

        # DIRECT_LOCAL requires exactly one enabled intent (design §7 constraints).
        if len(intents) == 1 and self._intent_enabled(intents[0]):
            reasons = ["direct_local_allowlist"]
            if request.client_output_mode == "audio":
                reasons.append("voice_audio")
            return RouteDecision(
                path=PATH_DIRECT_LOCAL,
                intents=intents,
                matched_rules=tuple(r.rule_id for r in allow_hits),
                blocked_reasons=(),
                reasons=tuple(reasons),
                shadow=shadow,
                normalized_text=normalized,
            )

        # 3. Default: slow path.
        if len(intents) > 1:
            blocked = ("multiple_intents",)
        else:
            blocked = ("no_allowlist_match",)
        return RouteDecision(
            path=PATH_SLOW_AGENT,
            intents=intents,
            matched_rules=tuple(r.rule_id for r in allow_hits),
            blocked_reasons=blocked,
            reasons=blocked,
            shadow=shadow,
            normalized_text=normalized,
        )

    def _intent_enabled(self, intent: str) -> bool:
        dl = self._config.direct_local
        return dl.enabled and intent in dl.intents
