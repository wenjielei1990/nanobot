"""Structured trace for a single chat-turn → L2 memory compression run."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any


@dataclass
class TurnCompressionTrace:
    """Full record of one L1→L2 compression batch.

    Stored under debug/memory_traces/turn_compression/<session_key>/ so that
    compression quality can be evaluated offline: the full prompt and raw LLM
    output are preserved alongside the produced items.
    """

    session_key: str
    # Unique ID for this compression run; used as the JSON filename.
    compression_id: str
    started_at: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )
    finished_at: str | None = None

    # Input -----------------------------------------------------------------

    # Tail of already-compressed turns supplied as overlap context to the LLM.
    # These are NOT re-compressed; they anchor continuity.
    prev_turns: list[dict[str, Any]] = field(default_factory=list)
    # The raw conversation turns being compressed in this batch.
    target_turns: list[dict[str, Any]] = field(default_factory=list)
    # Subsequent uncompressed turns fed as [F] correction context.
    lookahead_turns: list[dict[str, Any]] = field(default_factory=list)
    # Existing L2 memory items injected so the LLM avoids writing duplicates.
    l2_context: list[dict[str, Any]] = field(default_factory=list)
    # Exact messages array sent to the LLM ([system, user]).
    prompt_messages: list[dict[str, Any]] = field(default_factory=list)

    # Output ----------------------------------------------------------------

    # Raw text returned by the LLM before any parsing.
    raw_llm_output: str = ""
    # Memory items parsed from raw_llm_output and written to the store.
    produced_items: list[dict[str, Any]] = field(default_factory=list)
    # Candidate items parsed from raw_llm_output but dropped by write filters.
    filtered_items: list[dict[str, Any]] = field(default_factory=list)

    # Metadata --------------------------------------------------------------

    model: str = ""
    latency_ms: float = 0.0
    success: bool = False
    # Populated on LLM error or parse failure; None on success.
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
