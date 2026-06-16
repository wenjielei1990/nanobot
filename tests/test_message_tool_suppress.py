"""Test message tool suppress logic for final replies."""

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from nanobot.agent.context import DefaultContextAssembler
from nanobot.agent.context_vars import ctx_channel, ctx_chat_id, ctx_msg_sent_in_turn
from nanobot.agent.loop import AgentLoop
from nanobot.agent.memory import FileMemoryBackend
from nanobot.agent.memory_coordinator import MemoryCoordinator
from nanobot.agent.memory_planner import DefaultMemoryRetrievalPlanner
from nanobot.agent.query_preflight import QueryPreflightPipeline
from nanobot.agent.reference_search import (
    DefaultReferenceSearcher,
    DefaultReferenceSearchPlanner,
)
from nanobot.agent.tools.factory import build_default_tools
from nanobot.agent.tools.message import MessageTool
from nanobot.agent.turn_persistence import TurnPersistencePipeline
from nanobot.bus.events import InboundMessage, OutboundMessage
from nanobot.bus.queue import MessageBus
from nanobot.core.contracts import LLMOptions
from nanobot.core.runtime_request import RuntimeRequest
from nanobot.providers.base import LLMResponse, ToolCallRequest
from nanobot.session.jsonl_session_store import JsonlSessionStore
from nanobot.session.jsonl_transcript_store import JsonlTranscriptStore


def _make_loop(tmp_path: Path):
    bus = MessageBus()
    provider = MagicMock()
    provider.get_default_model.return_value = "test-model"
    provider.chat_with_retry = AsyncMock()
    tools = build_default_tools(workspace=tmp_path, bus=bus)
    llm_options = LLMOptions(model="test-model")
    context_assembler = DefaultContextAssembler(tmp_path)
    session_store = JsonlSessionStore(tmp_path)
    transcript_store = JsonlTranscriptStore(tmp_path)
    memory_backend = FileMemoryBackend(tmp_path)
    memory_retrieval_planner = DefaultMemoryRetrievalPlanner()
    query_preflight_pipeline = QueryPreflightPipeline(
        session_store=session_store,
        memory_retrieval_planner=memory_retrieval_planner,
        memory_backend=memory_backend,
        reference_search_planner=DefaultReferenceSearchPlanner(),
        reference_searcher=DefaultReferenceSearcher(),
        context_assembler=context_assembler,
        memory_window=10,
    )
    memory_coordinator = MemoryCoordinator(
        session_store=session_store,
        memory_backend=memory_backend,
        provider=provider,
        model=llm_options.model,
        memory_window=10,
    )
    loop = AgentLoop(
        provider=provider,
        llm_options=llm_options,
        max_iterations=40,
        context_assembler=context_assembler,
        query_preflight_pipeline=query_preflight_pipeline,
        tools=tools,
        memory_coordinator=memory_coordinator,
        turn_persistence_pipeline=TurnPersistencePipeline(
            session_store=session_store,
            transcript_store=transcript_store,
            memory_coordinator=memory_coordinator,
        ),
    )
    return loop, session_store


class TestMessageToolSuppressLogic:
    """Final reply suppressed only when message tool sends to the same target."""

    @pytest.mark.asyncio
    async def test_suppress_when_sent_to_same_target(self, tmp_path: Path) -> None:
        loop, session_store = _make_loop(tmp_path)
        # Set ContextVar so MessageTool knows the routing context
        ctx_channel.set("feishu")
        ctx_chat_id.set("chat123")
        ctx_msg_sent_in_turn.set(False)

        tool_call = ToolCallRequest(
            id="call1",
            name="message",
            arguments={"content": "Hello", "channel": "feishu", "chat_id": "chat123"},
        )
        calls = iter(
            [
                LLMResponse(content="", tool_calls=[tool_call]),
                LLMResponse(content="Done", tool_calls=[]),
            ]
        )
        loop.provider.chat_with_retry = AsyncMock(
            side_effect=lambda *a, **kw: next(calls)
        )
        loop.tools.get_definitions = MagicMock(return_value=[])

        sent: list[OutboundMessage] = []
        mt = loop.tools.get("message")
        if isinstance(mt, MessageTool):
            mt.set_send_callback(AsyncMock(side_effect=lambda m: sent.append(m)))

        msg = InboundMessage(
            channel="feishu", sender_id="user1", chat_id="chat123", content="Send"
        )
        request = RuntimeRequest.from_inbound(msg)
        result = await loop._process_message(
            request,
            session_store.get_or_create(request.session_key),
        )

        assert len(sent) == 1
        assert result is None  # suppressed

    @pytest.mark.asyncio
    async def test_not_suppress_when_sent_to_different_target(
        self, tmp_path: Path
    ) -> None:
        loop, session_store = _make_loop(tmp_path)
        # Set ContextVar — message will be sent to a different target
        ctx_channel.set("feishu")
        ctx_chat_id.set("chat123")
        ctx_msg_sent_in_turn.set(False)

        tool_call = ToolCallRequest(
            id="call1",
            name="message",
            arguments={
                "content": "Email content",
                "channel": "email",
                "chat_id": "user@example.com",
            },
        )
        calls = iter(
            [
                LLMResponse(content="", tool_calls=[tool_call]),
                LLMResponse(content="I've sent the email.", tool_calls=[]),
            ]
        )
        loop.provider.chat_with_retry = AsyncMock(
            side_effect=lambda *a, **kw: next(calls)
        )
        loop.tools.get_definitions = MagicMock(return_value=[])

        sent: list[OutboundMessage] = []
        mt = loop.tools.get("message")
        if isinstance(mt, MessageTool):
            mt.set_send_callback(AsyncMock(side_effect=lambda m: sent.append(m)))

        msg = InboundMessage(
            channel="feishu", sender_id="user1", chat_id="chat123", content="Send email"
        )
        request = RuntimeRequest.from_inbound(msg)
        result = await loop._process_message(
            request,
            session_store.get_or_create(request.session_key),
        )

        assert len(sent) == 1
        assert sent[0].channel == "email"
        assert result is not None  # not suppressed
        assert result.channel == "feishu"

    @pytest.mark.asyncio
    async def test_not_suppress_when_no_message_tool_used(self, tmp_path: Path) -> None:
        loop, session_store = _make_loop(tmp_path)
        ctx_msg_sent_in_turn.set(False)

        loop.provider.chat_with_retry = AsyncMock(
            return_value=LLMResponse(content="Hello!", tool_calls=[])
        )
        loop.tools.get_definitions = MagicMock(return_value=[])

        msg = InboundMessage(
            channel="feishu", sender_id="user1", chat_id="chat123", content="Hi"
        )
        request = RuntimeRequest.from_inbound(msg)
        result = await loop._process_message(
            request,
            session_store.get_or_create(request.session_key),
        )

        assert result is not None
        assert "Hello" in result.content


class TestMessageToolTurnTracking:
    def test_sent_in_turn_uses_contextvar(self) -> None:
        """ctx_msg_sent_in_turn tracks whether message tool sent to same target."""
        ctx_msg_sent_in_turn.set(False)
        assert not ctx_msg_sent_in_turn.get()
        ctx_msg_sent_in_turn.set(True)
        assert ctx_msg_sent_in_turn.get()

    def test_reset_via_contextvar(self) -> None:
        """Resetting ctx_msg_sent_in_turn works like start_turn() used to."""
        ctx_msg_sent_in_turn.set(True)
        ctx_msg_sent_in_turn.set(False)
        assert not ctx_msg_sent_in_turn.get()
