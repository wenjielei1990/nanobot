from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from nanobot.agent import FileMemoryBackend
from nanobot.agent.context import DefaultContextAssembler
from nanobot.agent.loop import AgentLoop
from nanobot.agent.memory_coordinator import MemoryCoordinator
from nanobot.agent.memory_planner import DefaultMemoryRetrievalPlanner
from nanobot.agent.query_preflight import QueryPreflightPipeline
from nanobot.agent.reference_search import (
    DefaultReferenceSearcher,
    DefaultReferenceSearchPlanner,
)
from nanobot.agent.tools.registry import ToolRegistry
from nanobot.agent.turn_persistence import TurnPersistencePipeline
from nanobot.bus.queue import MessageBus
from nanobot.core.contracts import (
    ConsolidationState,
    LLMOptions,
    MemoryCapabilities,
    MemoryItem,
    MemoryRetrievalPlan,
)
from nanobot.core.runtime_messages import RuntimeMessage
from nanobot.core.runtime_request import RuntimeRequest
from nanobot.providers.base import LLMResponse
from nanobot.session.jsonl_session import JsonlSession
from nanobot.session.jsonl_session_store import JsonlSessionStore
from nanobot.session.jsonl_transcript_store import JsonlTranscriptStore


class FakeSessionStore:
    def __init__(self) -> None:
        self.session = JsonlSession(key="cli:direct")

    def get_or_create(self, key: str):
        self.session.key = key
        return self.session

    def get_key(self, session) -> str:
        return session.key

    def get_history(self, session, *, max_messages: int):
        return session.get_history(max_messages=max_messages)

    def get_unconsolidated_count(self, session) -> int:
        return len(session.messages) - session.last_consolidated

    def snapshot_unconsolidated(self, session):
        snapshot = JsonlSession(key=session.key)
        snapshot.messages = list(session.messages[session.last_consolidated :])
        return snapshot

    def build_consolidation_state(
        self, session, *, archive_all: bool = False
    ) -> ConsolidationState:
        if archive_all:
            return ConsolidationState(
                key=session.key,
                messages=list(session.messages[session.last_consolidated :]),
                last_consolidated=0,
            )
        return ConsolidationState(
            key=session.key,
            messages=list(session.messages),
            last_consolidated=session.last_consolidated,
        )

    def apply_consolidation_result(
        self, session, consolidation_state, *, archive_all: bool = False
    ) -> None:
        if not archive_all:
            session.last_consolidated = consolidation_state.last_consolidated

    def append_entries(self, session, entries) -> None:
        session.messages.extend(entries)

    def persist_turn_messages(
        self,
        session,
        messages,
        *,
        skip: int,
        runtime_context_tag: str,
        tool_result_max_chars: int,
    ) -> None:
        del runtime_context_tag, tool_result_max_chars
        self.append_entries(session, [dict(entry) for entry in messages[skip:]])

    def clear(self, session) -> None:
        session.clear()

    def save(self, session) -> None:
        self.session = session

    def invalidate(self, key: str) -> None:
        del key

    def reset(self, session) -> None:
        session.clear()


class FakeMemoryBackend:
    def __init__(self, items: list[MemoryItem] | None = None) -> None:
        self.items = items or []
        self.context_calls: list[dict] = []
        self.ingest_calls: list[dict] = []
        self.consolidate = AsyncMock(return_value=True)

    def capabilities(self) -> MemoryCapabilities:
        return MemoryCapabilities()

    def get_turn_history(self, *, session_key: str, max_messages: int):
        return None  # delegate to session store

    def get_context_memory(self, **kwargs):
        self.context_calls.append(kwargs)
        return list(self.items)

    async def ingest_turn(self, **kwargs) -> None:
        self.ingest_calls.append(kwargs)


class FakeMemoryRetrievalPlanner:
    def __init__(self, plan: MemoryRetrievalPlan) -> None:
        self.plan_result = plan
        self.calls: list[dict] = []

    def plan(self, **kwargs) -> MemoryRetrievalPlan:
        self.calls.append(kwargs)
        return self.plan_result


