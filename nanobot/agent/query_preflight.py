"""Query-time preflight preparation for a single agent turn."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from nanobot.bus.events import InboundMessage
from nanobot.core.contracts import (
    ContextAssembler,
    MemoryBackend,
    MemoryItem,
    MemoryQuery,
    MemoryQueryPlanner,
    SessionStore,
)
from nanobot.core.runtime_messages import RuntimeMessage


@dataclass
class QueryPreflightInput:
    """Immutable inputs for query-time context preparation."""

    session: Any
    session_key: str
    message: InboundMessage
    channel: str
    chat_id: str
    memory_window: int


@dataclass
class QueryPreflightState:
    """Mutable state accumulated while preparing a turn."""

    history: list[dict[str, Any]] = field(default_factory=list)
    memory_query: MemoryQuery | None = None
    external_memory: list[MemoryItem] = field(default_factory=list)
    runtime_messages: list[RuntimeMessage] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=lambda: {"stages": []})


@dataclass
class PreparedQueryTurn:
    """Ready-to-run query turn after preflight preparation."""

    session: Any
    session_key: str
    history: list[dict[str, Any]]
    memory_query: MemoryQuery | None
    external_memory: list[MemoryItem]
    runtime_messages: list[RuntimeMessage]
    metadata: dict[str, Any] = field(default_factory=dict)


class QueryPreflightPipeline:
    """Explicit query-time context preparation pipeline."""

    def __init__(
        self,
        *,
        session_store: SessionStore,
        memory_query_planner: MemoryQueryPlanner,
        memory_backend: MemoryBackend,
        context_assembler: ContextAssembler,
        memory_window: int,
    ) -> None:
        self.session_store = session_store
        self.memory_query_planner = memory_query_planner
        self.memory_backend = memory_backend
        self.context_assembler = context_assembler
        self.memory_window = memory_window

    def prepare(
        self,
        *,
        session: Any,
        session_key: str,
        message: InboundMessage,
        channel: str,
        chat_id: str,
    ) -> PreparedQueryTurn:
        """Prepare the full set of runtime inputs for a single query turn."""
        preflight_input = QueryPreflightInput(
            session=session,
            session_key=session_key,
            message=message,
            channel=channel,
            chat_id=chat_id,
            memory_window=self.memory_window,
        )
        state = QueryPreflightState()

        self._run_session_snapshot_stage(preflight_input, state)
        self._run_memory_retrieval_planning_stage(preflight_input, state)
        self._run_external_memory_fetch_stage(preflight_input, state)
        self._run_context_assembly_stage(preflight_input, state)

        return PreparedQueryTurn(
            session=preflight_input.session,
            session_key=preflight_input.session_key,
            history=list(state.history),
            memory_query=state.memory_query,
            external_memory=list(state.external_memory),
            runtime_messages=list(state.runtime_messages),
            metadata=dict(state.metadata),
        )

    def _run_session_snapshot_stage(
        self,
        preflight_input: QueryPreflightInput,
        state: QueryPreflightState,
    ) -> None:
        state.history = self.session_store.get_history(
            preflight_input.session,
            max_messages=preflight_input.memory_window,
        )
        state.metadata["history_count"] = len(state.history)
        state.metadata["stages"].append("session_snapshot")

    def _run_memory_retrieval_planning_stage(
        self,
        preflight_input: QueryPreflightInput,
        state: QueryPreflightState,
    ) -> None:
        state.memory_query = self.memory_query_planner.plan(
            session_key=preflight_input.session_key,
            user_text=preflight_input.message.content,
            l1_history=state.history,
        )
        if state.memory_query is not None:
            state.metadata["memory_query_mode"] = state.memory_query.mode
            state.metadata["memory_query_top_k"] = state.memory_query.top_k
        state.metadata["stages"].append("memory_retrieval_planning")

    def _run_external_memory_fetch_stage(
        self,
        preflight_input: QueryPreflightInput,
        state: QueryPreflightState,
    ) -> None:
        state.external_memory = self.memory_backend.get_context_memory(
            session_key=preflight_input.session_key,
            user_text=preflight_input.message.content,
            l1_history=state.history,
            query=state.memory_query,
        )
        state.metadata["external_memory_count"] = len(state.external_memory)
        state.metadata["stages"].append("external_memory_fetch")

    def _run_context_assembly_stage(
        self,
        preflight_input: QueryPreflightInput,
        state: QueryPreflightState,
    ) -> None:
        state.runtime_messages = self.context_assembler.build_runtime_messages(
            history=state.history,
            current_message=preflight_input.message.content,
            media=preflight_input.message.media if preflight_input.message.media else None,
            channel=preflight_input.channel,
            chat_id=preflight_input.chat_id,
            external_memory=state.external_memory,
        )
        state.metadata["runtime_message_count"] = len(state.runtime_messages)
        state.metadata["stages"].append("context_assembly")
