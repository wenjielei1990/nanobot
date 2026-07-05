"""Minimal modular core contracts for agent loop dependency inversion."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, Any, Protocol

from nanobot.core.runtime_messages import RuntimeMessage

if TYPE_CHECKING:
    from nanobot.core.prompt_budget import PromptBudgetProfile


class InputMode:
    VOICE = "voice"


class OutputMode:
    AUDIO = "audio"
    TEXT = "text"


@dataclass
class UserContext:
    """Client-reported ambient context for a single turn.

    All fields are optional — missing means the client did not provide the value
    and the backend should fall back to a sensible default.
    """

    # ISO 8601 timestamp from the client clock at the moment the message was sent
    timestamp: datetime | None = None
    # IANA timezone string, e.g. "America/Los_Angeles"
    timezone: str | None = None
    # City-level location, e.g. "Santa Clara, CA"
    location: str | None = None
    # How the message text was produced; None means plain keyboard input
    input_mode: str | None = None
    # How the assistant response will be delivered; None means ordinary text UI
    output_mode: str | None = None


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
    created_at: str | None = None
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
class TurnIngestStats:
    """Synchronous queue stats returned immediately after ingest_turn() completes.

    Compression results are NOT included here — compression runs as a background
    task and delivers results asynchronously via ObserverBus memory.compress_done.
    """

    queue_total: int
    compressed_turns: int
    uncompressed_turns: int
    compression_triggered: bool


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
        session store.
        """
        return None

    def ingest_turn(
        self,
        *,
        session_key: str,
        messages: list[dict[str, Any]],
        source_item_metadata: dict[str, Any] | None = None,
    ) -> TurnIngestStats: ...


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
        knowledge_block: str = "",
        user_context: UserContext | None = None,
    ) -> list[RuntimeMessage]: ...

    def build_runtime_messages_profiled(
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
        knowledge_block: str = "",
        user_context: UserContext | None = None,
    ) -> tuple[list[RuntimeMessage], "PromptBudgetProfile"]: ...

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