def _make_request(
    content: str,
    *,
    session_key: str = "cli:direct",
    channel: str = "cli",
    chat_id: str = "direct",
) -> RuntimeRequest:
    return RuntimeRequest(
        session_key=session_key,
        channel=channel,
        chat_id=chat_id,
        sender_id="user",
        message_id="",
        content=content,
        timestamp=datetime.now(timezone.utc),
    )


def _make_workspace(tmp_path: Path) -> Path:
    workspace = tmp_path / "workspace"
    workspace.mkdir(parents=True)
    return workspace


def _make_loop(
    *,
    workspace: Path,
    provider,
    bus: MessageBus,
    session_store=None,
    memory_backend=None,
    memory_retrieval_planner=None,
    context_assembler=None,
    transcript_store=None,
    query_preflight_pipeline=None,
    tools=None,
    memory_window: int = 100,
) -> AgentLoop:
    resolved_session_store = session_store or JsonlSessionStore(workspace)
    resolved_memory_backend = memory_backend or FileMemoryBackend(workspace)
    resolved_memory_retrieval_planner = (
        memory_retrieval_planner or DefaultMemoryRetrievalPlanner()
    )
    resolved_context_assembler = context_assembler or DefaultContextAssembler(workspace)
    resolved_transcript_store = transcript_store or JsonlTranscriptStore(workspace)
    resolved_query_preflight_pipeline = (
        query_preflight_pipeline
        or QueryPreflightPipeline(
            session_store=resolved_session_store,
            memory_retrieval_planner=resolved_memory_retrieval_planner,
            memory_backend=resolved_memory_backend,
            reference_search_planner=DefaultReferenceSearchPlanner(),
            reference_searcher=DefaultReferenceSearcher(),
            context_assembler=resolved_context_assembler,
            memory_window=memory_window,
        )
    )
    resolved_tools = tools or ToolRegistry()
    llm_options = LLMOptions(model="test-model")
    memory_coordinator = MemoryCoordinator(
        session_store=resolved_session_store,
        memory_backend=resolved_memory_backend,
        provider=provider,
        model=llm_options.model,
        memory_window=memory_window,
    )
    return AgentLoop(
        provider=provider,
        llm_options=llm_options,
        max_iterations=40,
        context_assembler=resolved_context_assembler,
        query_preflight_pipeline=resolved_query_preflight_pipeline,
        tools=resolved_tools,
        memory_coordinator=memory_coordinator,
        turn_persistence_pipeline=TurnPersistencePipeline(
            session_store=resolved_session_store,
            transcript_store=resolved_transcript_store,
            memory_coordinator=memory_coordinator,
        ),
    )


def test_context_assembler_accepts_external_memory_override(tmp_path: Path) -> None:
    workspace = _make_workspace(tmp_path)
    (workspace / "memory").mkdir(parents=True)
    (workspace / "memory" / "MEMORY.md").write_text("from file", encoding="utf-8")

    builder = DefaultContextAssembler(workspace)
    messages = builder.build_runtime_messages(
        history=[],
        current_message="hello",
        external_memory=[MemoryItem(text="## Long-term Memory\nfrom adapter")],
    )

    system_prompt = messages[0].content
    assert "from adapter" in system_prompt
    assert "from file" not in system_prompt


def test_context_assembler_does_not_read_file_memory_without_external_input(
    tmp_path: Path,
) -> None:
    workspace = _make_workspace(tmp_path)
    (workspace / "memory").mkdir(parents=True)
    (workspace / "memory" / "MEMORY.md").write_text(
        "from file unique sentinel", encoding="utf-8"
    )

    builder = DefaultContextAssembler(workspace)
    system_prompt = builder.build_system_prompt()

    assert "from file unique sentinel" not in system_prompt
    assert "# Memory\n\nfrom file unique sentinel" not in system_prompt


