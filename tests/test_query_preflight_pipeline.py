from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from nanobot.agent import PreparedQueryTurn, QueryPreflightPipeline
from nanobot.agent.context import DefaultContextAssembler
from nanobot.agent.loop import AgentLoop
from nanobot.agent.query_preflight import PreflightTrace
from nanobot.agent.reference_search import DefaultReferenceSearchPlanner
from nanobot.agent.tools.registry import ToolRegistry
from nanobot.agent.turn_persistence import TurnPersistencePipeline
from nanobot.core.contracts import (
    LLMOptions,
    MemoryItem,
    MemoryRetrievalPlan,
    ReferenceSearchPlan,
    ReferenceSnippet,
    TurnIngestStats,
)
from nanobot.core.runtime_messages import RuntimeMessage
from nanobot.core.runtime_request import RuntimeRequest
from nanobot.providers.base import LLMResponse
from nanobot.session.session import Session


class _FakeMemoryBackend:
    def __init__(
        self,
        items: list[MemoryItem] | None = None,
        history: list[dict] | None = None,
    ) -> None:
        self.items = items or []
        self.history = history
        self.calls: list[dict] = []

    def get_turn_history(self, *, session_key: str, max_messages: int):
        return self.history

    def get_context_memory(self, **kwargs):
        self.calls.append(kwargs)
        return list(self.items)

    def ingest_turn(self, **kwargs) -> TurnIngestStats:
        del kwargs
        return TurnIngestStats(0, 0, 0, False)


class _FakeMemoryRetrievalPlanner:
    def __init__(self, plan: MemoryRetrievalPlan) -> None:
        self.plan_result = plan
        self.calls: list[dict] = []

    def plan(self, **kwargs) -> MemoryRetrievalPlan:
        self.calls.append(kwargs)
        return self.plan_result


class _FakeReferenceSearchPlanner:
    def __init__(self, plan: ReferenceSearchPlan) -> None:
        self.plan_result = plan
        self.calls: list[dict] = []

    def plan(self, **kwargs) -> ReferenceSearchPlan:
        self.calls.append(kwargs)
        return self.plan_result


class _FakeReferenceSearcher:
    def __init__(self, snippets: list[ReferenceSnippet] | None = None) -> None:
        self.snippets = snippets or []
        self.calls: list[dict] = []

    def search(self, **kwargs) -> list[ReferenceSnippet]:
        self.calls.append(kwargs)
        return list(self.snippets)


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


def _make_loop(
    *,
    workspace: Path,
    provider,
    query_preflight_pipeline,
) -> AgentLoop:
    context_assembler = DefaultContextAssembler(workspace)
    memory_backend = _FakeMemoryBackend()
    return AgentLoop(
        provider=provider,
        llm_options=LLMOptions(model="test-model"),
        max_iterations=40,
        context_assembler=context_assembler,
        query_preflight_pipeline=query_preflight_pipeline,
        tools=ToolRegistry(),
        turn_persistence_pipeline=TurnPersistencePipeline(
            memory_backend=memory_backend,
        ),
    )


