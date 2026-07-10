"""MemstoreCompressor: LLM-based turn compression into L2 MemoryItems."""

from __future__ import annotations

import re
import time
import unicodedata
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import json_repair
from loguru import logger
from memstore.types import LineageRef, MemoryLevel, NodeType
from memstore.types import MemoryItem as StoreMemoryItem

from nanobot.providers.base import LLMProvider

if TYPE_CHECKING:
    from memstore.protocol import MemStoreProtocol

    from nanobot.agent.memstore_memory_backend import ChatTurnEntry

_COMPRESS_SYSTEM_PROMPT = """\
You are a memory extraction agent. Extract concise diary-style memories worth \
remembering long-term from the [Target conversation] section below.

Rules:
- Only extract from [Target conversation]; all other sections are context only.
- Labelled items appear in the prompt below — only cite labels you actually see.
- Temporal order: context sections occurred before [Target conversation]; \
[Previous turns] strictly precede it with no overlap. \
Within each section, items are in chronological order (earliest first).
- Each memory must be a standalone sentence or two — no pronouns without referents.
- Treat memory as a diary/work log: focus on what happened, what was decided, \
why it happened, open threads, and soft context that helps future continuity.
- Structured personal/household facts belong in Knowledge Store, not memory. \
If a tool summary says `remember_graph` wrote those facts, do not repeat the \
specific fact values as memory; Knowledge Store is the source of truth. A small \
high-level diary note is fine only when it adds context beyond the stored facts.
- Skip small talk and transient details.
- Do not extract current-state facts that quickly become stale, such as:
  current weather, current temperature, current traffic, current time/date, or
  "the user asked about the weather/time".
- Do not extract tool/process notes such as "the assistant can use the weather
  skill" or "the assistant called a tool".
- Good examples to keep: decisions and rationale, active project plans, recurring
  routines that are not cleanly structured facts, unresolved follow-up threads,
  and soft interaction context.
- Bad examples to skip: "Example City is currently sunny and 66°F", "It is now
  2:50 PM", "The user requested the weather for Example City", "The assistant
  can use the weather skill", "The user's child was born on 2026-09-18" when a
  `remember_graph` summary shows that birth date was written to Knowledge Store.
- USER (voice/STT) means the user's message was transcribed from speech and \
may contain recognition errors; infer intent from context when extracting facts.
- If [Subsequent turns] are present, check them before finalising each fact: \
if a subsequent turn negates or revises a fact from [Target conversation], \
discard the wrong version and extract only the corrected fact (or nothing if \
the whole point was retracted).
- For each memory, list which labelled items directly informed it. \
Omit citations if none apply.
- Return a JSON array of objects, e.g.:
  [{"text": "fact 1", "citations": ["C1", "T2"]}, {"text": "fact 2", "citations": ["C1", "T1", "T2", "M1"]}]
- Return [] if nothing is worth remembering.\
"""


def _extract_text(content: Any, max_chars: int = 500) -> str:
    """Flatten message content to a plain string for LLM prompt building."""
    if isinstance(content, str):
        return content[:max_chars]
    if isinstance(content, list):
        return " ".join(b.get("text", "") for b in content if isinstance(b, dict))[
            :max_chars
        ]
    return ""


def _role_label(msg: dict[str, Any]) -> str:
    """Return the role label for a message, annotating voice/STT turns."""
    role = msg.get("role", "?").upper()
    if role == "USER" and msg.get("input_mode") == "voice":
        return "USER (voice/STT)"
    return role


def _parse_memory_items(content: str) -> list[tuple[str, list[str]]]:
    """Parse LLM response into a list of (text, citations) tuples.

    Accepts the JSON format:
      [{"text": "...", "citations": ["T1", "M2"]}, ...]
    Also tolerates a plain list of strings (no citations).
    """
    content = content.strip()
    start, end = content.find("["), content.rfind("]")
    if start == -1 or end == -1:
        return []
    try:
        raw = json_repair.loads(content[start : end + 1])
        if not isinstance(raw, list):
            return []
        result = []
        for item in raw:
            if isinstance(item, str) and item.strip():
                result.append((item.strip(), []))
            elif isinstance(item, dict):
                text = item.get("text", "")
                if not isinstance(text, str) or not text.strip():
                    continue
                citations = item.get("citations", [])
                if not isinstance(citations, list):
                    citations = []
                result.append(
                    (
                        text.strip(),
                        [c for c in citations if isinstance(c, str)],
                    )
                )
        return result
    except Exception:
        return []


