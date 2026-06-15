"""Minimal modular core contracts for agent loop dependency inversion."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol

from nanobot.core.runtime_messages import RuntimeMessage
from nanobot.providers.base import LLMProvider


@dataclass
class LLMOptions:
    """Core LLM inference and reasoning settings."""

    model: str | None = None
    temperature: float = 0.1
    max_tokens: int = 4096
    reasoning_effort: str | None = None


@dataclass
class MemoryItem:
    """External memory item returned by a memory backend."""

    text: str
    tier: str = "l2"
    id: str | None = None
    score: float | None = None
    source: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class ReferenceSnippet:
    """Exact reference snippet selected for query-time grounding."""

    text: str
    source_type: str
    source_ref: str
    title: str | None = None
    timestamp: str | None = None
    exact: bool = True
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class MemoryCapabilities:
    """Backend capability flags with minimal backend-specific assumptions."""

    features: set[str] = field(default_factory=set)
    async_ingest: bool = False
    eventual_consistency: bool = False


@dataclass
class MemoryRetrievalPlan:
    """Read-policy envelope for external memory fetches."""

    mode: str = "l2_only"
    top_k: int = 8
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class QuerySketch:
    """Lightweight preflight semantic sketch for query-time routing.

    This is intentionally not a full semantic parse. It is only a cheap
    control-plane summary that helps preflight, retrieval planning, tracing,
    and later loop-side escalation make consistent decisions.
    """

    # Which broad knowledge boundary the query appears to target:
    # internal, external, or mixed.
    knowledge_scope: str = "external"

    # Whether the query mainly needs abstract/background help or exact evidence.
    evidence_mode: str = "abstract"

    # Which retrieval view should be preferred first:
    # current, recent_episodic, or historical.
    view_hint: str = "current"

    # Initial fast/slow routing hint for the runtime:
    # FAST_OK, FAST_THEN_ESCALATE, or SLOW_REQUIRED.
    reasoning_hint: str = "FAST_OK"

    # Optional coarse entity label extracted from the query, such as
    # restaurant, framework, file, or api.
    entity_kind: str | None = None

    # Optional selector describing how the entity should be resolved, such as
    # last_mentioned, previous_discussed, or explicit_name.
    selector_kind: str | None = None

    # Optional label for the kind of external fact being requested, such as
    # closing_time, latest_version, price, source, or link.
    external_fact_kind: str | None = None

    # Cheap temporal intent hint. In the current V1 it is still shallow and is
    # mainly used as an upstream signal rather than a full normalized window.
    temporal_scope: str | None = None

    # Whether an internal referent should be resolved before later retrieval
    # can safely continue, especially for mixed queries.
    internal_resolution_required: bool = False

    # Confidence that the shallow parser itself produced a stable sketch.
    parser_confidence: float = 0.0

    # Confidence that the routing decision is good enough to guide the next
    # stage, even if the sketch is still incomplete.
    routing_confidence: float = 0.0

    # Extra debug-facing metadata such as matched cues. This is intentionally
    # non-contractual and can evolve without changing core fields.
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class ReferenceSearchPlan:
    """Read-policy envelope for query-time reference search."""

    level: str = "none"
    knowledge_scope: str = "internal"
    source_types: list[str] = field(default_factory=list)
    query_text: str | None = None
    query_mode: str = "fact"
    reason: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class ConsolidationState:
    """Minimal conversation state required for memory consolidation."""

    key: str
    messages: list[dict[str, Any]]
    last_consolidated: int = 0


class SessionStore(Protocol):
    """Session lifecycle and history access contract."""

    def get_or_create(self, key: str) -> Any: ...

    def get_key(self, session: Any) -> str: ...

    def get_history(
        self, session: Any, *, max_messages: int
    ) -> list[dict[str, Any]]: ...

    def get_unconsolidated_count(self, session: Any) -> int: ...

    def snapshot_unconsolidated(self, session: Any) -> Any: ...

    def build_consolidation_state(
        self,
        session: Any,
        *,
        archive_all: bool = False,
    ) -> ConsolidationState: ...

    def apply_consolidation_result(
        self,
        session: Any,
        consolidation_state: ConsolidationState,
        *,
        archive_all: bool = False,
    ) -> None: ...

    def append_entries(self, session: Any, entries: list[dict[str, Any]]) -> None: ...

    def persist_turn_messages(
        self,
        session: Any,
        messages: list[dict[str, Any]],
        *,
        skip: int,
        runtime_context_tag: str,
        tool_result_max_chars: int,
    ) -> None: ...

    def clear(self, session: Any) -> None: ...

    def save(self, session: Any) -> None: ...

    def invalidate(self, key: str) -> None: ...

    def reset(self, session: Any) -> None: ...


class TranscriptStore(Protocol):
    """Exact-history transcript persistence contract."""

    def append_user_message(
        self,
        key: str,
        *,
        message_id: str,
        content: str,
        media: list[str],
        timestamp: Any,
    ) -> None: ...

    def append_runtime_messages(
        self,
        key: str,
        messages: list[RuntimeMessage],
        *,
        skip: int,
    ) -> None: ...

    def append_entries(self, key: str, entries: list[dict[str, Any]]) -> None: ...

    def read_entries(self, key: str) -> list[dict[str, Any]]: ...

    def read_recent_entries(
        self, key: str, *, target_count: int
    ) -> list[dict[str, Any]]: ...


class MemoryBackend(Protocol):
    """Out-of-session memory contract."""

    def capabilities(self) -> MemoryCapabilities: ...

    def get_context_memory(
        self,
        *,
        session_key: str,
        user_text: str,
        l1_history: list[dict[str, Any]],
        plan: MemoryRetrievalPlan | None = None,
    ) -> list[MemoryItem]: ...

    def get_turn_history(
        self,
        *,
        session_key: str,
        max_messages: int,
    ) -> list[dict[str, Any]] | None:
        """Return recent turn history from the backend's own store.

        Returns None to signal that the caller should fall back to the
        session store. FileMemoryBackend relies on this default.
        """
        return None

    async def ingest_turn(
        self,
        *,
        session_key: str,
        messages: list[dict[str, Any]],
    ) -> None: ...

    async def consolidate(
        self,
        consolidation_state: ConsolidationState,
        provider: LLMProvider,
        model: str,
        *,
        archive_all: bool = False,
        memory_window: int = 50,
    ) -> bool: ...


class MemoryRetrievalPlanner(Protocol):
    """Per-turn retrieval decision contract for external memory reads."""

    def plan(
        self,
        *,
        session_key: str,
        user_text: str,
        l1_history: list[dict[str, Any]],
        query_sketch: QuerySketch | None = None,
    ) -> MemoryRetrievalPlan: ...


class ReferenceSearchPlanner(Protocol):
    """Per-turn planning contract for exact-reference search."""

    def plan(
        self,
        *,
        session_key: str,
        user_text: str,
        l1_history: list[dict[str, Any]],
        query_sketch: QuerySketch | None = None,
    ) -> ReferenceSearchPlan: ...


class ReferenceSearcher(Protocol):
    """Per-turn execution contract for exact-reference search."""

    def search(
        self,
        *,
        session_key: str,
        user_text: str,
        l1_history: list[dict[str, Any]],
        plan: ReferenceSearchPlan,
    ) -> list[ReferenceSnippet]: ...


class ContextAssembler(Protocol):
    """Prompt/context assembly contract."""

    def build_runtime_messages(
        self,
        history: list[dict[str, Any]],
        current_message: str,
        current_message_id: str | None = None,
        skill_names: list[str] | None = None,
        media: list[str] | None = None,
        channel: str | None = None,
        chat_id: str | None = None,
        external_memory: list[MemoryItem] | None = None,
        reference_search_plan: ReferenceSearchPlan | None = None,
        reference_snippets: list[ReferenceSnippet] | None = None,
    ) -> list[RuntimeMessage]: ...

    def add_runtime_tool_result(
        self,
        messages: list[RuntimeMessage],
        tool_call_id: str,
        tool_name: str,
        result: str,
    ) -> list[RuntimeMessage]: ...

    def add_runtime_assistant_message(
        self,
        messages: list[RuntimeMessage],
        content: str | None,
        tool_calls: list[dict[str, Any]] | None = None,
        reasoning_content: str | None = None,
        thinking_blocks: list[dict] | None = None,
    ) -> list[RuntimeMessage]: ...