def test_query_preflight_pipeline_prepares_runtime_turn(tmp_path: Path) -> None:
    workspace = _make_workspace(tmp_path)
    prior_history = [
        {
            "role": "assistant",
            "content": "previous reply",
            "timestamp": "2026-04-02T10:00:00",
        }
    ]
    planner = _FakeMemoryRetrievalPlanner(MemoryRetrievalPlan(mode="l2_l3", top_k=3))
    reference_planner = _FakeReferenceSearchPlanner(
        ReferenceSearchPlan(
            level="soft",
            source_types=["transcript"],
            query_text="hello",
            query_mode="fact",
            reason="test",
        )
    )
    reference_searcher = _FakeReferenceSearcher(
        [
            ReferenceSnippet(
                text="hello from transcript",
                source_type="transcript",
                source_ref="cli:direct#entry-1",
            )
        ]
    )
    backend = _FakeMemoryBackend(
        items=[MemoryItem(text="## Long-term Memory\nremember this")],
        history=prior_history,
    )
    pipeline = QueryPreflightPipeline(
        memory_retrieval_planner=planner,
        memory_backend=backend,
        reference_search_planner=reference_planner,
        reference_searcher=reference_searcher,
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
        timestamp=datetime.now(timezone.utc),
    )

    prepared = pipeline.prepare(
        request=request,
    )

    assert prepared.history == prior_history
    assert prepared.query_sketch is not None
    assert prepared.query_sketch.reasoning_hint == "FAST_OK"
    assert prepared.memory_retrieval_plan is planner.plan_result
    assert prepared.external_memory == backend.items
    assert prepared.reference_search_plan is not reference_planner.plan_result
    assert prepared.reference_search_plan.level == reference_planner.plan_result.level
    assert prepared.reference_snippets == reference_searcher.snippets
    assert prepared.runtime_messages[0].role == "system"
    assert prepared.runtime_messages[-1].role == "user"
    assert isinstance(prepared.runtime_messages[-1].message_id, str)
    assert "# Abstract Memory" in prepared.runtime_messages[0].content
    assert "# Reference" in prepared.runtime_messages[0].content
    assert prepared.trace.stages == [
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
    assert prepared.trace.query_sketch["reasoning_hint"] == "FAST_OK"
    assert prepared.trace.memory_retrieval_plan_mode == "l2_l3"
    assert prepared.trace.external_memory_count == 1
    assert prepared.trace.reference_search_level == "soft"
    assert prepared.trace.reference_search_knowledge_scope == "internal"
    assert prepared.trace.reference_snippet_count == 1
    assert prepared.trace.reference_plan_enriched is True


def test_query_preflight_projects_history_only_for_context_assembly(
    tmp_path: Path,
) -> None:
    workspace = _make_workspace(tmp_path)
    raw_history = [
        {"role": "user", "content": "weather?"},
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": "call-1",
                    "type": "function",
                    "function": {
                        "name": "read_skill",
                        "arguments": json.dumps({"name": "weather"}),
                    },
                }
            ],
        },
        {
            "role": "tool",
            "content": "Skill: weather\n\n# Weather\n\n--units metric|imperial\n",
            "tool_call_id": "call-1",
            "name": "read_skill",
        },
        {"role": "assistant", "content": "I checked the weather."},
    ]
    planner = _FakeMemoryRetrievalPlanner(MemoryRetrievalPlan(mode="l2_only", top_k=3))
    reference_planner = _FakeReferenceSearchPlanner(ReferenceSearchPlan(level="none"))
    backend = _FakeMemoryBackend(history=raw_history)
    pipeline = QueryPreflightPipeline(
        memory_retrieval_planner=planner,
        memory_backend=backend,
        reference_search_planner=reference_planner,
        reference_searcher=_FakeReferenceSearcher(),
        context_assembler=DefaultContextAssembler(workspace),
        memory_window=20,
        memory_search="always",
    )
    request = RuntimeRequest(
        session_key="cli:direct",
        channel="cli",
        sender_id="user",
        chat_id="direct",
        message_id="",
        content="again?",
        timestamp=datetime.now(timezone.utc),
    )

    prepared = pipeline.prepare(request=request)

    assert prepared.history == raw_history
    assert planner.calls[0]["l1_history"] == raw_history
    assert reference_planner.calls[0]["l1_history"] == raw_history

    prompt_history = prepared.runtime_messages[1:-1]
    assert [message.role for message in prompt_history] == ["user", "assistant"]
    prompt_text = "\n".join(str(message.content) for message in prompt_history)
    assert "read_skill(weather) succeeded" in prompt_text
    assert "SKILL.md content omitted" in prompt_text
    assert "--units metric|imperial" not in prompt_text
    assert all(not message.tool_calls for message in prompt_history)
    assert all(message.role != "tool" for message in prompt_history)


def test_query_preflight_pipeline_filters_low_score_memory(tmp_path: Path) -> None:
    workspace = _make_workspace(tmp_path)
    planner = _FakeMemoryRetrievalPlanner(MemoryRetrievalPlan(mode="l2_only", top_k=3))
    low_score = MemoryItem(text="old weather", score=0.015)
    high_score = MemoryItem(text="strong preference", score=0.2)
    unscored = MemoryItem(text="legacy memory", score=None)
    backend = _FakeMemoryBackend(items=[low_score, high_score, unscored])
    pipeline = QueryPreflightPipeline(
        memory_retrieval_planner=planner,
        memory_backend=backend,
        reference_search_planner=DefaultReferenceSearchPlanner(),
        reference_searcher=_FakeReferenceSearcher(),
        context_assembler=DefaultContextAssembler(workspace),
        memory_window=20,
        memory_min_score=0.05,
    )
    request = RuntimeRequest(
        session_key="cli:direct",
        channel="cli",
        sender_id="user",
        chat_id="direct",
        message_id="",
        content="hello",
        timestamp=datetime.now(timezone.utc),
    )

    prepared = pipeline.prepare(request=request)

    assert prepared.external_memory == [high_score, unscored]
    assert "old weather" not in prepared.runtime_messages[0].content
    assert "strong preference" in prepared.runtime_messages[0].content
    assert "legacy memory" in prepared.runtime_messages[0].content
    assert prepared.trace.memory_min_score == 0.05
    assert prepared.trace.external_memory_count_before_filter == 3
    assert prepared.trace.external_memory_filtered_count == 1
    assert prepared.trace.external_memory_count == 2


