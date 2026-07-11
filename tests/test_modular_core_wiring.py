from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from nanobot.agent.context import DefaultContextAssembler
from nanobot.agent.loop import AgentLoop
from nanobot.agent.memory_planner import DefaultMemoryRetrievalPlanner
from nanobot.agent.query_preflight import QueryPreflightPipeline
from nanobot.agent.reference_search import (
    DefaultReferenceSearcher,
    DefaultReferenceSearchPlanner,
)
from nanobot.agent.tools.registry import ToolRegistry
from nanobot.agent.turn_persistence import TurnPersistencePipeline
from nanobot.core.contracts import (
    LLMOptions,
    MemoryCapabilities,
    MemoryItem,
    MemoryRetrievalPlan,
    TurnIngestStats,
)
from nanobot.core.runtime_messages import RuntimeMessage
from nanobot.core.runtime_request import RuntimeRequest
from nanobot.providers.base import LLMResponse
from nanobot.session.session import Session


class FakeMemoryBackend:
    def __init__(self, items: list[MemoryItem] | None = None) -> None:
        self.items = items or []
        self.context_calls: list[dict] = []
        self.ingest_calls: list[dict] = []
        self.consolidate = AsyncMock(return_value=True)

    def capabilities(self) -> MemoryCapabilities:
        return MemoryCapabilities()

    def get_turn_history(self, *, session_key: str, max_messages: int):
        return None

    def get_context_memory(self, **kwargs):
        self.context_calls.append(kwargs)
        return list(self.items)

    def ingest_turn(self, **kwargs) -> TurnIngestStats:
        self.ingest_calls.append(kwargs)
        return TurnIngestStats(0, 0, 0, False)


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
    memory_backend=None,
    memory_retrieval_planner=None,
    context_assembler=None,
    query_preflight_pipeline=None,
    tools=None,
    memory_window: int = 100,
) -> AgentLoop:
    resolved_memory_backend = memory_backend or FakeMemoryBackend()
    resolved_memory_retrieval_planner = (
        memory_retrieval_planner or DefaultMemoryRetrievalPlanner()
    )
    resolved_context_assembler = context_assembler or DefaultContextAssembler(workspace)
    resolved_query_preflight_pipeline = (
        query_preflight_pipeline
        or QueryPreflightPipeline(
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
    return AgentLoop(
        provider=provider,
        llm_options=llm_options,
        max_iterations=40,
        context_assembler=resolved_context_assembler,
        query_preflight_pipeline=resolved_query_preflight_pipeline,
        tools=resolved_tools,
        turn_persistence_pipeline=TurnPersistencePipeline(
            memory_backend=resolved_memory_backend,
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
        memory_backend=memory_backend,
        memory_retrieval_planner=planner,
        context_assembler=DefaultContextAssembler(workspace),
    )

    request = _make_request("hello")
    response = await loop._process_message(
        request,
        Session(key=request.session_key),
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
    memory_backend = FakeMemoryBackend(
        [MemoryItem(text="## Long-term Memory\nfrom backend")]
    )
    memory_retrieval_plan = MemoryRetrievalPlan(
        mode="l2_l3", top_k=3, metadata={"source": "compat"}
    )

    loop = _make_loop(
        workspace=workspace,
        provider=provider,
        memory_backend=memory_backend,
        memory_retrieval_planner=DefaultMemoryRetrievalPlanner(memory_retrieval_plan),
        context_assembler=DefaultContextAssembler(workspace),
    )

    request = _make_request("hello")
    response = await loop._process_message(
        request,
        Session(key=request.session_key),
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
    memory_backend = FakeMemoryBackend()

    loop = _make_loop(
        workspace=workspace,
        provider=provider,
        memory_backend=memory_backend,
    )

    request = _make_request("hello")
    response = await loop._process_message(
        request,
        Session(key=request.session_key),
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
async def test_turn_persistence_is_independent_of_projected_history_length(
    tmp_path: Path,
) -> None:
    workspace = _make_workspace(tmp_path)
    provider = MagicMock()
    provider.get_default_model.return_value = "test-model"
    provider.chat_with_retry = AsyncMock(
        return_value=LLMResponse(content="current reply", tool_calls=[])
    )
    memory_backend = FakeMemoryBackend()
    memory_backend.get_turn_history = MagicMock(
        return_value=[
            {"role": "user", "content": "old calendar request"},
            {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "old-call",
                        "type": "function",
                        "function": {"name": "exec", "arguments": "{}"},
                    }
                ],
            },
            {
                "role": "tool",
                "name": "exec",
                "tool_call_id": "old-call",
                "content": "created",
            },
            {"role": "assistant", "content": "old calendar action completed"},
        ]
    )
    loop = _make_loop(
        workspace=workspace,
        provider=provider,
        memory_backend=memory_backend,
    )

    request = _make_request("current request")
    response = await loop._process_message(request, Session(key=request.session_key))

    assert response is not None
    assert response.content == "current reply"
    assert len(memory_backend.ingest_calls) == 1
    persisted = memory_backend.ingest_calls[0]["messages"]
    assert [message["role"] for message in persisted] == ["user", "assistant"]
    assert [message["content"] for message in persisted] == [
        "current request",
        "current reply",
    ]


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

    loop = _make_loop(workspace=workspace, provider=provider)

    result = await loop._run_agent_loop(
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

    assert result.runtime_messages[-1].content == "done"
    assert [message.content for message in result.turn_messages] == ["done"]
    sent_messages = provider.chat_with_retry.await_args.kwargs["messages"]
    assert sent_messages == [{"role": "user", "content": "hello"}]
    assert result.runtime_messages[0].message_id == "msg-user"


def test_agent_loop_exposes_modular_core_primary_fields(tmp_path: Path) -> None:
    workspace = _make_workspace(tmp_path)
    provider = MagicMock()
    provider.get_default_model.return_value = "test-model"
    provider.chat_with_retry = AsyncMock(
        return_value=LLMResponse(content="done", tool_calls=[])
    )

    loop = _make_loop(workspace=workspace, provider=provider)

    assert isinstance(loop.context_assembler, DefaultContextAssembler)