@pytest.mark.asyncio
async def test_agent_loop_uses_injected_memory_backend_for_context(
    tmp_path: Path,
) -> None:
    workspace = _make_workspace(tmp_path)
    provider = MagicMock()
    provider.get_default_model.return_value = "test-model"
    provider.chat_with_retry = AsyncMock(
        return_value=LLMResponse(content="done", tool_calls=[])
    )
    bus = MessageBus()
    session_store = FakeSessionStore()
    memory_backend = FakeMemoryBackend(
        [MemoryItem(text="## Long-term Memory\nfrom backend")]
    )
    memory_retrieval_plan = MemoryRetrievalPlan(
        mode="l2_l3", top_k=3, metadata={"source": "test"}
    )
    planner = FakeMemoryRetrievalPlanner(memory_retrieval_plan)

    loop = _make_loop(
        workspace=workspace,
        provider=provider,
        bus=bus,
        session_store=session_store,
        memory_backend=memory_backend,
        memory_retrieval_planner=planner,
        context_assembler=DefaultContextAssembler(workspace),
    )

    request = _make_request("hello")
    response = await loop._process_message(
        request,
        session_store.get_or_create(request.session_key),
    )

    assert response is not None
    assert response.content == "done"
    assert len(planner.calls) == 1
    assert planner.calls[0]["session_key"] == "cli:direct"
    assert planner.calls[0]["user_text"] == "hello"
    assert len(memory_backend.context_calls) == 1
    assert memory_backend.context_calls[0]["plan"] == memory_retrieval_plan
    sent_messages = provider.chat_with_retry.await_args.kwargs["messages"]
    assert "from backend" in sent_messages[0]["content"]


@pytest.mark.asyncio
async def test_agent_loop_uses_default_planner_from_injected_default_query(
    tmp_path: Path,
) -> None:
    workspace = _make_workspace(tmp_path)
    provider = MagicMock()
    provider.get_default_model.return_value = "test-model"
    provider.chat_with_retry = AsyncMock(
        return_value=LLMResponse(content="done", tool_calls=[])
    )
    bus = MessageBus()
    session_store = FakeSessionStore()
    memory_backend = FakeMemoryBackend(
        [MemoryItem(text="## Long-term Memory\nfrom backend")]
    )
    memory_retrieval_plan = MemoryRetrievalPlan(
        mode="l2_l3", top_k=3, metadata={"source": "compat"}
    )

    loop = _make_loop(
        workspace=workspace,
        provider=provider,
        bus=bus,
        session_store=session_store,
        memory_backend=memory_backend,
        memory_retrieval_planner=DefaultMemoryRetrievalPlanner(memory_retrieval_plan),
        context_assembler=DefaultContextAssembler(workspace),
    )

    request = _make_request("hello")
    response = await loop._process_message(
        request,
        session_store.get_or_create(request.session_key),
    )

    assert response is not None
    assert response.content == "done"
    assert len(memory_backend.context_calls) == 1
    assert memory_backend.context_calls[0]["plan"] == memory_retrieval_plan


@pytest.mark.asyncio
async def test_agent_loop_ingests_completed_turns_into_memory_backend(
    tmp_path: Path,
) -> None:
    workspace = _make_workspace(tmp_path)
    provider = MagicMock()
    provider.get_default_model.return_value = "test-model"
    provider.chat_with_retry = AsyncMock(
        return_value=LLMResponse(content="done", tool_calls=[])
    )
    bus = MessageBus()
    session_store = FakeSessionStore()
    memory_backend = FakeMemoryBackend()

    loop = _make_loop(
        workspace=workspace,
        provider=provider,
        bus=bus,
        session_store=session_store,
        memory_backend=memory_backend,
    )

    request = _make_request("hello")
    response = await loop._process_message(
        request,
        session_store.get_or_create(request.session_key),
    )
    assert response is not None
    assert response.content == "done"

    await asyncio.sleep(0)

    assert len(memory_backend.ingest_calls) == 1
    ingest = memory_backend.ingest_calls[0]
    assert ingest["session_key"] == "cli:direct"
    assert [entry["role"] for entry in ingest["messages"]] == ["user", "assistant"]
    assert ingest["messages"][0]["content"] == "hello"
    assert ingest["messages"][1]["content"] == "done"