def _normalize_memory_text(text: str) -> str:
    """Normalize candidate text for conservative rule-based filtering."""
    normalized = unicodedata.normalize("NFKC", text).strip().lower()
    return re.sub(r"\s+", " ", normalized)


def _classify_memory_candidate(text: str) -> str | None:
    """Return a drop reason if a candidate is not worth long-term memory.

    This guardrail intentionally catches only high-confidence low-value memories.
    False negatives are acceptable because retrieval filters can still down-rank
    weak items; false positives are riskier because they prevent durable memory
    from being written at all.
    """
    t = _normalize_memory_text(text)
    if not t:
        return "empty"

    # Durability override: standing preferences / routines are durable even when
    # they mention weather/time/etc. Keep them regardless of the drop rules below
    # (biases toward keeping, per this function's contract).
    if re.search(
        r"\b(always|never|every|each|daily|usually|prefers?|default)\b"
        r"|每天|每次|总是|从不|默认|偏好|习惯",
        t,
    ):
        return None

    if re.search(r"\bassistant\b.*\b(can|could|will|should|called|used)\b.*\b(skill|tool)\b", t):
        return "assistant_tool_process"
    if re.search(r"(助手|agent).*(可以|能够|会|需要|调用|使用).*(skill|工具|天气技能)", t):
        return "assistant_tool_process"

    if re.search(
        r"\buser\b.*\b(asked|requested|queried)\b.*"
        r"\b(weather|forecast|temperature|current time|time|date)\b",
        t,
    ):
        return "low_value_request_meta"
    if re.search(r"(用户|user).*(问|询问|请求|查询).*(天气|气温|温度|几点|当前时间|现在时间|日期|星期)", t):
        return "low_value_request_meta"

    current_cue = re.search(r"(现在|当前|目前|今天|此刻|\bcurrent\b|\bcurrently\b|\bnow\b|\btoday\b)", t)

    time_fact = re.search(
        r"(几点|时间|日期|星期|上午|下午|晚上|凌晨|\bpdt\b|\butc\b"
        r"|\b\d{1,2}(?::\d{2})?\s*[ap]m\b)",  # am/pm only as a clock marker (digit-adjacent)
        t,
    )
    if current_cue and time_fact:
        return "current_time_or_date"

    weather_fact = re.search(
        r"(天气|气温|温度|晴|多云|阴天|下雨|降雨|降水|华氏|摄氏|"
        r"°f|°c|weather|forecast|temperature|rain|sunny|cloudy)",
        t,
    )
    temperature_value = re.search(
        r"\b\d+(?:\.\d+)?\s*(?:°f|°c|f\b|c\b|华氏|摄氏)", t
    )
    if weather_fact and (current_cue or temperature_value):
        return "current_weather"

    if current_cue and re.search(r"(交通|堵车|路况|通勤|traffic|commute)", t):
        return "current_traffic"

    return None


def _filter_memory_candidates(
    memory_items: list[tuple[str, list[str]]],
) -> tuple[list[tuple[str, list[str]]], list[dict[str, Any]]]:
    """Split parsed memory candidates into kept and filtered items."""
    kept: list[tuple[str, list[str]]] = []
    filtered: list[dict[str, Any]] = []
    for text, citations in memory_items:
        drop_reason = _classify_memory_candidate(text)
        if drop_reason:
            filtered.append(
                {
                    "text": text,
                    "citations": citations,
                    "drop_reason": drop_reason,
                }
            )
            continue
        kept.append((text, citations))
    return kept, filtered


