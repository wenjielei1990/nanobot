from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from nanobot.agent import PreparedQueryTurn, QueryPreflightPipeline
from nanobot.agent.context import DefaultContextAssembler
from nanobot.agent.loop import AgentLoop
from nanobot.agent.memory_coordinator import MemoryCoordinator
from nanobot.agent.turn_persistence import TurnPersistencePipeline
from nanobot.agent.tools.registry import ToolRegistry
from nanobot.bus.queue import MessageBus
from nanobot.core.contracts import LLMOptions, MemoryItem, MemoryQuery
from nanobot.core.runtime_request import RuntimeRequest
from nanobot.core.runtime_messages import RuntimeMessage
from nanobot.providers.base import LLMResponse
from nanobot.session.jsonl_transcript_store import JsonlTranscriptStore
from nanobot.session.session import Session


class _FakeSessionStore:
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
        session.messages.extend(dict(entry) for entry in messages[skip:])

    def save(self, session) -> None:
        self.session = session

    def build_consolidation_state(self, session, *, archive_all: bool = False):
        del archive_all
        return None

    def apply_consolidation_result(self, session, consolidation_state, *, archive_all: bool = False):
        del session, consolidation_state, archive_all

    def reset(self, session) -> None:
        session.clear()


class _FakeMemoryBackend:
    def __init__(self, items: list[MemoryItem] | None = None) -> None:
        self.items = items or []
        self.calls: list[dict] = []

    def get_context_memory(self, **kwargs):
        self.calls.append(kwargs)
        return list(self.items)

    async def ingest_turns(self, **kwargs) -> None:
        del kwargs


class _FakeMemoryQueryPlanner:
    def __init__(self, query: MemoryQuery) -> None:
        self.query = query
        self.calls: list[dict] = []

    def plan(self, **kwargs) -> MemoryQuery:
        self.calls.append(kwargs)
        return self.query


class _FakeQueryPreflightPipeline:
    def __init__(self, prepared_turn: PreparedQueryTurn) -> None:
        self.prepared_turn = prepared_turn
        self.calls: list[dict] = []

    def prepare(self, **kwargs) -> PreparedQueryTurn:
        self.calls.append(kwargs)
        return self.prepared_turn


def _make_workspace(tmp_path: Path) -> Path:
    workspace = tmp_path / "workspace"
    workspace.mkdir(parents=True)
    return workspace


class _NoopSubagents:
    async def cancel_by_session(self, session_key: str) -> int:
        del session_key
        return 0


def _make_loop(
    *,
    workspace: Path,
    provider,
    session_store,
    query_preflight_pipeline,
) -> AgentLoop:
    context_assembler = DefaultContextAssembler(workspace)
    transcript_store = JsonlTranscriptStore(workspace)
    memory_backend = _FakeMemoryBackend()
    memory_coordinator = MemoryCoordinator(
        session_store=session_store,
        memory_backend=memory_backend,
        provider=provider,
        model="test-model",
        memory_window=100,
    )
    return AgentLoop(
        bus=MessageBus(),
        provider=provider,
        llm_options=LLMOptions(model="test-model"),
        max_iterations=40,
        session_store=session_store,
        context_assembler=context_assembler,
        transcript_store=transcript_store,
        query_preflight_pipeline=query_preflight_pipeline,
        tools=ToolRegistry(),
        subagents=_NoopSubagents(),
        memory_coordinator=memory_coordinator,
        turn_persistence_pipeline=TurnPersistencePipeline(
            session_store=session_store,
            transcript_store=transcript_store,
            memory_coordinator=memory_coordinator,
        ),
    )


def test_query_preflight_pipeline_prepares_runtime_turn(tmp_path: Path) -> None:
    workspace = _make_workspace(tmp_path)
    store = _FakeSessionStore()
    session = store.get_or_create("cli:direct")
    session.messages = [
        {
            "role": "assistant",
            "content": "previous reply",
            "timestamp": "2026-04-02T10:00:00",
        }
    ]
    planner = _FakeMemoryQueryPlanner(MemoryQuery(mode="l2_l3", top_k=3))
    backend = _FakeMemoryBackend([MemoryItem(text="## Long-term Memory\nremember this")])
    pipeline = QueryPreflightPipeline(
        session_store=store,
        memory_query_planner=planner,
        memory_backend=backend,
        context_assembler=DefaultContextAssembler(workspace),
        memory_window=20,
    )
    request = RuntimeRequest(
        session_key="cli:direct",
        channel="cli",
        sender_id="user",
        chat_id="direct",
        message_id="",
        content="hello",
        timestamp=session.updated_at,
    )

    prepared = pipeline.prepare(
        session=session,
        request=request,
    )

    assert prepared.history == store.get_history(session, max_messages=20)
    assert prepared.memory_query is planner.query
    assert prepared.external_memory == backend.items
    assert prepared.runtime_messages[0].role == "system"
    assert prepared.runtime_messages[-1].role == "user"
    assert isinstance(prepared.runtime_messages[-1].message_id, str)
    assert prepared.metadata["stages"] == [
        "session_snapshot",
        "memory_retrieval_planning",
        "external_memory_fetch",
        "context_assembly",
    ]
    assert prepared.metadata["memory_query_mode"] == "l2_l3"
    assert prepared.metadata["external_memory_count"] == 1


@pytest.mark.asyncio
async def test_agent_loop_uses_injected_query_preflight_pipeline(tmp_path: Path) -> None:
    workspace = _make_workspace(tmp_path)
    provider = MagicMock()
    provider.get_default_model.return_value = "test-model"
    provider.chat_with_retry = AsyncMock(return_value=LLMResponse(content="done", tool_calls=[]))
    bus = MessageBus()
    store = _FakeSessionStore()
    session = store.get_or_create("cli:direct")
    pipeline = _FakeQueryPreflightPipeline(
        PreparedQueryTurn(
            session=session,
            session_key="cli:direct",
            history=[],
            memory_query=MemoryQuery(),
            external_memory=[],
            runtime_messages=[RuntimeMessage(role="user", content="hello")],
            metadata={"stages": ["injected"]},
        )
    )

    del bus
    loop = _make_loop(
        workspace=workspace,
        provider=provider,
        session_store=store,
        query_preflight_pipeline=pipeline,
    )

    response = await loop._process_message(
        RuntimeRequest(
            session_key="cli:direct",
            channel="cli",
            sender_id="user",
            chat_id="direct",
            message_id="",
            content="hello",
            timestamp=session.updated_at,
        )
    )

    assert response is not None
    assert response.content == "done"
    assert len(pipeline.calls) == 1
    assert pipeline.calls[0]["session"] is session
    assert pipeline.calls[0]["request"].session_key == "cli:direct"
    assert pipeline.calls[0]["request"].content == "hello"
    assert isinstance(pipeline.calls[0]["request"].message_id, str)
