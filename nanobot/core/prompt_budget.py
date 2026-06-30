"""Prompt budget profiling: attribute a provider call's prompt tokens to the
components that make up the prompt.

The goal is observability — knowing *where* prompt tokens go (system base,
skills list, L2 memory, L1 history, tool results, tool schemas, …) so context
compaction decisions are data-driven rather than guesswork.

Token counts are heuristic estimates (no provider tokenizer dependency).
After the provider returns real usage, ``reconcile_with_provider_usage`` records
the truth and exposes the gap as ``unattributed_tokens`` (provider-side message
framing / role tokens / tool-use scaffolding + estimation residual) — the gap is
surfaced explicitly rather than smeared back into the components.
"""

from __future__ import annotations

import json
from collections import defaultdict
from dataclasses import dataclass, field, replace
from math import ceil
from typing import Any, Iterable

# Token kinds with denser-than-prose ASCII packing (structured payloads).
_DENSE_KINDS = {"json", "tool_schema", "code"}


def _is_cjk(ch: str) -> bool:
    """Cheap approximation of "CJK-ish" characters (~1 token each)."""
    code = ord(ch)
    return (
        0x4E00 <= code <= 0x9FFF  # CJK Unified Ideographs
        or 0x3400 <= code <= 0x4DBF  # CJK Extension A
        or 0x3040 <= code <= 0x30FF  # Hiragana + Katakana
        or 0xAC00 <= code <= 0xD7A3  # Hangul syllables
        or 0xF900 <= code <= 0xFAFF  # CJK Compatibility Ideographs
        or 0xFF00 <= code <= 0xFFEF  # Fullwidth / halfwidth forms
    )


def estimate_tokens(text: str, *, kind: str = "text") -> int:
    """Heuristic token estimate without a provider tokenizer.

    CJK ~1 char/token; ASCII ~4 chars/token for prose (~3 for json/code/tool
    schemas, which pack denser); everything else ~2 chars/token.
    """
    if not text:
        return 0
    cjk = 0
    ascii_chars = 0
    for ch in text:
        if ch.isascii():
            ascii_chars += 1
        elif _is_cjk(ch):
            cjk += 1
    other = len(text) - cjk - ascii_chars
    ascii_divisor = 3.0 if kind in _DENSE_KINDS else 4.0
    return ceil(cjk * 1.0 + ascii_chars / ascii_divisor + other / 2.0)


@dataclass
class PromptBudgetComponent:
    """One attributable slice of the prompt (e.g. ``system.skills.list``)."""

    name: str
    chars: int
    estimated_tokens: int
    message_count: int = 0
    # Share of the estimated total (available before the provider call).
    percent_estimated: float | None = None
    # Share of the provider's real prompt_tokens (after reconcile).
    percent: float | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


def make_component(
    name: str,
    texts: str | Iterable[str],
    *,
    kind: str = "text",
    message_count: int | None = None,
    metadata: dict[str, Any] | None = None,
) -> PromptBudgetComponent:
    """Build a component from one or more text pieces."""
    pieces = [texts] if isinstance(texts, str) else list(texts)
    chars = sum(len(t) for t in pieces)
    tokens = sum(estimate_tokens(t, kind=kind) for t in pieces)
    return PromptBudgetComponent(
        name=name,
        chars=chars,
        estimated_tokens=tokens,
        message_count=message_count if message_count is not None else len(pieces),
        metadata=metadata or {},
    )


def _tool_schema_name(tool: dict[str, Any]) -> str:
    function = tool.get("function")
    if isinstance(function, dict):
        name = function.get("name")
        if isinstance(name, str) and name:
            return name
    return "unknown"


