from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from nanobot.agent.context import DefaultContextAssembler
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
    TurnIngestStats,
)
from nanobot.core.json_trace_store import JsonTraceStore
from nanobot.core.runtime_events import RuntimeEvent
from nanobot.core.runtime_messages import RuntimeMessage, create_message_uuid
from nanobot.core.runtime_request import RuntimeRequest
from nanobot.core.trace_collector import TraceCollector
from nanobot.core.trace_manager import TraceManager
from nanobot.providers.base import LLMResponse, ToolCallRequest


class _FakeMemoryBackend:
    def __init__(self, items: list[MemoryItem] | None = None) -> None:
        self.items = items or []

    def get_turn_history(self, *, session_key: str, max_messages: int):
        return None  # delegate to session store

    def get_context_memory(self, **kwargs):
        del kwargs
        return list(self.items)

    def ingest_turn(self, **kwargs) -> TurnIngestStats:
        del kwargs
        return TurnIngestStats(0, 0, 0, False)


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
    context_assembler = MagicMock()
    query_preflight_pipeline = MagicMock()
    memory_backend = _FakeMemoryBackend()
    loop = AgentLoop(
        provider=provider,
        llm_options=llm_options,
        max_iterations=40,
        context_assembler=context_assembler,
        query_preflight_pipeline=query_preflight_pipeline,
        tools=ToolRegistry(),
        turn_persistence_pipeline=TurnPersistencePipeline(
            memory_backend=memory_backend,
        ),
    )
    runner = AgentRunner(
        loop,
        bus,
        subagents=_NoopSubagents(),
    )
    return runner, bus


def test_query_preflight_pipeline_records_turn_trace(tmp_path: Path) -> None:
    workspace = _make_workspace(tmp_path)
    planner = _FakeMemoryRetrievalPlanner(MemoryRetrievalPlan(mode="l2_l3", top_k=3))
    backend = _FakeMemoryBackend(
        [MemoryItem(text="remember this", source="file_memory")]
    )
    pipeline = QueryPreflightPipeline(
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
        timestamp=datetime.now(timezone.utc),
        debug_mode=True,
        turn_id="turn-1",
        trace_id="trace-1",
    )
    collector = TraceCollector(request, enabled=True)

    pipeline.prepare(request=request, trace_collector=collector)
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
    assert trace.preflight["trace"]["stages"] == [
        "voice_transcription",
        "session_snapshot",
        "query_sketch",
        "memory_retrieval_planning",
        "external_memory_fetch",
        "reference_search_planning",
        "reference_plan_enrichment",
        "reference_search",
        "context_assembly",
    ]
    assert "timings_ms" in trace.preflight["trace"]
    assert isinstance(trace.request["message_id"], str)
    assert isinstance(
        trace.assembled_context["runtime_messages"][-1]["message_id"], str
    )
    assert trace.assembled_context["provider_messages"][-1]["role"] == "user"
    assert "message_id" not in trace.assembled_context["provider_messages"][-1]


def test_trace_collector_records_structured_knowledge_and_memory_retrieval() -> None:
    request = RuntimeRequest(
        session_key="cli:direct",
        channel="cli",
        sender_id="user",
        chat_id="direct",
        message_id="message-1",
        content="Where does my child go to the doctor?",
        timestamp=datetime.now(timezone.utc),
        debug_mode=True,
        turn_id="turn-retrieval",
        trace_id="trace-retrieval",
    )
    collector = TraceCollector(request, enabled=True)
    collector.record_tool_step(
        iteration=1,
        tool_call=ToolCallRequest(
            id="knowledge-1",
            name="search_knowledge",
            arguments={
                "query": "my child",
                "entity_type": "person",
                "predicates": ["healthcare.pediatrician"],
            },
        ),
        duration_ms=12.345,
        result='{"status":"ok","entities":[{}],"properties":[],"relations":[{}],"search_results":[{}]}',
    )
    collector.record_tool_step(
        iteration=2,
        tool_call=ToolCallRequest(
            id="memory-1",
            name="search_memory",
            arguments={"query": "last doctor visit"},
        ),
        duration_ms=8.765,
        result="Found 2 memories:\n\n[1] doctor visit\n[2] follow-up",
    )
    collector.record_final_event(
        RuntimeEvent(
            event_type="assistant.final",
            channel="cli",
            chat_id="direct",
            content="Your child sees the recorded pediatrician.",
        )
    )
    trace = collector.build()

    assert trace is not None
    assert trace.retrieval == [
        {
            "iteration": 1,
            "tool_call_id": "knowledge-1",
            "tool_name": "search_knowledge",
            "store": "knowledge",
            "duration_ms": 12.35,
            "ok": True,
            "query": "my child",
            "entity_type": "person",
            "predicates": ["healthcare.pediatrician"],
            "status": "ok",
            "entity_count": 1,
            "property_count": 0,
            "relation_count": 1,
            "hit_count": 1,
        },
        {
            "iteration": 2,
            "tool_call_id": "memory-1",
            "tool_name": "search_memory",
            "store": "memory",
            "duration_ms": 8.77,
            "ok": True,
            "query": "last doctor visit",
            "status": "ok",
            "hit_count": 2,
        },
    ]
    assert trace.retrieval_summary == {
        "attempt_count": 2,
        "answer_after_retrieval": True,
    }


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
        metadata={"debug_mode": True},
    )

    await runner._dispatch(msg, runner._resolve_session(msg))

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
        debug_mode=False,
    )

    collector = TraceManager().start(request)

    assert collector.enabled is False
    assert request.trace_id is None
    assert request.turn_id is None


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
        debug_mode=True,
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

    trace_id = request.trace_id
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
        debug_mode=False,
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

    persisted = list((tmp_path / "debug" / "turn_traces").rglob("*.json"))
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
    context_assembler = DefaultContextAssembler(workspace)
    memory_backend = _FakeMemoryBackend()
    planner = _FakeMemoryRetrievalPlanner(MemoryRetrievalPlan())
    request = RuntimeRequest(
        session_key="cli:direct",
        channel="cli",
        sender_id="user",
        chat_id="direct",
        message_id=create_message_uuid(),
        content="hello",
        timestamp=datetime.now(timezone.utc),
        debug_mode=True,
        turn_id="turn-2",
        trace_id="trace-2",
    )
    collector = TraceCollector(request, enabled=True)
    loop = AgentLoop(
        provider=provider,
        llm_options=LLMOptions(model="test-model"),
        max_iterations=40,
        context_assembler=context_assembler,
        query_preflight_pipeline=QueryPreflightPipeline(
            memory_retrieval_planner=planner,
            memory_backend=memory_backend,
            reference_search_planner=DefaultReferenceSearchPlanner(),
            reference_searcher=DefaultReferenceSearcher(),
            context_assembler=context_assembler,
            memory_window=100,
        ),
        tools=tools,
        turn_persistence_pipeline=TurnPersistencePipeline(
            memory_backend=memory_backend,
        ),
    )

    result = await loop._run_agent_loop(
        [
            RuntimeMessage(role="system", content="sys"),
            RuntimeMessage(role="user", message_id=request.message_id, content="hello"),
        ],
        trace_collector=collector,
    )
    trace = collector.build()

    assert result.final_content == "done"
    assert result.tools_used == ["echo"]
    assert len(result.runtime_messages) >= 4
    assert [message.role for message in result.turn_messages] == [
        "assistant",
        "tool",
        "assistant",
    ]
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


