from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from nanobot.agent.context import DefaultContextAssembler
from nanobot.agent.memory_coordinator import MemoryCoordinator
from nanobot.agent.query_preflight import QueryPreflightPipeline
from nanobot.agent.reference_search import (
    DefaultReferenceSearcher,
    DefaultReferenceSearchPlanner,
)
from nanobot.agent.tools.base import Tool
from nanobot.agent.tools.registry import ToolRegistry
from nanobot.agent.turn_persistence import TurnPersistencePipeline
from nanobot.bus.events import InboundMessage
from nanobot.bus.queue import MessageBus
from nanobot.core.contracts import (
    LLMOptions,
    MemoryItem,
    MemoryRetrievalPlan,
)
from nanobot.core.json_trace_store import JsonTraceStore
from nanobot.core.runtime_events import RuntimeEvent
from nanobot.core.runtime_messages import RuntimeMessage, create_message_uuid
from nanobot.core.runtime_request import RuntimeRequest
from nanobot.core.trace_collector import TraceCollector
from nanobot.core.trace_manager import TraceManager
from nanobot.providers.base import LLMResponse, ToolCallRequest
from nanobot.session.jsonl_session import JsonlSession


class _FakeSessionStore:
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

    def apply_consolidation_result(
        self, session, consolidation_state, *, archive_all: bool = False
    ):
        del session, consolidation_state, archive_all

    def reset(self, session) -> None:
        session.clear()


class _FakeMemoryBackend:
    def __init__(self, items: list[MemoryItem] | None = None) -> None:
        self.items = items or []

    def get_turn_history(self, *, session_key: str, max_messages: int):
        return None  # delegate to session store

    def get_context_memory(self, **kwargs):
        del kwargs
        return list(self.items)

    async def ingest_turn(self, **kwargs) -> None:
        del kwargs


class _FakeMemoryRetrievalPlanner:
    def __init__(self, plan: MemoryRetrievalPlan) -> None:
        self.plan_result = plan

    def plan(self, **kwargs) -> MemoryRetrievalPlan:
        del kwargs
        return self.plan_result


class _EchoTool(Tool):
    @property
    def name(self) -> str:
        return "echo"

    @property
    def description(self) -> str:
        return "Echo text."

    @property
    def parameters(self) -> dict[str, object]:
        return {
            "type": "object",
            "properties": {"text": {"type": "string"}},
            "required": ["text"],
        }

    async def execute(self, **kwargs):
        return f"echo:{kwargs['text']}"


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

    class _NoopSubagents:
        async def cancel_by_session(self, session_key: str) -> int:
            del session_key
            return 0

    llm_options = LLMOptions(model="test-model")
    session_store = _FakeSessionStore()
    context_assembler = MagicMock()
    transcript_store = MagicMock()
    query_preflight_pipeline = MagicMock()
    memory_backend = _FakeMemoryBackend()
    memory_coordinator = MemoryCoordinator(
        session_store=session_store,
        memory_backend=memory_backend,
        provider=provider,
        model=llm_options.model,
        memory_window=100,
    )
    loop = AgentLoop(
        provider=provider,
        llm_options=llm_options,
        max_iterations=40,
        context_assembler=context_assembler,
        query_preflight_pipeline=query_preflight_pipeline,
        tools=ToolRegistry(),
        memory_coordinator=memory_coordinator,
        turn_persistence_pipeline=TurnPersistencePipeline(
            session_store=session_store,
            transcript_store=transcript_store,
            memory_coordinator=memory_coordinator,
        ),
    )
    runner = AgentRunner(
        loop,
        bus,
        subagents=_NoopSubagents(),
        session_store=session_store,
        transcript_store=transcript_store,
    )
    return runner, bus


