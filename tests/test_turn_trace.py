from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from nanobot.agent.context import DefaultContextAssembler
from nanobot.agent.query_preflight import QueryPreflightPipeline
from nanobot.bus.events import InboundMessage
from nanobot.bus.queue import MessageBus
from nanobot.core.contracts import LLMOptions, MemoryItem, MemoryQuery
from nanobot.core.runtime_events import RuntimeEvent
from nanobot.core.runtime_request import RuntimeRequest
from nanobot.core.trace_collector import TraceCollector
from nanobot.providers.base import LLMResponse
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
        del session, archive_all
        return None

    def apply_consolidation_result(self, session, consolidation_state, *, archive_all: bool = False):
        del session, consolidation_state, archive_all

    def reset(self, session) -> None:
        session.clear()


class _FakeMemoryBackend:
    def __init__(self, items: list[MemoryItem] | None = None) -> None:
        self.items = items or []

    def get_context_memory(self, **kwargs):
        del kwargs
        return list(self.items)


class _FakeMemoryQueryPlanner:
    def __init__(self, query: MemoryQuery) -> None:
        self.query = query

    def plan(self, **kwargs) -> MemoryQuery:
        del kwargs
        return self.query


def _make_workspace(tmp_path: Path) -> Path:
    workspace = tmp_path / "workspace"
    workspace.mkdir(parents=True)
    return workspace


def _make_runner():
    from nanobot.agent.loop import AgentLoop
    from nanobot.agent.runner import AgentRunner

    bus = MessageBus()
    provider = MagicMock()
    provider.get_default_model.return_value = "test-model"
    workspace = MagicMock()
    workspace.__truediv__ = MagicMock(return_value=MagicMock())

    with (
        patch("nanobot.agent.loop.DefaultContextAssembler"),
        patch("nanobot.agent.loop.JsonlSessionStore"),
        patch("nanobot.agent.loop.JsonlTranscriptStore"),
        patch("nanobot.agent.loop.SubagentManager") as MockSubMgr,
    ):
        MockSubMgr.return_value.cancel_by_session = AsyncMock(return_value=0)
        loop = AgentLoop(
            bus=bus,
            provider=provider,
            workspace=workspace,
            llm_options=LLMOptions(model="test-model"),
        )
    runner = AgentRunner(loop)
    return runner, bus


def test_query_preflight_pipeline_records_turn_trace(tmp_path: Path) -> None:
    workspace = _make_workspace(tmp_path)
    store = _FakeSessionStore()
    session = store.get_or_create("cli:direct")
    planner = _FakeMemoryQueryPlanner(MemoryQuery(mode="l2_l3", top_k=3))
    backend = _FakeMemoryBackend([MemoryItem(text="remember this", source="file_memory")])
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
        content="hello trace",
        timestamp=session.updated_at,
        metadata={"debug_mode": "metadata", "turn_id": "turn-1", "trace_id": "trace-1"},
    )
    collector = TraceCollector(request, enabled=True)

    pipeline.prepare(session=session, request=request, trace_collector=collector)
    trace = collector.build()

    assert trace is not None
    assert trace.trace_id == "trace-1"
    assert trace.preflight["history_count"] == 0
    assert trace.preflight["memory_query"]["mode"] == "l2_l3"
    assert trace.preflight["external_memory_count"] == 1
    assert trace.preflight["metadata"]["stages"] == [
        "session_snapshot",
        "memory_retrieval_planning",
        "external_memory_fetch",
        "context_assembly",
    ]
    assert "timings_ms" in trace.preflight["metadata"]
    assert isinstance(trace.request["message_id"], str)
    assert isinstance(trace.assembled_context["runtime_messages"][-1]["message_id"], str)
    assert trace.assembled_context["provider_messages"][-1]["role"] == "user"
    assert "message_id" not in trace.assembled_context["provider_messages"][-1]


@pytest.mark.asyncio
async def test_runner_collects_recent_turn_trace_for_debug_requests() -> None:
    runner, bus = _make_runner()
    del bus
    runner._loop._process_message = AsyncMock(
        return_value=RuntimeEvent(
            event_type="assistant.final",
            channel="test",
            chat_id="c1",
            content="hi",
        )
    )

    msg = InboundMessage(
        channel="test",
        sender_id="u1",
        chat_id="c1",
        content="hello",
        metadata={"debug_mode": "metadata"},
    )

    await runner._dispatch(msg)

    traces = runner.get_recent_traces()
    assert len(traces) == 1
    trace = traces[0]
    assert trace.request["content"] == "hello"
    assert trace.final_event is not None
    assert trace.final_event["event_type"] == "assistant.final"
    assert trace.turn_id is not None
    assert trace.trace_id is not None
    assert runner.get_trace(trace.trace_id) is not None
