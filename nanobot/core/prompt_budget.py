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
from dataclasses import dataclass, field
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
    # message_id + short preview references; never full message content.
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
        {"component": comp, "message_id": mid, "chars": len(text), "preview": text[:80]}
        for comp, mid, text in top
        if text
    ]
    return PromptBudgetProfile(components=components, top_messages=top_messages)