def _dedup_refs(refs: list[LineageRef]) -> list[LineageRef]:
    """Deduplicate LineageRefs by (node_type, id), preserving order."""
    seen: set[tuple[str, str]] = set()
    result: list[LineageRef] = []
    for ref in refs:
        key = (ref.node_type, ref.id)
        if key not in seen:
            seen.add(key)
            result.append(ref)
    return result


def _build_compress_prompt(
    prev_entries: list[ChatTurnEntry],
    target_entries: list[ChatTurnEntry],
    recent_l2: list[StoreMemoryItem],
    lookahead_entries: list[ChatTurnEntry] | None = None,
) -> tuple[str, dict[str, LineageRef]]:
    """Build the compression prompt and a citation label → LineageRef map.

    Labels:
      [T1]..[Tn] — prev_entries (SOURCE_ITEM), oldest first
      [M1]..[Mn] — recent L2 memory items (MEMORY_ITEM)
      [C1]..[Cn] — current target turns (SOURCE_ITEM, extractable)
      [F1]..[Fn] — lookahead_entries (correction context only, do not extract)
    """
    lookahead_entries = lookahead_entries or []
    parts: list[str] = []
    citation_map: dict[str, LineageRef] = {}

    # Dynamic label legend — only list label types that actually appear.
    legend: list[str] = ["[C1]..[Cn] = current target turns (extract from these)"]
    if prev_entries:
        legend.append("[T1]..[Tn] = previous turns (context only, do not extract)")
    if recent_l2:
        legend.append("[M1]..[Mn] = recent memories (context only, do not extract)")
    if lookahead_entries:
        legend.append(
            "[F1]..[Fn] = subsequent turns (correction context only, do not extract)"
        )
    parts.append("## Labels")
    parts.extend(legend)
    parts.append("")

    if recent_l2:
        parts.append("## Recent memories (context only)")
        for i, item in enumerate(recent_l2, start=1):
            label = f"M{i}"
            citation_map[label] = LineageRef(
                node_type=NodeType.MEMORY_ITEM, id=item.id or ""
            )
            parts.append(f"[{label}] {item.text}")
        parts.append("")

    if prev_entries:
        parts.append("## Previous turns (context only, do not extract)")
        for i, entry in enumerate(prev_entries, start=1):
            label = f"T{i}"
            citation_map[label] = LineageRef(
                node_type=NodeType.SOURCE_ITEM, id=entry.source_item_id
            )
            turn_lines = []
            for msg in entry.messages:
                turn_lines.append(f"  {_role_label(msg)}: {_extract_text(msg.get('content'), 300)}")
            parts.append(f"[{label}]")
            parts.extend(turn_lines)
        parts.append("")

    parts.append("## Target conversation")
    for i, entry in enumerate(target_entries, start=1):
        label = f"C{i}"
        citation_map[label] = LineageRef(
            node_type=NodeType.SOURCE_ITEM, id=entry.source_item_id
        )
        turn_lines = []
        for msg in entry.messages:
            turn_lines.append(f"  {_role_label(msg)}: {_extract_text(msg.get('content'), 500)}")
        parts.append(f"[{label}]")
        parts.extend(turn_lines)

    if lookahead_entries:
        parts.append("")
        parts.append("## Subsequent turns (correction context only, do not extract)")
        for i, entry in enumerate(lookahead_entries, start=1):
            label = f"F{i}"
            turn_lines = []
            for msg in entry.messages:
                turn_lines.append(f"  {_role_label(msg)}: {_extract_text(msg.get('content'), 300)}")
            parts.append(f"[{label}]")
            parts.extend(turn_lines)

    return "\n".join(parts), citation_map


@dataclass
class CompressResult:
    """Structured return value from MemstoreCompressor.compress()."""

    success: bool
    prompt_messages: list[dict[str, Any]]
    raw_llm_output: str
    produced_items: list[dict[str, Any]]  # [{"text": ..., "citations": [...]}]
    latency_ms: float
    filtered_items: list[dict[str, Any]] = field(default_factory=list)
    error: str | None = None


