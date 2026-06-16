"""Query-time preflight preparation for a single agent turn."""

from __future__ import annotations

from dataclasses import dataclass, field
from time import perf_counter
from typing import TYPE_CHECKING, Any

from nanobot.agent.query_sketch import DefaultQuerySketcher
from nanobot.agent.reference_search import enrich_reference_search_plan_from_memory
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
    SessionStore,
)
from nanobot.core.runtime_messages import RuntimeMessage
from nanobot.core.runtime_request import RuntimeRequest

if TYPE_CHECKING:
    from nanobot.core.trace_collector import TraceCollector


@dataclass
class QueryPreflightInput:
    """Immutable inputs for query-time context preparation."""

    session: Any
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
    runtime_messages: list[RuntimeMessage] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=lambda: {"stages": []})


@dataclass
class PreparedQueryTurn:
    """Ready-to-run query turn after preflight preparation."""

    session: Any
    session_key: str
    history: list[dict[str, Any]]
    query_sketch: QuerySketch | None
    memory_retrieval_plan: MemoryRetrievalPlan | None
    external_memory: list[MemoryItem]
    reference_search_plan: ReferenceSearchPlan | None
    reference_snippets: list[ReferenceSnippet]
    runtime_messages: list[RuntimeMessage]
    metadata: dict[str, Any] = field(default_factory=dict)


class QueryPreflightPipeline:
    """Explicit query-time context preparation pipeline."""

    def __init__(
        self,
        *,
        session_store: SessionStore | None,
        memory_retrieval_planner: MemoryRetrievalPlanner,
        memory_backend: MemoryBackend,
        reference_search_planner: ReferenceSearchPlanner,
        reference_searcher: ReferenceSearcher,
        context_assembler: ContextAssembler,
        memory_window: int,
        query_sketcher: DefaultQuerySketcher | None = None,
    ) -> None:
        self.session_store = session_store
        self.memory_retrieval_planner = memory_retrieval_planner
        self.memory_backend = memory_backend
        self.reference_search_planner = reference_search_planner
        self.reference_searcher = reference_searcher
        self.context_assembler = context_assembler
        self.memory_window = memory_window
        self.query_sketcher = query_sketcher or DefaultQuerySketcher()

    def prepare(
        self,
        *,
        session: Any,
        request: RuntimeRequest,
        trace_collector: "TraceCollector | None" = None,
    ) -> PreparedQueryTurn:
        """Prepare the full set of runtime inputs for a single query turn."""
        preflight_input = QueryPreflightInput(
            session=session,
            request=request,
            memory_window=self.memory_window,
        )
        state = QueryPreflightState()

        self._run_timed_stage(
            "session_snapshot", self._run_session_snapshot_stage, preflight_input, state
        )
        self._run_timed_stage(
            "query_sketch", self._run_query_sketch_stage, preflight_input, state
        )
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
            session=preflight_input.session,
            session_key=preflight_input.request.session_key,
            history=list(state.history),
            query_sketch=state.query_sketch,
            memory_retrieval_plan=state.memory_retrieval_plan,
            external_memory=list(state.external_memory),
            reference_search_plan=state.reference_search_plan,
            reference_snippets=list(state.reference_snippets),
            runtime_messages=list(state.runtime_messages),
            metadata=dict(state.metadata),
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
        stages = state.metadata.setdefault("stages", [])
        if isinstance(stages, list):
            stages.append(stage_name)
        timings = state.metadata.setdefault("timings_ms", {})
        if isinstance(timings, dict):
            timings[stage_name] = round((perf_counter() - start) * 1000, 3)

    def _run_session_snapshot_stage(
        self,
        preflight_input: QueryPreflightInput,
        state: QueryPreflightState,
    ) -> None:
        turn_history = self.memory_backend.get_turn_history(
            session_key=preflight_input.request.session_key,
            max_messages=preflight_input.memory_window,
        )
        if turn_history is not None:
            # Backend owns its own history (e.g. MemstoreMemoryBackend ChatTurnQueue).
            state.history = turn_history
        elif self.session_store is not None:
            # Fallback: FileMemoryBackend returns None, delegate to session store.
            state.history = self.session_store.get_history(
                preflight_input.session,
                max_messages=preflight_input.memory_window,
            )
        state.metadata["history_count"] = len(state.history)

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
        state.metadata["query_sketch"] = {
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
        state.metadata["reasoning_hint"] = sketch.reasoning_hint
        state.metadata["view_hint"] = sketch.view_hint

    def _run_memory_retrieval_planning_stage(
        self,
        preflight_input: QueryPreflightInput,
        state: QueryPreflightState,
    ) -> None:
        state.memory_retrieval_plan = self.memory_retrieval_planner.plan(
            session_key=preflight_input.request.session_key,
            user_text=preflight_input.request.content,
            l1_history=state.history,
            query_sketch=state.query_sketch,
        )
        if state.memory_retrieval_plan is not None:
            state.metadata["memory_retrieval_plan_mode"] = (
                state.memory_retrieval_plan.mode
            )
            state.metadata["memory_retrieval_plan_top_k"] = (
                state.memory_retrieval_plan.top_k
            )

    def _run_external_memory_fetch_stage(
        self,
        preflight_input: QueryPreflightInput,
        state: QueryPreflightState,
    ) -> None:
        state.external_memory = self.memory_backend.get_context_memory(
            session_key=preflight_input.request.session_key,
            user_text=preflight_input.request.content,
            l1_history=state.history,
            plan=state.memory_retrieval_plan,
        )
        state.metadata["external_memory_count"] = len(state.external_memory)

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
            state.metadata["reference_search_level"] = state.reference_search_plan.level
            state.metadata["reference_search_knowledge_scope"] = (
                state.reference_search_plan.knowledge_scope
            )
            state.metadata["reference_search_source_types"] = list(
                state.reference_search_plan.source_types
            )
            state.metadata["reference_search_query_mode"] = (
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
        state.metadata["reference_plan_enriched"] = True

    def _run_reference_search_stage(
        self,
        preflight_input: QueryPreflightInput,
        state: QueryPreflightState,
    ) -> None:
        plan = state.reference_search_plan
        if plan is None or plan.level == "none":
            state.reference_snippets = []
            state.metadata["reference_snippet_count"] = 0
            return
        state.reference_snippets = self.reference_searcher.search(
            session_key=preflight_input.request.session_key,
            user_text=preflight_input.request.content,
            l1_history=state.history,
            plan=plan,
        )
        state.metadata["reference_snippet_count"] = len(state.reference_snippets)

    def _run_context_assembly_stage(
        self,
        preflight_input: QueryPreflightInput,
        state: QueryPreflightState,
    ) -> None:
        state.runtime_messages = self.context_assembler.build_runtime_messages(
            history=state.history,
            current_message=preflight_input.request.content,
            current_message_id=preflight_input.request.message_id,
            media=preflight_input.request.media
            if preflight_input.request.media
            else None,
            channel=preflight_input.request.channel,
            chat_id=preflight_input.request.chat_id,
            external_memory=state.external_memory,
            reference_search_plan=state.reference_search_plan,
            reference_snippets=state.reference_snippets,
        )
        state.metadata["runtime_message_count"] = len(state.runtime_messages)