def _tool_schema_summaries(
    tool_definitions: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    summaries: list[dict[str, Any]] = []
    for tool in tool_definitions:
        serialized = json.dumps(tool, ensure_ascii=False)
        function = tool.get("function") if isinstance(tool, dict) else None
        description = ""
        parameters: Any = None
        if isinstance(function, dict):
            description = function.get("description") or ""
            parameters = function.get("parameters")
        parameter_chars = (
            len(json.dumps(parameters, ensure_ascii=False)) if parameters else 0
        )
        summaries.append(
            {
                "name": _tool_schema_name(tool),
                "chars": len(serialized),
                "estimated_tokens": estimate_tokens(serialized, kind="tool_schema"),
                "description_chars": len(description),
                "parameter_chars": parameter_chars,
                "description_preview": description[:120],
            }
        )
    return sorted(summaries, key=lambda item: item["estimated_tokens"], reverse=True)


def tool_schemas_component(
    tool_definitions: list[dict[str, Any]],
    *,
    name: str = "tool_schemas",
) -> PromptBudgetComponent:
    """Build the tool-schemas component from the provider tool definitions.

    Tool schemas ride along on *every* provider call (the model conditions on
    them), so they belong in the budget even though the assembler never sees
    them. They serialize as JSON and pack denser than prose, hence the
    ``tool_schema`` kind. ``message_count`` is the number of tools advertised.
    """
    if not tool_definitions:
        return PromptBudgetComponent(name=name, chars=0, estimated_tokens=0)
    serialized = json.dumps(tool_definitions, ensure_ascii=False)
    tool_summaries = _tool_schema_summaries(tool_definitions)
    return make_component(
        name,
        serialized,
        kind="tool_schema",
        message_count=len(tool_definitions),
        metadata={"tools": tool_summaries},
    )


@dataclass
class PromptBudgetProfile:
    """Component breakdown of one provider call's prompt.

    ``estimated_prompt_tokens`` is derived from the components. Provider usage and
    ``unattributed_tokens`` are filled in by ``reconcile_with_provider_usage``.
    """

    components: list[PromptBudgetComponent]
    provider_prompt_tokens: int | None = None
    provider_completion_tokens: int | None = None
    provider_total_tokens: int | None = None
    # provider_prompt_tokens - sum(component estimates): framing overhead +
    # estimation residual. None until reconciled.
    unattributed_tokens: int | None = None
    # message_id + text references for the largest prompt inputs.
    top_messages: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    estimated_prompt_tokens: int = field(init=False, default=0)

    def __post_init__(self) -> None:
        self.estimated_prompt_tokens = sum(c.estimated_tokens for c in self.components)
        if self.estimated_prompt_tokens:
            for c in self.components:
                c.percent_estimated = c.estimated_tokens / self.estimated_prompt_tokens

    def reconcile_with_provider_usage(
        self,
        *,
        prompt_tokens: int | None,
        completion_tokens: int | None = None,
        total_tokens: int | None = None,
    ) -> None:
        """Record real provider usage and compute the unattributed residual.

        Components keep their estimated token counts; ``percent`` is each
        component's share of the real ``prompt_tokens`` (the shares sum to less
        than 100%, with ``unattributed_tokens`` making up the rest).
        """
        self.provider_prompt_tokens = prompt_tokens
        self.provider_completion_tokens = completion_tokens
        self.provider_total_tokens = total_tokens
        if prompt_tokens:
            self.unattributed_tokens = prompt_tokens - self.estimated_prompt_tokens
            for c in self.components:
                c.percent = c.estimated_tokens / prompt_tokens

    def rollup(self) -> dict[str, dict[str, int]]:
        """Aggregate the flat components by dotted-path level (a derived tree view).

        Each leaf contributes to every prefix of its name, so e.g.
        ``rollup()["system"]`` is the sum of all ``system.*`` components and
        ``rollup()["system.skills"]`` the sum of ``system.skills.*``. Storage stays
        flat; the tree is computed on demand (no parent/child invariant to keep).
        """
        levels: dict[str, dict[str, int]] = {}
        for component in self.components:
            parts = component.name.split(".")
            for depth in range(1, len(parts) + 1):
                prefix = ".".join(parts[:depth])
                agg = levels.setdefault(prefix, {"estimated_tokens": 0, "chars": 0})
                agg["estimated_tokens"] += component.estimated_tokens
                agg["chars"] += component.chars
        return levels

    def as_trace_dict(self) -> dict[str, Any]:
        """Serialize the profile for the debug trace (JSON-friendly)."""
        return {
            "estimated_prompt_tokens": self.estimated_prompt_tokens,
            "provider_prompt_tokens": self.provider_prompt_tokens,
            "provider_completion_tokens": self.provider_completion_tokens,
            "provider_total_tokens": self.provider_total_tokens,
            "unattributed_tokens": self.unattributed_tokens,
            "components": [
                {
                    "name": c.name,
                    "chars": c.chars,
                    "estimated_tokens": c.estimated_tokens,
                    "message_count": c.message_count,
                    "percent_estimated": c.percent_estimated,
                    "percent": c.percent,
                    "metadata": c.metadata,
                }
                for c in self.components
            ],
            "rollup": self.rollup(),
            "top_messages": self.top_messages,
            "warnings": self.warnings,
        }


def _text_and_media(content: Any) -> tuple[str, int]:
    """Estimable text + count of non-text (media) blocks from message content.

    Content may be a plain string or a multimodal list of blocks.
    """
    if isinstance(content, str):
        return content, 0
    if isinstance(content, list):
        texts: list[str] = []
        media = 0
        for item in content:
            if isinstance(item, dict):
                if item.get("type") == "text" and isinstance(item.get("text"), str):
                    texts.append(item["text"])
                else:
                    media += 1
            elif isinstance(item, str):
                texts.append(item)
        return "\n".join(texts), media
    return ("" if content is None else str(content)), 0


def _history_component(message: dict[str, Any]) -> tuple[str, list[str], str]:
    """Classify one raw L1 history message into (component, text pieces, kind)."""
    role = message.get("role")
    text, _ = _text_and_media(message.get("content", ""))
    tool_calls = message.get("tool_calls") or []
    if role == "user":
        return "history.l1.user", [text], "text"
    if role == "assistant" and tool_calls:
        pieces = [json.dumps(tool_calls, ensure_ascii=False)]
        if text:
            pieces.append(text)
        return "history.l1.tool_calls", pieces, "json"
    if role == "assistant":
        return "history.l1.assistant", [text], "text"
    if role == "tool":
        return "history.l1.tool_results", [text], "text"
    return f"history.l1.{role}", [text], "text"


def _current_turn_component(message: dict[str, Any]) -> tuple[str, list[str], str]:
    """Classify one in-flight ReAct message into (component, text pieces, kind)."""
    role = message.get("role")
    text, _ = _text_and_media(message.get("content", ""))
    tool_calls = message.get("tool_calls") or []
    if role == "assistant" and tool_calls:
        pieces = [json.dumps(tool_calls, ensure_ascii=False)]
        if text:
            pieces.append(text)
        return "current.tool_calls", pieces, "json"
    if role == "assistant":
        return "current.assistant", [text], "text"
    if role == "tool":
        return "current.tool_results", [text], "text"
    if role == "user":
        return "current.user", [text], "text"
    return f"current.{role}", [text], "text"


def _add_grouped_message_components(
    components: list[PromptBudgetComponent],
    records: list[dict[str, Any]],
    messages: list[dict[str, Any]],
    classifier: Any,
) -> None:
    grouped: dict[str, list[str]] = defaultdict(list)
    counts: dict[str, int] = defaultdict(int)
    kinds: dict[str, str] = {}
    for message in messages:
        name, pieces, kind = classifier(message)
        grouped[name].extend(pieces)
        counts[name] += 1
        kinds[name] = kind
        text = "\n".join(pieces)
        if text:
            records.append(
                {
                    "component": name,
                    "message_id": message.get("message_id"),
                    "chars": len(text),
                    "text": text,
                    "preview": text[:80],
                }
            )
    for name, pieces in grouped.items():
        components.append(
            make_component(name, pieces, kind=kinds[name], message_count=counts[name])
        )


def profile_assembly(
    system_sections: list[tuple[str, str]],
    history: list[dict[str, Any]],
    runtime_context: str,
    user_content: Any,
    *,
    top_n: int = 5,
) -> PromptBudgetProfile:
    """Build a prompt budget profile from the assembler's known pieces.

    The assembler passes the structured pieces it built — the system prompt's
    already-split sections, the raw L1 history, and the current runtime context
    and user content — so attribution is exact (no reverse-engineering of the
    concatenated prompt). Tool schemas are added later at the provider-call site.
    """
    components: list[PromptBudgetComponent] = []
    records: list[tuple[str, str | None, str]] = []  # (component, message_id, text)

    # System prompt: one component per section the assembler built.
    for name, text in system_sections:
        components.append(make_component(name, text, message_count=1))
        records.append((name, None, text))

    # L1 history: classify each raw message by role.
    grouped: dict[str, list[str]] = defaultdict(list)
    counts: dict[str, int] = defaultdict(int)
    kinds: dict[str, str] = {}
    for message in history:
        name, pieces, kind = _history_component(message)
        grouped[name].extend(pieces)
        counts[name] += 1
        kinds[name] = kind
        records.append((name, message.get("message_id"), "\n".join(pieces)))
    for name, pieces in grouped.items():
        components.append(
            make_component(name, pieces, kind=kinds[name], message_count=counts[name])
        )

    # Current turn: runtime context + user content (+ media block count).
    components.append(
        make_component("current.runtime_context", runtime_context, message_count=1)
    )
    records.append(("current.runtime_context", None, runtime_context))
    user_text, media = _text_and_media(user_content)
    if user_text.strip():
        components.append(make_component("current.user", user_text, message_count=1))
        records.append(("current.user", None, user_text))
    if media:
        components.append(
            PromptBudgetComponent(
                name="current.media",
                chars=0,
                estimated_tokens=0,
                message_count=media,
                metadata={"note": "image tokens not char-estimable; in unattributed"},
            )
        )

    top = sorted(records, key=lambda r: len(r[2]), reverse=True)[:top_n]
    top_messages = [
        {
            "component": comp,
            "message_id": mid,
            "chars": len(text),
            "text": text,
            "preview": text[:80],
        }
        for comp, mid, text in top
        if text
    ]
    return PromptBudgetProfile(components=components, top_messages=top_messages)


def profile_provider_call(
    base: PromptBudgetProfile,
    tool_definitions: list[dict[str, Any]],
    *,
    extra_messages: list[dict[str, Any]] | None = None,
    top_n: int = 5,
) -> PromptBudgetProfile:
    """Extend an assembly profile with the tool schemas sent on the call.

    The assembler profiles the prompt it built (system + history + current); the
    provider call adds the tool schemas. Later ReAct iterations can also pass
    ``extra_messages`` for assistant tool-call messages and tool results appended
    during the current turn.

    This returns a fresh profile so the base (per-turn) profile stays a clean
    record of the assembled context. Reconcile the result with provider usage to
    surface ``unattributed_tokens``.
    """
    components = [replace(c) for c in base.components]
    top_messages = [dict(message) for message in base.top_messages]
    if extra_messages:
        _add_grouped_message_components(
            components, top_messages, extra_messages, _current_turn_component
        )
    components.append(tool_schemas_component(tool_definitions))
    top_messages = sorted(
        top_messages, key=lambda message: message.get("chars", 0), reverse=True
    )[:top_n]
    return PromptBudgetProfile(
        components=components,
        top_messages=top_messages,
    )