class MemstoreCompressor:
    """Compresses a batch of ChatTurnEntries into L2 MemoryItems via LLM."""

    def __init__(
        self,
        store: MemStoreProtocol,
        provider: LLMProvider,
        model: str,
        user_id: str,
        require_current_citation: bool = False,
        require_any_citation: bool = False,
    ) -> None:
        self._store = store
        self._provider = provider
        self._model = model
        self._user_id = user_id
        self._require_current_citation = require_current_citation
        self._require_any_citation = require_any_citation

    async def compress(
        self,
        session_key: str,
        prev_entries: list[ChatTurnEntry],
        target_entries: list[ChatTurnEntry],
        recent_l2: list[StoreMemoryItem],
        lookahead_entries: list[ChatTurnEntry] | None = None,
        *,
        session_id: str | None = None,
    ) -> CompressResult:
        """Compress target_entries into L2 MemoryItems and write them to the store.

        Returns a CompressResult with success=True even if the LLM extracted no
        memories. success=False means the caller should not mark entries as compressed.
        lookahead_entries are subsequent uncompressed turns fed as [F] correction
        context — the LLM uses them to filter out facts that were immediately revised.
        """
        prompt, citation_map = _build_compress_prompt(
            prev_entries, target_entries, recent_l2, lookahead_entries
        )
        prompt_messages: list[dict[str, Any]] = [
            {"role": "system", "content": _COMPRESS_SYSTEM_PROMPT},
            {"role": "user", "content": prompt},
        ]

        t0 = time.monotonic()
        try:
            response = await self._provider.chat_with_retry(
                messages=prompt_messages,
                model=self._model,
                temperature=0.1,
                max_tokens=1024,
            )
            latency_ms = (time.monotonic() - t0) * 1000
            raw_output = response.content or ""
            memory_items = _parse_memory_items(raw_output)
        except Exception as exc:
            latency_ms = (time.monotonic() - t0) * 1000
            logger.exception("Compression LLM call failed for {}", session_key)
            return CompressResult(
                success=False,
                prompt_messages=prompt_messages,
                raw_llm_output="",
                produced_items=[],
                filtered_items=[],
                latency_ms=latency_ms,
                error=str(exc),
            )

        if self._require_current_citation:
            memory_items = [
                (text, citations)
                for text, citations in memory_items
                if any(c.startswith("C") for c in citations)
            ]

        if self._require_any_citation:
            memory_items = [
                (text, citations) for text, citations in memory_items if citations
            ]

        memory_items, filtered_items = _filter_memory_candidates(memory_items)

        produced = [
            {"text": text, "citations": citations} for text, citations in memory_items
        ]

        if memory_items:
            store_items = [
                StoreMemoryItem(
                    user_id=self._user_id,
                    source_item_id=target_entries[-1].source_item_id,
                    memory_kind="conversation",
                    text=text,
                    session_id=session_id or session_key,
                    memory_level=MemoryLevel.L1,
                    contributing_items=_dedup_refs(
                        [
                            citation_map[c]
                            for c in citations
                            if c in citation_map and citation_map[c].id
                        ]
                    ),
                )
                for text, citations in memory_items
            ]
            try:
                self._store.add_memory_items(items=store_items)
            except Exception as exc:
                logger.exception("Failed to write L2 items for {}", session_key)
                return CompressResult(
                    success=False,
                    prompt_messages=prompt_messages,
                    raw_llm_output=raw_output,
                    produced_items=produced,
                    filtered_items=filtered_items,
                    latency_ms=latency_ms,
                    error=str(exc),
                )

        logger.debug(
            "Compressed {} turns → {} L2 items for {}",
            len(target_entries),
            len(memory_items),
            session_key,
        )
        return CompressResult(
            success=True,
            prompt_messages=prompt_messages,
            raw_llm_output=raw_output,
            produced_items=produced,
            filtered_items=filtered_items,
            latency_ms=latency_ms,
        )