def test_query_preflight_pipeline_records_turn_trace(tmp_path: Path) -> None:
    workspace = _make_workspace(tmp_path)
    store = _FakeSessionStore()
    session = store.get_or_create("cli:direct")
    planner = _FakeMemoryRetrievalPlanner(MemoryRetrievalPlan(mode="l2_l3", top_k=3))
    backend = _FakeMemoryBackend(
        [MemoryItem(text="remember this", source="file_memory")]
    )
    pipeline = QueryPreflightPipeline(
        session_store=store,
        memory_retrieval_planner=planner,
        memory_backend=backend,
        reference_search_planner=DefaultReferenceSearchPlanner(),
        reference_searcher=DefaultReferenceSearcher(),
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
    assert trace.preflight["query_sketch"] == {
        "knowledge_scope": "external",
        "evidence_mode": "abstract",
        "view_hint": "current",
        "reasoning_hint": "FAST_OK",
        "entity_kind": None,
        "selector_kind": None,
        "external_fact_kind": None,
        "temporal_scope": None,
        "internal_resolution_required": False,
        "parser_confidence": 0.86,
        "routing_confidence": 0.88,
        "metadata": {"cues": []},
    }
    assert trace.preflight["memory_retrieval_plan"]["mode"] == "l2_l3"
    assert trace.preflight["external_memory_count"] == 1
    assert trace.preflight["reference_search_plan"] == {
        "level": "none",
        "knowledge_scope": "external",
        "source_types": [],
        "query_text": "hello trace",
        "query_mode": "fact",
        "reason": "no_reference_needed",
        "metadata": {
            "route_kind": "model-first",
            "evidence_mode": "abstract",
            "l1_overlap_terms": [],
            "query_sketch_present": True,
            "query_sketch": {
                "knowledge_scope": "external",
                "evidence_mode": "abstract",
                "view_hint": "current",
                "reasoning_hint": "FAST_OK",
                "entity_kind": None,
                "selector_kind": None,
                "external_fact_kind": None,
                "temporal_scope": None,
                "internal_resolution_required": False,
            },
            "memory_plan_mode": "l2_l3",
            "abstract_memory_present": True,
            "memory_hint_sources": ["file_memory"],
        },
    }
    assert trace.preflight["reference_snippet_count"] == 0
    assert trace.preflight["metadata"]["stages"] == [
        "session_snapshot",
        "query_sketch",
        "memory_retrieval_planning",
        "external_memory_fetch",
        "reference_search_planning",
        "reference_plan_enrichment",
        "reference_search",
        "context_assembly",
    ]
    assert "timings_ms" in trace.preflight["metadata"]
    assert isinstance(trace.request["message_id"], str)
    assert isinstance(
        trace.assembled_context["runtime_messages"][-1]["message_id"], str
    )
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
    assert runner.get_trace(trace.session_key, trace.trace_id) is not None


def test_trace_manager_request_debug_mode_false_overrides_env(monkeypatch) -> None:
    monkeypatch.setenv("NANOBOT_DEBUG_TRACE", "1")
    request = RuntimeRequest(
        session_key="cli:direct",
        channel="cli",
        sender_id="user",
        chat_id="direct",
        message_id=create_message_uuid(),
        content="hello",
        timestamp=datetime.now(timezone.utc),
        metadata={"debug_mode": False},
    )

    collector = TraceManager().start(request)

    assert collector.enabled is False
    assert "trace_id" not in request.metadata
    assert "turn_id" not in request.metadata


def test_trace_manager_persists_trace_and_loads_from_disk(tmp_path: Path) -> None:
    store = JsonTraceStore(tmp_path)
    manager = TraceManager(trace_store=store)
    request = RuntimeRequest(
        session_key="ws:chat-1",
        channel="ws",
        sender_id="user",
        chat_id="chat-1",
        message_id=create_message_uuid(),
        content="hello",
        timestamp=datetime.now(timezone.utc),
        metadata={"debug_mode": True},
    )

    collector = manager.start(request)
    manager.finish(
        collector,
        RuntimeEvent(
            event_type="assistant.final",
            channel="ws",
            chat_id="chat-1",
            content="done",
        ),
    )

    trace_id = request.metadata["trace_id"]
    manager._recent_traces.clear()
    trace = manager.get_trace("ws:chat-1", trace_id)

    assert trace is not None
    assert trace.trace_id == trace_id
    assert trace.request["content"] == "hello"
    assert trace.final_event is not None
    assert trace.final_event["event_type"] == "assistant.final"


def test_trace_manager_does_not_persist_when_trace_collection_disabled(
    tmp_path: Path,
) -> None:
    store = JsonTraceStore(tmp_path)
    manager = TraceManager(trace_store=store)
    request = RuntimeRequest(
        session_key="ws:chat-1",
        channel="ws",
        sender_id="user",
        chat_id="chat-1",
        message_id=create_message_uuid(),
        content="hello",
        timestamp=datetime.now(timezone.utc),
        metadata={"debug_mode": False},
    )

    collector = manager.start(request)
    manager.finish(
        collector,
        RuntimeEvent(
            event_type="assistant.final",
            channel="ws",
            chat_id="chat-1",
            content="done",
        ),
    )

    persisted = list((tmp_path / "debug" / "traces").rglob("*.json"))
    assert persisted == []


@pytest.mark.asyncio
async def test_agent_loop_records_provider_calls_and_tool_steps(tmp_path: Path) -> None:
    from nanobot.agent.loop import AgentLoop

    workspace = _make_workspace(tmp_path)
    provider = MagicMock()
    provider.get_default_model.return_value = "test-model"
    provider.chat_with_retry = AsyncMock(
        side_effect=[
            LLMResponse(
                content=None,
                tool_calls=[
                    ToolCallRequest(
                        id="call-1", name="echo", arguments={"text": "hello"}
                    )
                ],
                finish_reason="tool_calls",
                usage={"input_tokens": 12, "output_tokens": 4},
            ),
            LLMResponse(
                content="done",
                finish_reason="stop",
                usage={"input_tokens": 18, "output_tokens": 6},
            ),
        ]
    )
    tools = ToolRegistry()
    tools.register(_EchoTool())
    session_store = _FakeSessionStore()
    context_assembler = DefaultContextAssembler(workspace)
    memory_backend = _FakeMemoryBackend()
    transcript_store = MagicMock()
    memory_coordinator = MemoryCoordinator(
        session_store=session_store,
        memory_backend=memory_backend,
        provider=provider,
        model="test-model",
        memory_window=100,
    )
    planner = _FakeMemoryRetrievalPlanner(MemoryRetrievalPlan())
    request = RuntimeRequest(
        session_key="cli:direct",
        channel="cli",
        sender_id="user",
        chat_id="direct",
        message_id=create_message_uuid(),
        content="hello",
        timestamp=datetime.now(timezone.utc),
        metadata={"debug_mode": "metadata", "turn_id": "turn-2", "trace_id": "trace-2"},
    )
    collector = TraceCollector(request, enabled=True)
    loop = AgentLoop(
        provider=provider,
        llm_options=LLMOptions(model="test-model"),
        max_iterations=40,
        context_assembler=context_assembler,
        query_preflight_pipeline=QueryPreflightPipeline(
            session_store=session_store,
            memory_retrieval_planner=planner,
            memory_backend=memory_backend,
            reference_search_planner=DefaultReferenceSearchPlanner(),
            reference_searcher=DefaultReferenceSearcher(),
            context_assembler=context_assembler,
            memory_window=100,
        ),
        tools=tools,
        memory_coordinator=memory_coordinator,
        turn_persistence_pipeline=TurnPersistencePipeline(
            session_store=session_store,
            transcript_store=transcript_store,
            memory_coordinator=memory_coordinator,
        ),
    )

    final_content, tools_used, messages = await loop._run_agent_loop(
        [
            RuntimeMessage(role="system", content="sys"),
            RuntimeMessage(role="user", message_id=request.message_id, content="hello"),
        ],
        trace_collector=collector,
    )
    trace = collector.build()

    assert final_content == "done"
    assert tools_used == ["echo"]
    assert len(messages) >= 4
    assert trace is not None
    assert len(trace.provider_calls) == 2
    assert trace.provider_calls[0]["tool_call_count"] == 1
    assert trace.provider_calls[0]["tool_call_names"] == ["echo"]
    assert trace.provider_calls[1]["finish_reason"] == "stop"
    assert len(trace.tool_steps) == 1
    assert trace.tool_steps[0]["tool_name"] == "echo"
    assert trace.tool_steps[0]["tool_call_id"] == "call-1"
    assert trace.tool_steps[0]["ok"] is True
    assert "echo:hello" in trace.tool_steps[0]["result_preview"]
