from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from nanobot.agent import PreparedQueryTurn, QueryPreflightPipeline
from nanobot.agent.context import DefaultContextAssembler
from nanobot.agent.loop import AgentLoop
from nanobot.agent.memory_coordinator import MemoryCoordinator
from nanobot.agent.tools.registry import ToolRegistry
from nanobot.agent.turn_persistence import TurnPersistencePipeline
from nanobot.core.contracts import (
    LLMOptions,
    MemoryItem,
    MemoryRetrievalPlan,
    ReferenceSearchPlan,
    ReferenceSnippet,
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

    async def ingest_turn(self, **kwargs) -> None:
        del kwargs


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
    memory_coordinator = MemoryCoordinator(
        memory_backend=memory_backend,
        provider=provider,
        model="test-model",
        memory_window=100,
    )
    return AgentLoop(
        provider=provider,
        llm_options=LLMOptions(model="test-model"),
        max_iterations=40,
        context_assembler=context_assembler,
        query_preflight_pipeline=query_preflight_pipeline,
        tools=ToolRegistry(),
        memory_coordinator=memory_coordinator,
        turn_persistence_pipeline=TurnPersistencePipeline(
            memory_coordinator=memory_coordinator,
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
    session = Session(key="cli:direct")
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
        session=session,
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
    assert prepared.metadata["stages"] == [
        "session_snapshot",
        "query_sketch",
        "memory_retrieval_planning",
        "external_memory_fetch",
        "reference_search_planning",
        "reference_plan_enrichment",
        "reference_search",
        "context_assembly",
    ]
    assert prepared.metadata["query_sketch"]["reasoning_hint"] == "FAST_OK"
    assert prepared.metadata["memory_retrieval_plan_mode"] == "l2_l3"
    assert prepared.metadata["external_memory_count"] == 1
    assert prepared.metadata["reference_search_level"] == "soft"
    assert prepared.metadata["reference_search_knowledge_scope"] == "internal"
    assert prepared.metadata["reference_snippet_count"] == 1
    assert prepared.metadata["reference_plan_enriched"] is True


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
            session=session,
            session_key="cli:direct",
            history=[],
            query_sketch=None,
            memory_retrieval_plan=MemoryRetrievalPlan(),
            external_memory=[],
            reference_search_plan=ReferenceSearchPlan(),
            reference_snippets=[],
            runtime_messages=[RuntimeMessage(role="user", content="hello")],
            metadata={"stages": ["injected"]},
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
    assert pipeline.calls[0]["session"] is session
    assert pipeline.calls[0]["request"].session_key == "cli:direct"
    assert pipeline.calls[0]["request"].content == "hello"
    assert isinstance(pipeline.calls[0]["request"].message_id, str)