@pytest.mark.asyncio
async def test_agent_loop_triggers_consolidation_after_turn_persistence(
    tmp_path: Path,
) -> None:
    workspace = _make_workspace(tmp_path)
    provider = MagicMock()
    provider.get_default_model.return_value = "test-model"
    provider.chat_with_retry = AsyncMock(
        return_value=LLMResponse(content="done", tool_calls=[])
    )
    bus = MessageBus()
    session_store = FakeSessionStore()
    memory_backend = FakeMemoryBackend()

    loop = _make_loop(
        workspace=workspace,
        provider=provider,
        bus=bus,
        session_store=session_store,
        memory_backend=memory_backend,
    )

    observed_lengths: list[int] = []

    def _record_after_persist(session) -> None:
        observed_lengths.append(len(session.messages))

    loop.memory_coordinator.maybe_trigger_consolidation = MagicMock(
        side_effect=_record_after_persist
    )

    request = _make_request("hello")
    response = await loop._process_message(
        request,
        session_store.get_or_create(request.session_key),
    )

    assert response is not None
    assert response.content == "done"
    loop.memory_coordinator.maybe_trigger_consolidation.assert_called_once()
    assert observed_lengths == [2]


@pytest.mark.asyncio
async def test_agent_loop_normalizes_runtime_messages_before_provider_call(
    tmp_path: Path,
) -> None:
    workspace = _make_workspace(tmp_path)
    provider = MagicMock()
    provider.get_default_model.return_value = "test-model"
    provider.chat_with_retry = AsyncMock(
        return_value=LLMResponse(content="done", tool_calls=[])
    )
    bus = MessageBus()

    loop = _make_loop(workspace=workspace, provider=provider, bus=bus)

    _, _, messages = await loop._run_agent_loop(
        [
            RuntimeMessage(
                role="user",
                message_id="msg-user",
                content="hello",
                timestamp="2026-04-01T12:00:00",
                metadata={"trace_id": "trace-1"},
            )
        ]
    )

    assert messages[-1].content == "done"
    sent_messages = provider.chat_with_retry.await_args.kwargs["messages"]
    assert sent_messages == [{"role": "user", "content": "hello"}]
    assert messages[0].message_id == "msg-user"


@pytest.mark.asyncio
async def test_agent_loop_consolidate_uses_injected_memory_backend(
    tmp_path: Path,
) -> None:
    workspace = _make_workspace(tmp_path)
    provider = MagicMock()
    provider.get_default_model.return_value = "test-model"
    bus = MessageBus()
    session_store = FakeSessionStore()
    memory_backend = FakeMemoryBackend()
    loop = _make_loop(
        workspace=workspace,
        provider=provider,
        bus=bus,
        session_store=session_store,
        memory_backend=memory_backend,
    )

    session = session_store.get_or_create("cli:direct")
    result = await loop.memory_coordinator._consolidate_memory(session)

    assert result is True
    call = memory_backend.consolidate.await_args
    assert call.args[1] is provider
    assert call.args[2] == "test-model"
    assert call.kwargs == {"archive_all": False, "memory_window": 100}
    assert isinstance(call.args[0], ConsolidationState)
    assert call.args[0].key == "cli:direct"
    assert call.args[0].messages == session.messages


def test_agent_loop_exposes_modular_core_primary_fields(tmp_path: Path) -> None:
    workspace = _make_workspace(tmp_path)
    provider = MagicMock()
    provider.get_default_model.return_value = "test-model"
    provider.chat_with_retry = AsyncMock(
        return_value=LLMResponse(content="done", tool_calls=[])
    )
    bus = MessageBus()

    loop = _make_loop(workspace=workspace, provider=provider, bus=bus)

    assert isinstance(loop.context_assembler, DefaultContextAssembler)