@pytest.mark.asyncio
async def test_agent_loop_records_prompt_budget_on_each_provider_call(
    tmp_path: Path,
) -> None:
    from nanobot.agent.loop import AgentLoop
    from nanobot.core.prompt_budget import profile_assembly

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
                usage={
                    "prompt_tokens": 200,
                    "completion_tokens": 10,
                    "total_tokens": 210,
                },
            ),
            LLMResponse(
                content="done",
                finish_reason="stop",
                usage={"input_tokens": 260, "output_tokens": 12},
            ),
        ]
    )
    tools = ToolRegistry()
    tools.register(_EchoTool())
    context_assembler = DefaultContextAssembler(workspace)
    memory_backend = _FakeMemoryBackend()
    planner = _FakeMemoryRetrievalPlanner(MemoryRetrievalPlan())
    request = RuntimeRequest(
        session_key="cli:direct",
        channel="cli",
        sender_id="user",
        chat_id="direct",
        message_id=create_message_uuid(),
        content="hello",
        timestamp=datetime.now(timezone.utc),
        debug_mode=True,
        turn_id="turn-3",
        trace_id="trace-3",
    )
    collector = TraceCollector(request, enabled=True)
    loop = AgentLoop(
        provider=provider,
        llm_options=LLMOptions(model="test-model"),
        max_iterations=40,
        context_assembler=context_assembler,
        query_preflight_pipeline=QueryPreflightPipeline(
            memory_retrieval_planner=planner,
            memory_backend=memory_backend,
            reference_search_planner=DefaultReferenceSearchPlanner(),
            reference_searcher=DefaultReferenceSearcher(),
            context_assembler=context_assembler,
            memory_window=100,
        ),
        tools=tools,
        turn_persistence_pipeline=TurnPersistencePipeline(
            memory_backend=memory_backend,
        ),
    )

    base = profile_assembly([("system.base", "You are nanobot.")], [], "ctx", "hello")
    await loop._run_agent_loop(
        [
            RuntimeMessage(role="system", content="sys"),
            RuntimeMessage(role="user", message_id=request.message_id, content="hello"),
        ],
        trace_collector=collector,
        base_profile=base,
    )
    trace = collector.build()

    assert len(trace.provider_calls) == 2
    first_budget = trace.provider_calls[0]["prompt_budget"]
    first_names = {c["name"] for c in first_budget["components"]}
    second_budget = trace.provider_calls[1]["prompt_budget"]
    second_names = {c["name"] for c in second_budget["components"]}

    assert "system.base" in first_names
    assert "current.tool_calls" not in first_names
    assert "current.tool_results" not in first_names

    assert "current.tool_calls" in second_names
    assert "current.tool_results" in second_names
    assert (
        second_budget["estimated_prompt_tokens"]
        > first_budget["estimated_prompt_tokens"]
    )
    assert second_budget["provider_prompt_tokens"] == 260
    tool_result = next(
        c for c in second_budget["components"] if c["name"] == "current.tool_results"
    )
    assert tool_result["chars"] > 0

    names = first_names
    assert "system.base" in names
    # Tool schemas are added at the provider-call site, not by the assembler.
    assert "tool_schemas" in names
    assert (
        next(c for c in first_budget["components"] if c["name"] == "tool_schemas")[
            "estimated_tokens"
        ]
        > 0
    )
    assert first_budget["provider_prompt_tokens"] == 200
    assert first_budget["unattributed_tokens"] is not None

    # The payload stores only the tool steps appended this turn; the assembled
    # prefix lives once under assembled_context, not repeated per call.
    first_payload = trace.provider_calls[0]["provider_payload"]
    second_payload = trace.provider_calls[1]["provider_payload"]
    assert first_payload["new_message_count"] == 0
    assert first_payload["new_messages"] == []
    assert [message["role"] for message in second_payload["new_messages"]] == [
        "assistant",
        "tool",
    ]
    assert (
        second_payload["new_messages"][0]["tool_calls"][0]["function"]["name"] == "echo"
    )
    assert second_payload["new_messages"][1]["content"] == "echo:hello"
