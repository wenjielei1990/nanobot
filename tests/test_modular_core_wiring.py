from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from nanobot.agent import FileMemoryBackend
from nanobot.agent.context import DefaultContextAssembler
from nanobot.agent.loop import AgentLoop
from nanobot.bus.queue import MessageBus
from nanobot.core.contracts import (
    ConsolidationState,
    LLMOptions,
    MemoryCapabilities,
    MemoryItem,
    MemoryQuery,
)
from nanobot.core.runtime_messages import RuntimeMessage
from nanobot.providers.base import LLMResponse
from nanobot.session.jsonl_session_store import JsonlSessionStore
from nanobot.session.session import Session


class FakeSessionStore:
    def __init__(self) -> None:
        self.session = Session(key="cli:direct")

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
        snapshot = Session(key=session.key)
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
        self.consolidate = AsyncMock(return_value=True)

    def capabilities(self) -> MemoryCapabilities:
        return MemoryCapabilities()

    def get_context_memory(self, **kwargs):
        self.context_calls.append(kwargs)
        return list(self.items)

    async def ingest_turns(self, **kwargs) -> None:
        del kwargs


class FakeMemoryQueryPlanner:
    def __init__(self, query: MemoryQuery) -> None:
        self.query = query
        self.calls: list[dict] = []

    def plan(self, **kwargs) -> MemoryQuery:
        self.calls.append(kwargs)
        return self.query


def _make_workspace(tmp_path: Path) -> Path:
    workspace = tmp_path / "workspace"
    workspace.mkdir(parents=True)
    return workspace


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


def test_context_assembler_does_not_read_file_memory_without_external_input(tmp_path: Path) -> None:
    workspace = _make_workspace(tmp_path)
    (workspace / "memory").mkdir(parents=True)
    (workspace / "memory" / "MEMORY.md").write_text("from file unique sentinel", encoding="utf-8")

    builder = DefaultContextAssembler(workspace)
    system_prompt = builder.build_system_prompt()

    assert "from file unique sentinel" not in system_prompt
    assert "# Memory\n\nfrom file unique sentinel" not in system_prompt


@pytest.mark.asyncio
async def test_agent_loop_uses_injected_memory_backend_for_context(tmp_path: Path) -> None:
    workspace = _make_workspace(tmp_path)
    provider = MagicMock()
    provider.get_default_model.return_value = "test-model"
    provider.chat_with_retry = AsyncMock(return_value=LLMResponse(content="done", tool_calls=[]))
    bus = MessageBus()
    session_store = FakeSessionStore()
    memory_backend = FakeMemoryBackend([MemoryItem(text="## Long-term Memory\nfrom backend")])
    memory_query = MemoryQuery(mode="l2_l3", top_k=3, metadata={"source": "test"})
    planner = FakeMemoryQueryPlanner(memory_query)

    loop = AgentLoop(
        bus=bus,
        provider=provider,
        workspace=workspace,
        llm_options=LLMOptions(model="test-model"),
        session_store=session_store,
        memory_backend=memory_backend,
        memory_query_planner=planner,
        context_assembler=DefaultContextAssembler(workspace),
    )

    response = await loop._process_direct_for_tests(
        "hello", session_key="cli:direct", channel="cli", chat_id="direct"
    )

    assert response == "done"
    assert len(planner.calls) == 1
    assert planner.calls[0]["session_key"] == "cli:direct"
    assert planner.calls[0]["user_text"] == "hello"
    assert len(memory_backend.context_calls) == 1
    assert memory_backend.context_calls[0]["query"] == memory_query
    sent_messages = provider.chat_with_retry.await_args.kwargs["messages"]
    assert "from backend" in sent_messages[0]["content"]


@pytest.mark.asyncio
async def test_agent_loop_uses_default_planner_from_memory_query(tmp_path: Path) -> None:
    workspace = _make_workspace(tmp_path)
    provider = MagicMock()
    provider.get_default_model.return_value = "test-model"
    provider.chat_with_retry = AsyncMock(return_value=LLMResponse(content="done", tool_calls=[]))
    bus = MessageBus()
    session_store = FakeSessionStore()
    memory_backend = FakeMemoryBackend([MemoryItem(text="## Long-term Memory\nfrom backend")])
    memory_query = MemoryQuery(mode="l2_l3", top_k=3, metadata={"source": "compat"})

    loop = AgentLoop(
        bus=bus,
        provider=provider,
        workspace=workspace,
        llm_options=LLMOptions(model="test-model"),
        session_store=session_store,
        memory_backend=memory_backend,
        memory_query=memory_query,
        context_assembler=DefaultContextAssembler(workspace),
    )

    response = await loop._process_direct_for_tests(
        "hello", session_key="cli:direct", channel="cli", chat_id="direct"
    )

    assert response == "done"
    assert len(memory_backend.context_calls) == 1
    assert memory_backend.context_calls[0]["query"] == memory_query


@pytest.mark.asyncio
async def test_agent_loop_normalizes_runtime_messages_before_provider_call(tmp_path: Path) -> None:
    workspace = _make_workspace(tmp_path)
    provider = MagicMock()
    provider.get_default_model.return_value = "test-model"
    provider.chat_with_retry = AsyncMock(return_value=LLMResponse(content="done", tool_calls=[]))
    bus = MessageBus()

    loop = AgentLoop(
        bus=bus,
        provider=provider,
        workspace=workspace,
        llm_options=LLMOptions(model="test-model"),
    )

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
async def test_agent_loop_consolidate_uses_injected_memory_backend(tmp_path: Path) -> None:
    workspace = _make_workspace(tmp_path)
    provider = MagicMock()
    provider.get_default_model.return_value = "test-model"
    bus = MessageBus()
    session_store = FakeSessionStore()
    memory_backend = FakeMemoryBackend()
    loop = AgentLoop(
        bus=bus,
        provider=provider,
        workspace=workspace,
        llm_options=LLMOptions(model="test-model"),
        session_store=session_store,
        memory_backend=memory_backend,
    )

    session = session_store.get_or_create("cli:direct")
    result = await loop.memory_coordinator._consolidate_memory(session)

    assert result is True
    call = memory_backend.consolidate.await_args
    assert call.args[1] is provider
    assert call.args[2] == "test-model"
    assert call.kwargs == {"archive_all": False, "memory_window": loop.memory_window}
    assert isinstance(call.args[0], ConsolidationState)
    assert call.args[0].key == "cli:direct"
    assert call.args[0].messages == session.messages


def test_agent_loop_exposes_modular_core_primary_fields(tmp_path: Path) -> None:
    workspace = _make_workspace(tmp_path)
    provider = MagicMock()
    provider.get_default_model.return_value = "test-model"
    provider.chat_with_retry = AsyncMock(return_value=LLMResponse(content="done", tool_calls=[]))
    bus = MessageBus()

    loop = AgentLoop(
        bus=bus, provider=provider, workspace=workspace, llm_options=LLMOptions(model="test-model")
    )

    assert isinstance(loop.session_store, JsonlSessionStore)
    assert isinstance(loop.context_assembler, DefaultContextAssembler)
    assert isinstance(loop.memory_backend, FileMemoryBackend)
