"""Query-time preflight preparation for a single agent turn."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from time import perf_counter
from typing import TYPE_CHECKING, Any, Literal

from nanobot.agent.query_sketch import DefaultQuerySketcher
from nanobot.agent.reference_search import enrich_reference_search_plan_from_memory
from nanobot.agent.turn_projector import DeterministicTurnProjector
from nanobot.core.contracts import (
    ContextAssembler,
    MemoryBackend,
    MemoryItem,
    MemoryRetrievalPlan,
    MemoryRetrievalPlanner,
    QuerySketch,
    ReferenceSearcher,
    ReferenceSearchPlan,
    ReferenceSearchPlanner,
    ReferenceSnippet,
    UserContext,
)
from nanobot.core.prompt_budget import PromptBudgetProfile
from nanobot.core.runtime_messages import RuntimeMessage
from nanobot.core.runtime_request import RuntimeRequest
from nanobot.voice.utils import is_audio_path

if TYPE_CHECKING:
    from nanobot.core.trace_collector import TraceCollector
    from nanobot.knowledge.provider import KnowledgeContextProvider


class PreflightAbortError(Exception):
    """Raised when preflight detects a condition that makes the turn unrunnable.

    The message is user-facing and will be sent back to the client as-is.
    """


@dataclass
class PreflightTrace:
    """Debug/observability snapshot of a single preflight pipeline run."""

    stages: list[str] = field(default_factory=list)
    timings_ms: dict[str, float] = field(default_factory=dict)
    history_count: int = 0
    query_sketch: dict[str, Any] | None = None
    reasoning_hint: str | None = None
    view_hint: str | None = None
    memory_search_mode: str = "auto"
    memory_search_skipped_reason: str | None = None
    memory_retrieval_plan_mode: str | None = None
    memory_retrieval_plan_top_k: int | None = None
    memory_min_score: float = 0.0
    external_memory_count_before_filter: int = 0
    external_memory_filtered_count: int = 0
    external_memory_count: int = 0
    reference_search_level: str | None = None
    reference_search_knowledge_scope: str | None = None
    reference_search_source_types: list[str] = field(default_factory=list)
    reference_search_query_mode: str | None = None
    reference_plan_enriched: bool = False
    reference_snippet_count: int = 0
    runtime_message_count: int = 0


@dataclass
class QueryPreflightInput:
    """Immutable inputs for query-time context preparation."""

    request: RuntimeRequest
    memory_window: int


@dataclass
class QueryPreflightState:
    """Mutable state accumulated while preparing a turn."""

    history: list[dict[str, Any]] = field(default_factory=list)
    query_sketch: QuerySketch | None = None
    memory_retrieval_plan: MemoryRetrievalPlan | None = None
    external_memory: list[MemoryItem] = field(default_factory=list)
    reference_search_plan: ReferenceSearchPlan | None = None
    reference_snippets: list[ReferenceSnippet] = field(default_factory=list)
    knowledge_block: str = ""
    runtime_messages: list[RuntimeMessage] = field(default_factory=list)
    prompt_budget: PromptBudgetProfile | None = None
    trace: PreflightTrace = field(default_factory=PreflightTrace)
    transcribed_content: str | None = None
    memory_search_enabled: bool = True


@dataclass
class PreparedQueryTurn:
    """Ready-to-run query turn after preflight preparation."""

    session_key: str
    history: list[dict[str, Any]]
    query_sketch: QuerySketch | None
    memory_retrieval_plan: MemoryRetrievalPlan | None
    external_memory: list[MemoryItem]
    reference_search_plan: ReferenceSearchPlan | None
    reference_snippets: list[ReferenceSnippet]
    runtime_messages: list[RuntimeMessage]
    prompt_budget: PromptBudgetProfile | None = None
    transcription: str | None = None
    trace: PreflightTrace = field(default_factory=PreflightTrace)


class QueryPreflightPipeline:
    """Explicit query-time context preparation pipeline."""

    _AUTO_SKIP_EXTERNAL_CURRENT_FACT_KINDS = frozenset({"weather"})

    def __init__(
        self,
        *,
        memory_retrieval_planner: MemoryRetrievalPlanner,
        memory_backend: MemoryBackend,
        reference_search_planner: ReferenceSearchPlanner,
        reference_searcher: ReferenceSearcher,
        context_assembler: ContextAssembler,
        memory_window: int,
        memory_search: Literal["auto", "always", "never"] = "auto",
        memory_min_score: float = 0.05,
        query_sketcher: DefaultQuerySketcher | None = None,
        knowledge_provider: "KnowledgeContextProvider | None" = None,
    ) -> None:
        self.memory_retrieval_planner = memory_retrieval_planner
        self.memory_backend = memory_backend
        self.reference_search_planner = reference_search_planner
        self.reference_searcher = reference_searcher
        self.context_assembler = context_assembler
        self.memory_window = memory_window
        self.memory_search = memory_search
        self.memory_min_score = max(memory_min_score, 0.0)
        self.query_sketcher = query_sketcher or DefaultQuerySketcher()
        self.knowledge_provider = knowledge_provider
        self.turn_projector = DeterministicTurnProjector()

    def _run_voice_transcription_stage(
        self,
        preflight_input: QueryPreflightInput,
        state: QueryPreflightState,
    ) -> None:
        """Transcribe audio media into text before context assembly."""
        if preflight_input.request.client_input_mode != "voice":
            return
        audio_paths = [
            m for m in (preflight_input.request.media or []) if is_audio_path(m)
        ]
        if not audio_paths:
            return

        from nanobot.config.loader import load_config
        from nanobot.voice.stt import transcribe

        config = load_config()
        api_key: str = ""
        openai_cfg = getattr(config.providers, "openai", None)
        if openai_cfg:
            api_key = openai_cfg.api_key or ""
        if not api_key:
            import os

            api_key = os.environ.get("OPENAI_API_KEY", "")

        text = transcribe(Path(audio_paths[0]), provider="openai", api_key=api_key)
        state.transcribed_content = text.strip()

    def prepare(
        self,
        *,
        request: RuntimeRequest,
        trace_collector: "TraceCollector | None" = None,
    ) -> PreparedQueryTurn:
        """Prepare the full set of runtime inputs for a single query turn."""
        preflight_input = QueryPreflightInput(
            request=request,
            memory_window=self.memory_window,
        )
        state = QueryPreflightState()

        self._run_timed_stage(
            "voice_transcription",
            self._run_voice_transcription_stage,
            preflight_input,
            state,
        )
        effective_text = state.transcribed_content or preflight_input.request.content
        if not effective_text or not effective_text.strip():
            raise PreflightAbortError(
                "Nothing to process — the message is empty."
                if not preflight_input.request.media
                else "Nothing recognized — please try speaking again."
            )
        self._run_timed_stage(
            "session_snapshot", self._run_session_snapshot_stage, preflight_input, state
        )
        self._run_timed_stage(
            "query_sketch", self._run_query_sketch_stage, preflight_input, state
        )
        self._configure_memory_search(preflight_input, state)
        self._run_timed_stage(
            "memory_retrieval_planning",
            self._run_memory_retrieval_planning_stage,
            preflight_input,
            state,
        )
        self._run_timed_stage(
            "external_memory_fetch",
            self._run_external_memory_fetch_stage,
            preflight_input,
            state,
        )
        self._run_timed_stage(
            "reference_search_planning",
            self._run_reference_search_planning_stage,
            preflight_input,
            state,
        )
        self._run_timed_stage(
            "reference_plan_enrichment",
            self._run_reference_plan_enrichment_stage,
            preflight_input,
            state,
        )
        self._run_timed_stage(
            "reference_search",
            self._run_reference_search_stage,
            preflight_input,
            state,
        )
        self._run_timed_stage(
            "context_assembly", self._run_context_assembly_stage, preflight_input, state
        )

        prepared_turn = PreparedQueryTurn(
            session_key=preflight_input.request.session_key,
            history=list(state.history),
            query_sketch=state.query_sketch,
            memory_retrieval_plan=state.memory_retrieval_plan,
            external_memory=list(state.external_memory),
            reference_search_plan=state.reference_search_plan,
            reference_snippets=list(state.reference_snippets),
            runtime_messages=list(state.runtime_messages),
            prompt_budget=state.prompt_budget,
            transcription=state.transcribed_content,
            trace=state.trace,
        )
        if trace_collector is not None:
            trace_collector.record_preflight(prepared_turn)
        return prepared_turn

    @staticmethod
    def _run_timed_stage(
        stage_name: str,
        fn,
        preflight_input: QueryPreflightInput,
        state: QueryPreflightState,
    ) -> None:
        start = perf_counter()
        fn(preflight_input, state)
        state.trace.stages.append(stage_name)
        state.trace.timings_ms[stage_name] = round((perf_counter() - start) * 1000, 3)

    def _run_session_snapshot_stage(
        self,
        preflight_input: QueryPreflightInput,
        state: QueryPreflightState,
    ) -> None:
        turn_history = self.memory_backend.get_turn_history(
            session_key=preflight_input.request.session_key,
            max_messages=preflight_input.memory_window,
        )
        state.history = turn_history or []
        state.trace.history_count = len(state.history)

    def _run_query_sketch_stage(
        self,
        preflight_input: QueryPreflightInput,
        state: QueryPreflightState,
    ) -> None:
        state.query_sketch = self.query_sketcher.sketch(
            user_text=preflight_input.request.content,
            l1_history=state.history,
        )
        sketch = state.query_sketch
        state.trace.query_sketch = {
            "knowledge_scope": sketch.knowledge_scope,
            "evidence_mode": sketch.evidence_mode,
            "view_hint": sketch.view_hint,
            "reasoning_hint": sketch.reasoning_hint,
            "entity_kind": sketch.entity_kind,
            "selector_kind": sketch.selector_kind,
            "external_fact_kind": sketch.external_fact_kind,
            "temporal_scope": sketch.temporal_scope,
            "internal_resolution_required": sketch.internal_resolution_required,
            "parser_confidence": sketch.parser_confidence,
            "routing_confidence": sketch.routing_confidence,
            "metadata": dict(sketch.metadata),
        }
        state.trace.reasoning_hint = sketch.reasoning_hint
        state.trace.view_hint = sketch.view_hint

    def _configure_memory_search(
        self,
        preflight_input: QueryPreflightInput,
        state: QueryPreflightState,
    ) -> None:
        state.trace.memory_search_mode = self.memory_search
        if self.memory_search == "always":
            state.memory_search_enabled = True
            return
        if self.memory_search == "never":
            state.memory_search_enabled = False
            state.trace.memory_search_skipped_reason = "config_never"
            return
        if preflight_input.request.client_input_mode == "voice":
            state.memory_search_enabled = False
            state.trace.memory_search_skipped_reason = "voice_auto_skip"
            return
        if self._should_skip_memory_for_external_current_fact(state.query_sketch):
            state.memory_search_enabled = False
            state.trace.memory_search_skipped_reason = "external_current_fact"
            return
        state.memory_search_enabled = True

    @classmethod
    def _should_skip_memory_for_external_current_fact(
        cls, query_sketch: QuerySketch | None
    ) -> bool:
        """Return True when preflight memory is unlikely to help a fresh fact query."""
        if query_sketch is None:
            return False
        return (
            query_sketch.knowledge_scope == "external"
            and query_sketch.view_hint == "current"
            and not query_sketch.internal_resolution_required
            and query_sketch.external_fact_kind
            in cls._AUTO_SKIP_EXTERNAL_CURRENT_FACT_KINDS
        )

    def _run_memory_retrieval_planning_stage(
        self,
        preflight_input: QueryPreflightInput,
        state: QueryPreflightState,
    ) -> None:
        if not state.memory_search_enabled:
            state.memory_retrieval_plan = None
            return
        state.memory_retrieval_plan = self.memory_retrieval_planner.plan(
            session_key=preflight_input.request.session_key,
            user_text=preflight_input.request.content,
            l1_history=state.history,
            query_sketch=state.query_sketch,
        )
        if state.memory_retrieval_plan is not None:
            state.trace.memory_retrieval_plan_mode = state.memory_retrieval_plan.mode
            state.trace.memory_retrieval_plan_top_k = state.memory_retrieval_plan.top_k

    def _run_external_memory_fetch_stage(
        self,
        preflight_input: QueryPreflightInput,
        state: QueryPreflightState,
    ) -> None:
        if not state.memory_search_enabled:
            state.external_memory = []
            state.trace.memory_min_score = self.memory_min_score
            state.trace.external_memory_count_before_filter = 0
            state.trace.external_memory_filtered_count = 0
            state.trace.external_memory_count = 0
            return
        items = self.memory_backend.get_context_memory(
            session_key=preflight_input.request.session_key,
            user_text=preflight_input.request.content,
            l1_history=state.history,
            plan=state.memory_retrieval_plan,
        )
        state.trace.memory_min_score = self.memory_min_score
        state.trace.external_memory_count_before_filter = len(items)
        if self.memory_min_score > 0:
            state.external_memory = [
                item
                for item in items
                if item.score is None or item.score >= self.memory_min_score
            ]
        else:
            state.external_memory = list(items)
        state.trace.external_memory_filtered_count = (
            state.trace.external_memory_count_before_filter - len(state.external_memory)
        )
        state.trace.external_memory_count = len(state.external_memory)

    def _run_reference_search_planning_stage(
        self,
        preflight_input: QueryPreflightInput,
        state: QueryPreflightState,
    ) -> None:
        state.reference_search_plan = self.reference_search_planner.plan(
            session_key=preflight_input.request.session_key,
            user_text=preflight_input.request.content,
            l1_history=state.history,
            query_sketch=state.query_sketch,
        )
        if state.reference_search_plan is not None:
            state.trace.reference_search_level = state.reference_search_plan.level
            state.trace.reference_search_knowledge_scope = (
                state.reference_search_plan.knowledge_scope
            )
            state.trace.reference_search_source_types = list(
                state.reference_search_plan.source_types
            )
            state.trace.reference_search_query_mode = (
                state.reference_search_plan.query_mode
            )

    def _run_reference_plan_enrichment_stage(
        self,
        preflight_input: QueryPreflightInput,
        state: QueryPreflightState,
    ) -> None:
        del preflight_input
        if state.reference_search_plan is None:
            return
        state.reference_search_plan = enrich_reference_search_plan_from_memory(
            state.reference_search_plan,
            memory_retrieval_plan=state.memory_retrieval_plan,
            external_memory=state.external_memory,
        )
        state.trace.reference_plan_enriched = True

    def _run_reference_search_stage(
        self,
        preflight_input: QueryPreflightInput,
        state: QueryPreflightState,
    ) -> None:
        plan = state.reference_search_plan
        if plan is None or plan.level == "none":
            state.reference_snippets = []
            state.trace.reference_snippet_count = 0
            return
        state.reference_snippets = self.reference_searcher.search(
            session_key=preflight_input.request.session_key,
            user_text=preflight_input.request.content,
            l1_history=state.history,
            plan=plan,
        )
        state.trace.reference_snippet_count = len(state.reference_snippets)

    def _run_context_assembly_stage(
        self,
        preflight_input: QueryPreflightInput,
        state: QueryPreflightState,
    ) -> None:
        req = preflight_input.request
        user_ctx = UserContext(
            timestamp=req.timestamp,
            timezone=req.client_timezone,
            location=req.client_location,
            input_mode=req.client_input_mode,
            output_mode=req.client_output_mode,
        )
        current_message = state.transcribed_content or preflight_input.request.content
        # Strip audio files from media when transcription succeeded — the LLM only sees text.
        raw_media = preflight_input.request.media or []
        media_for_llm = (
            [m for m in raw_media if not is_audio_path(m)]
            if state.transcribed_content
            else raw_media
        ) or None
        if self.knowledge_provider is not None:
            knowledge = self.knowledge_provider.get_context(
                user_text=current_message, request_user_id=req.request_user_id
            )
            state.knowledge_block = knowledge.render()
        prompt_history = self.turn_projector.project(state.history).prompt_messages
        runtime_messages, prompt_budget = (
            self.context_assembler.build_runtime_messages_profiled(
                history=prompt_history,
                current_message=current_message,
                current_message_id=preflight_input.request.message_id,
                media=media_for_llm,
                channel=preflight_input.request.channel,
                chat_id=preflight_input.request.chat_id,
                external_memory=state.external_memory,
                reference_search_plan=state.reference_search_plan,
                reference_snippets=state.reference_snippets,
                knowledge_block=state.knowledge_block,
                user_context=user_ctx,
            )
        )
        state.runtime_messages = runtime_messages
        state.prompt_budget = prompt_budget
        state.trace.runtime_message_count = len(state.runtime_messages)