def test_query_preflight_pipeline_auto_skips_memory_for_voice_turn(
    tmp_path: Path,
) -> None:
    workspace = _make_workspace(tmp_path)
    planner = _FakeMemoryRetrievalPlanner(MemoryRetrievalPlan(mode="l2_l3", top_k=3))
    backend = _FakeMemoryBackend(items=[MemoryItem(text="should not be injected")])
    pipeline = QueryPreflightPipeline(
        memory_retrieval_planner=planner,
        memory_backend=backend,
        reference_search_planner=DefaultReferenceSearchPlanner(),
        reference_searcher=_FakeReferenceSearcher(),
        context_assembler=DefaultContextAssembler(workspace),
        memory_window=20,
        memory_search="auto",
    )
    request = RuntimeRequest(
        session_key="voice:main",
        channel="voice",
        sender_id="user",
        chat_id="main",
        message_id="",
        content="现在几点钟？",
        timestamp=datetime.now(timezone.utc),
        client_input_mode="voice",
        client_output_mode="audio",
    )

    prepared = pipeline.prepare(request=request)

    assert planner.calls == []
    assert backend.calls == []
    assert prepared.memory_retrieval_plan is None
    assert prepared.external_memory == []
    assert "# Abstract Memory" not in prepared.runtime_messages[0].content
    assert prepared.trace.memory_search_mode == "auto"
    assert prepared.trace.memory_search_skipped_reason == "voice_auto_skip"
    assert prepared.trace.external_memory_count == 0
    assert prepared.trace.stages == [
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


def test_query_preflight_pipeline_auto_skips_memory_for_current_weather(
    tmp_path: Path,
) -> None:
    workspace = _make_workspace(tmp_path)
    planner = _FakeMemoryRetrievalPlanner(MemoryRetrievalPlan(mode="l2_l3", top_k=3))
    backend = _FakeMemoryBackend(items=[MemoryItem(text="old weather should not load")])
    pipeline = QueryPreflightPipeline(
        memory_retrieval_planner=planner,
        memory_backend=backend,
        reference_search_planner=DefaultReferenceSearchPlanner(),
        reference_searcher=_FakeReferenceSearcher(),
        context_assembler=DefaultContextAssembler(workspace),
        memory_window=20,
        memory_search="auto",
    )
    request = RuntimeRequest(
        session_key="web:main",
        channel="ws",
        sender_id="user",
        chat_id="main",
        message_id="",
        content="天气怎么样？",
        timestamp=datetime.now(timezone.utc),
    )

    prepared = pipeline.prepare(request=request)

    assert planner.calls == []
    assert backend.calls == []
    assert prepared.query_sketch is not None
    assert prepared.query_sketch.knowledge_scope == "external"
    assert prepared.query_sketch.view_hint == "current"
    assert prepared.query_sketch.external_fact_kind == "weather"
    assert prepared.memory_retrieval_plan is None
    assert prepared.external_memory == []
    assert "old weather should not load" not in prepared.runtime_messages[0].content
    assert prepared.trace.memory_search_mode == "auto"
    assert prepared.trace.memory_search_skipped_reason == "external_current_fact"
    assert prepared.trace.external_memory_count == 0


def test_query_preflight_pipeline_always_runs_memory_for_current_weather(
    tmp_path: Path,
) -> None:
    workspace = _make_workspace(tmp_path)
    planner = _FakeMemoryRetrievalPlanner(MemoryRetrievalPlan(mode="l2_l3", top_k=3))
    backend = _FakeMemoryBackend(items=[MemoryItem(text="weather preference")])
    pipeline = QueryPreflightPipeline(
        memory_retrieval_planner=planner,
        memory_backend=backend,
        reference_search_planner=DefaultReferenceSearchPlanner(),
        reference_searcher=_FakeReferenceSearcher(),
        context_assembler=DefaultContextAssembler(workspace),
        memory_window=20,
        memory_search="always",
    )
    request = RuntimeRequest(
        session_key="web:main",
        channel="ws",
        sender_id="user",
        chat_id="main",
        message_id="",
        content="天气怎么样？",
        timestamp=datetime.now(timezone.utc),
    )

    prepared = pipeline.prepare(request=request)

    assert len(planner.calls) == 1
    assert len(backend.calls) == 1
    assert prepared.external_memory == backend.items
    assert "weather preference" in prepared.runtime_messages[0].content
    assert prepared.trace.memory_search_mode == "always"
    assert prepared.trace.memory_search_skipped_reason is None


def test_query_preflight_pipeline_always_runs_memory_for_voice_turn(
    tmp_path: Path,
) -> None:
    workspace = _make_workspace(tmp_path)
    planner = _FakeMemoryRetrievalPlanner(MemoryRetrievalPlan(mode="l2_l3", top_k=3))
    backend = _FakeMemoryBackend(items=[MemoryItem(text="remember this")])
    pipeline = QueryPreflightPipeline(
        memory_retrieval_planner=planner,
        memory_backend=backend,
        reference_search_planner=DefaultReferenceSearchPlanner(),
        reference_searcher=_FakeReferenceSearcher(),
        context_assembler=DefaultContextAssembler(workspace),
        memory_window=20,
        memory_search="always",
    )
    request = RuntimeRequest(
        session_key="voice:main",
        channel="voice",
        sender_id="user",
        chat_id="main",
        message_id="",
        content="上次那个餐厅叫什么？",
        timestamp=datetime.now(timezone.utc),
        client_input_mode="voice",
        client_output_mode="audio",
    )

    prepared = pipeline.prepare(request=request)

    assert len(planner.calls) == 1
    assert len(backend.calls) == 1
    assert prepared.memory_retrieval_plan is planner.plan_result
    assert prepared.external_memory == backend.items
    assert "# Abstract Memory" in prepared.runtime_messages[0].content
    assert prepared.trace.memory_search_mode == "always"
    assert prepared.trace.memory_search_skipped_reason is None


@pytest.mark.asyncio
async def test_agent_loop_uses_injected_query_preflight_pipeline(
    tmp_path: Path,
) -> None:
    workspace = _make_workspace(tmp_path)
    provider = MagicMock()
    provider.get_default_model.return_value = "test-model"
    provider.chat_with_retry = AsyncMock(
        return_value=LLMResponse(content="done", tool_calls=[])
    )
    session = Session(key="cli:direct")
    pipeline = _FakeQueryPreflightPipeline(
        PreparedQueryTurn(
            session_key="cli:direct",
            history=[],
            query_sketch=None,
            memory_retrieval_plan=MemoryRetrievalPlan(),
            external_memory=[],
            reference_search_plan=ReferenceSearchPlan(),
            reference_snippets=[],
            runtime_messages=[RuntimeMessage(role="user", content="hello")],
            trace=PreflightTrace(stages=["injected"]),
        )
    )

    loop = _make_loop(
        workspace=workspace,
        provider=provider,
        query_preflight_pipeline=pipeline,
    )

    request = RuntimeRequest(
        session_key="cli:direct",
        channel="cli",
        sender_id="user",
        chat_id="direct",
        message_id="",
        content="hello",
        timestamp=datetime.now(timezone.utc),
    )
    response = await loop._process_message(request, session)

    assert response is not None
    assert response.content == "done"
    assert len(pipeline.calls) == 1
    assert pipeline.calls[0]["request"].session_key == "cli:direct"
    assert pipeline.calls[0]["request"].content == "hello"
    assert isinstance(pipeline.calls[0]["request"].message_id, str)


def _weather_request(content: str) -> RuntimeRequest:
    return RuntimeRequest(
        session_key="cli:direct",
        channel="cli",
        sender_id="user",
        chat_id="direct",
        message_id="",
        content=content,
        timestamp=datetime.now(timezone.utc),
    )


def test_preflight_injects_knowledge_for_weather_turn(tmp_path: Path) -> None:
    from nanobot.knowledge.models import Entity
    from nanobot.knowledge.provider import KnowledgeContextProvider
    from nanobot.knowledge.store import KnowledgeStore
    from nanobot.knowledge.writer import KnowledgeWriter

    workspace = _make_workspace(tmp_path)
    store = KnowledgeStore(tmp_path / "knowledge.db")
    writer = KnowledgeWriter(store)
    # A cli/user request resolves to request_user_id "cli:user".
    home = store.upsert_entity(
        Entity(id="", entity_type="place", canonical_name="Home", aliases=["home"])
    )
    writer.write_item(
        subject=home.id,
        key="address.city",
        value="Example City",
        request_user_id="cli:user",
    )
    writer.write_item(
        subject="self",
        key="preferences.temperature_unit",
        value="fahrenheit",
        request_user_id="cli:user",
    )

    pipeline = QueryPreflightPipeline(
        memory_retrieval_planner=_FakeMemoryRetrievalPlanner(
            MemoryRetrievalPlan(mode="l2_only", top_k=3)
        ),
        memory_backend=_FakeMemoryBackend(),
        reference_search_planner=DefaultReferenceSearchPlanner(),
        reference_searcher=_FakeReferenceSearcher(),
        context_assembler=DefaultContextAssembler(workspace),
        memory_window=20,
        knowledge_provider=KnowledgeContextProvider(store),
    )

    system = (
        pipeline.prepare(request=_weather_request("今天天气怎么样?"))
        .runtime_messages[0]
        .content
    )
    assert "Home city: Example City" in system
    assert "Preferred temperature unit: fahrenheit" in system

    # A non-weather turn injects nothing.
    other = (
        pipeline.prepare(request=_weather_request("帮我写封邮件"))
        .runtime_messages[0]
        .content
    )
    assert "Home city" not in other
