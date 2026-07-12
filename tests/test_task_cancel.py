"""Tests for /stop task cancellation and dispatch."""

from __future__ import annotations

import asyncio
import tempfile
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from nanobot.agent.context import DefaultContextAssembler
from nanobot.agent.context_vars import ctx_channel, ctx_chat_id, ctx_message_id
from nanobot.agent.memory_planner import DefaultMemoryRetrievalPlanner
from nanobot.agent.query_preflight import QueryPreflightPipeline
from nanobot.agent.reference_search import (
    DefaultReferenceSearcher,
    DefaultReferenceSearchPlanner,
)
from nanobot.agent.tools.registry import ToolRegistry
from nanobot.agent.turn_persistence import TurnPersistencePipeline
from nanobot.core.contracts import TurnIngestStats
from nanobot.core.runtime_events import RuntimeEvent


class _FakeMemoryBackend:
    def get_turn_history(self, *, session_key, max_messages):
        return None

    def get_context_memory(self, **kwargs):
        return []

    def ingest_turn(self, **kwargs) -> TurnIngestStats:
        return TurnIngestStats(0, 0, 0, False)


def _make_runner(workspace: Path | None = None):
    """Create a minimal AgentRunner wrapping a mocked AgentLoop."""
    from nanobot.agent.loop import AgentLoop
    from nanobot.agent.runner import AgentRunner
    from nanobot.bus.queue import MessageBus
    from nanobot.core.contracts import LLMOptions

    bus = MessageBus()
    provider = MagicMock()
    provider.get_default_model.return_value = "test-model"
    ctx_workspace = workspace or Path(tempfile.mkdtemp(prefix="nanobot-runner-test-"))

    class _NoopSubagents:
        async def cancel_by_session(self, session_key: str) -> int:
            del session_key
            return 0

    llm_options = LLMOptions(model="test-model")
    context_assembler = DefaultContextAssembler(ctx_workspace)
    memory_backend = _FakeMemoryBackend()
    memory_retrieval_planner = DefaultMemoryRetrievalPlanner()
    query_preflight_pipeline = QueryPreflightPipeline(
        memory_retrieval_planner=memory_retrieval_planner,
        memory_backend=memory_backend,
        reference_search_planner=DefaultReferenceSearchPlanner(),
        reference_searcher=DefaultReferenceSearcher(),
        context_assembler=context_assembler,
        memory_window=100,
    )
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
        workspace=workspace,
    )
    return runner, bus


class TestHandleStop:
    def test_stop_stops_turn_persistence_pipeline(self):
        runner, bus = _make_runner()
        del bus
        runner._loop.turn_persistence_pipeline.stop = MagicMock()

        runner.stop()

        runner._loop.turn_persistence_pipeline.stop.assert_called_once_with()

    @pytest.mark.asyncio
    async def test_runner_stop_does_not_cancel_active_turn(self):
        runner, bus = _make_runner()
        del bus
        release = asyncio.Event()

        task = asyncio.create_task(release.wait())
        runner._active_tasks["test:c1"] = [task]

        runner.stop()
        await asyncio.sleep(0)

        assert task.done() is False
        release.set()
        await task

    @pytest.mark.asyncio
    async def test_stop_no_active_task(self):
        from nanobot.bus.events import InboundMessage

        runner, bus = _make_runner()
        msg = InboundMessage(
            channel="test", sender_id="u1", chat_id="c1", content="/stop"
        )
        await runner._dispatch(msg, runner._resolve_session(msg))
        out = await asyncio.wait_for(bus.consume_outbound(), timeout=1.0)
        assert "No active task" in out.content

    @pytest.mark.asyncio
    async def test_stop_cancels_active_task(self):
        from nanobot.bus.events import InboundMessage

        runner, bus = _make_runner()
        cancelled = asyncio.Event()

        async def slow_task():
            try:
                await asyncio.sleep(60)
            except asyncio.CancelledError:
                cancelled.set()
                raise

        task = asyncio.create_task(slow_task())
        await asyncio.sleep(0)
        runner._active_tasks["test:c1"] = [task]

        msg = InboundMessage(
            channel="test", sender_id="u1", chat_id="c1", content="/stop"
        )
        await runner._dispatch(msg, runner._resolve_session(msg))

        assert cancelled.is_set()
        out = await asyncio.wait_for(bus.consume_outbound(), timeout=1.0)
        assert "stopped" in out.content.lower()

    @pytest.mark.asyncio
    async def test_stop_cancels_multiple_tasks(self):
        from nanobot.bus.events import InboundMessage

        runner, bus = _make_runner()
        events = [asyncio.Event(), asyncio.Event()]

        async def slow(idx):
            try:
                await asyncio.sleep(60)
            except asyncio.CancelledError:
                events[idx].set()
                raise

        tasks = [asyncio.create_task(slow(i)) for i in range(2)]
        await asyncio.sleep(0)
        runner._active_tasks["test:c1"] = tasks

        msg = InboundMessage(
            channel="test", sender_id="u1", chat_id="c1", content="/stop"
        )
        await runner._dispatch(msg, runner._resolve_session(msg))

        assert all(e.is_set() for e in events)
        out = await asyncio.wait_for(bus.consume_outbound(), timeout=1.0)
        assert "2 task" in out.content

    @pytest.mark.asyncio
    async def test_stop_cancels_task_under_effective_shared_session(self):
        """A telegram source maps onto the shared session; /stop must cancel the
        task tracked under that effective session, not the source-scoped key,
        while the reply still routes back to the telegram channel."""
        from nanobot.bus.events import InboundMessage

        runner, bus = _make_runner()
        cancelled = asyncio.Event()

        async def slow_task():
            try:
                await asyncio.sleep(60)
            except asyncio.CancelledError:
                cancelled.set()
                raise

        task = asyncio.create_task(slow_task())
        await asyncio.sleep(0)
        # Telegram resolves to the shared default session, so the task lives
        # under "personal:main" — not "telegram:555".
        runner._active_tasks["personal:main"] = [task]

        msg = InboundMessage(
            channel="telegram", sender_id="u1", chat_id="555", content="/stop"
        )
        effective = runner._resolve_session(msg)
        assert effective == "personal:main"  # sanity: shared-default flip is live
        await runner._dispatch(msg, effective)

        assert cancelled.is_set()
        out = await asyncio.wait_for(bus.consume_outbound(), timeout=1.0)
        assert out.channel == "telegram"
        assert "stopped" in out.content.lower()

    @pytest.mark.asyncio
    async def test_close_waits_for_turn_persistence_pipeline(self):
        runner, bus = _make_runner()
        del bus
        runner._loop.turn_persistence_pipeline.close = AsyncMock()

        await runner.close()

        runner._loop.turn_persistence_pipeline.close.assert_awaited_once_with()

    @pytest.mark.asyncio
    async def test_close_waits_for_active_turn_before_closing_resources(self):
        runner, bus = _make_runner()
        del bus
        release = asyncio.Event()
        active_finished = asyncio.Event()

        async def active_turn():
            await release.wait()
            active_finished.set()

        task = asyncio.create_task(active_turn())
        runner._track_task("test:c1", task)
        runner._mcp_manager = MagicMock()

        async def close_mcp():
            assert active_finished.is_set()

        runner._mcp_manager.close = AsyncMock(side_effect=close_mcp)
        close_task = asyncio.create_task(runner.close())
        await asyncio.sleep(0)

        assert close_task.done() is False
        release.set()
        await close_task

        runner._mcp_manager.close.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_close_cancels_active_turn_after_grace_period(self):
        runner, bus = _make_runner()
        del bus
        cancelled = asyncio.Event()

        async def stalled_turn():
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                cancelled.set()
                raise

        task = asyncio.create_task(stalled_turn())
        runner._track_task("test:c1", task)
        await asyncio.sleep(0)

        with patch("nanobot.agent.runner._ACTIVE_TURN_SHUTDOWN_GRACE_SECONDS", 0.01):
            await runner.close()

        assert cancelled.is_set()
        assert task.cancelled()


class TestDispatch:
    @pytest.mark.asyncio
    async def test_dispatch_processes_and_publishes(self):
        from nanobot.bus.events import InboundMessage

        runner, bus = _make_runner()
        msg = InboundMessage(
            channel="test", sender_id="u1", chat_id="c1", content="hello"
        )
        runner._loop._process_message = AsyncMock(
            return_value=RuntimeEvent(
                event_type="assistant.final",
                channel="test",
                chat_id="c1",
                content="hi",
            )
        )
        await runner._dispatch(msg, runner._resolve_session(msg))
        out = await asyncio.wait_for(bus.consume_outbound(), timeout=1.0)
        assert out.content == "hi"

    @pytest.mark.asyncio
    @pytest.mark.asyncio
    async def test_dispatch_emits_explicit_completion_when_response_suppressed(self):
        from nanobot.bus.events import InboundMessage

        runner, bus = _make_runner()
        msg = InboundMessage(
            channel="test", sender_id="u1", chat_id="c1", content="hello"
        )
        runner._loop._process_message = AsyncMock(return_value=None)

        await runner._dispatch(msg, runner._resolve_session(msg))
        out = await asyncio.wait_for(bus.consume_outbound(), timeout=1.0)

        assert out.content == ""
        assert out.metadata.get("_runtime_event_type") == "turn.complete"
        assert "_completion" not in out.metadata

    @pytest.mark.asyncio
    async def test_session_lock_serializes(self):
        """Messages to the same session are serialized by the per-session lock."""
        from nanobot.bus.events import InboundMessage

        runner, bus = _make_runner()
        order = []

        async def mock_process(m, session, **kwargs):
            del session, kwargs
            order.append(f"start-{m.content}")
            await asyncio.sleep(0.05)
            order.append(f"end-{m.content}")
            return RuntimeEvent(
                event_type="assistant.final",
                channel="test",
                chat_id="c1",
                content=m.content,
            )

        runner._loop._process_message = mock_process
        msg1 = InboundMessage(channel="test", sender_id="u1", chat_id="c1", content="a")
        msg2 = InboundMessage(channel="test", sender_id="u1", chat_id="c1", content="b")

        t1 = asyncio.create_task(runner._dispatch(msg1, runner._resolve_session(msg1)))
        t2 = asyncio.create_task(runner._dispatch(msg2, runner._resolve_session(msg2)))
        await asyncio.gather(t1, t2)
        assert order == ["start-a", "end-a", "start-b", "end-b"]

    @pytest.mark.asyncio
    async def test_different_sessions_run_concurrently(self):
        """Messages to different sessions are NOT serialized — they run concurrently."""
        from nanobot.bus.events import InboundMessage

        runner, bus = _make_runner()
        order = []

        async def mock_process(m, session, **kwargs):
            del session, kwargs
            order.append(f"start-{m.content}")
            await asyncio.sleep(0.05)
            order.append(f"end-{m.content}")
            return RuntimeEvent(
                event_type="assistant.final",
                channel=m.channel,
                chat_id=m.chat_id,
                content=m.content,
            )

        runner._loop._process_message = mock_process
        msg1 = InboundMessage(channel="test", sender_id="u1", chat_id="c1", content="a")
        msg2 = InboundMessage(channel="test", sender_id="u2", chat_id="c2", content="b")

        t1 = asyncio.create_task(runner._dispatch(msg1, runner._resolve_session(msg1)))
        t2 = asyncio.create_task(runner._dispatch(msg2, runner._resolve_session(msg2)))
        await asyncio.gather(t1, t2)
        # Both should have started before either ended (concurrent execution)
        assert order[0].startswith("start-")
        assert order[1].startswith("start-")

    @pytest.mark.asyncio
    async def test_process_direct_serializes_same_session(self):
        """process_direct should use the same per-session locking model as _dispatch."""
        runner, bus = _make_runner()
        del bus
        order = []

        async def mock_process(m, session, **kwargs):
            del session, kwargs
            order.append(f"start-{m.content}")
            await asyncio.sleep(0.05)
            order.append(f"end-{m.content}")
            return RuntimeEvent(
                event_type="assistant.final",
                channel=m.channel,
                chat_id=m.chat_id,
                content=m.content,
            )

        runner._loop._process_message = mock_process

        t1 = asyncio.create_task(runner.process_direct("a", session_key="cli:shared"))
        t2 = asyncio.create_task(runner.process_direct("b", session_key="cli:shared"))
        await asyncio.gather(t1, t2)

        assert order == ["start-a", "end-a", "start-b", "end-b"]

    @pytest.mark.asyncio
    async def test_process_direct_sets_routing_context(self):
        runner, bus = _make_runner()
        del bus
        seen = {}

        async def mock_process(m, session, **kwargs):
            del session, kwargs
            seen["channel"] = ctx_channel.get()
            seen["chat_id"] = ctx_chat_id.get()
            seen["message_id"] = ctx_message_id.get()
            seen["session_key"] = m.session_key
            return RuntimeEvent(
                event_type="assistant.final",
                channel=m.channel,
                chat_id=m.chat_id,
                content="ok",
            )

        runner._loop._process_message = mock_process

        response = await runner.process_direct(
            "hello",
            session_key="custom:session",
            channel="ws",
            chat_id="chat42",
        )

        assert response == "ok"
        assert isinstance(seen["message_id"], str)
        assert seen["channel"] == "ws"
        assert seen["chat_id"] == "chat42"
        assert seen["session_key"] == "custom:session"


class TestSubagentCancellation:
    @pytest.mark.asyncio
    async def test_cancel_by_session(self):
        from nanobot.agent.subagent import SubagentManager
        from nanobot.bus.queue import MessageBus

        bus = MessageBus()
        provider = MagicMock()
        provider.get_default_model.return_value = "test-model"
        mgr = SubagentManager(provider=provider, workspace=MagicMock(), bus=bus)

        cancelled = asyncio.Event()

        async def slow():
            try:
                await asyncio.sleep(60)
            except asyncio.CancelledError:
                cancelled.set()
                raise

        task = asyncio.create_task(slow())
        await asyncio.sleep(0)
        mgr._running_tasks["sub-1"] = task
        mgr._session_tasks["test:c1"] = {"sub-1"}

        count = await mgr.cancel_by_session("test:c1")
        assert count == 1
        assert cancelled.is_set()

    @pytest.mark.asyncio
    async def test_cancel_by_session_no_tasks(self):
        from nanobot.agent.subagent import SubagentManager
        from nanobot.bus.queue import MessageBus

        bus = MessageBus()
        provider = MagicMock()
        provider.get_default_model.return_value = "test-model"
        mgr = SubagentManager(provider=provider, workspace=MagicMock(), bus=bus)
        assert await mgr.cancel_by_session("nonexistent") == 0


class TestMcpClose:
    @pytest.mark.asyncio
    async def test_runner_close_closes_mcp_manager(self):
        runner, bus = _make_runner()
        del bus
        runner._mcp_manager = MagicMock()
        runner._mcp_manager.close = AsyncMock()

        await runner.close()

        runner._mcp_manager.close.assert_awaited_once()


class TestSessionSwitching:
    def test_switch_session_then_resolves_to_it(self):
        from nanobot.bus.events import InboundMessage

        runner, bus = _make_runner()
        del bus

        assert runner.list_sessions() == ["personal:main"]

        runner.switch_session("telegram:7", "personal:shopping")
        assert "personal:shopping" in runner.list_sessions()

        # The switched source now resolves to its mapped session…
        switched = InboundMessage(
            channel="telegram", sender_id="u", chat_id="7", content="hi"
        )
        assert runner._resolve_session(switched) == "personal:shopping"

        # …while other telegram sources still hit the shared default.
        other = InboundMessage(
            channel="telegram", sender_id="u", chat_id="8", content="hi"
        )
        assert runner._resolve_session(other) == "personal:main"

    def test_switch_persists_to_workspace(self, tmp_path):
        from nanobot.core.session_registry import REGISTRY_FILENAME, SessionRegistry

        runner, bus = _make_runner(workspace=tmp_path)
        del bus

        runner.switch_session("telegram:7", "personal:shopping")

        registry_file = tmp_path / REGISTRY_FILENAME
        assert registry_file.exists()
        # A registry reloaded from the file sees the switch — it survives restart.
        assert (
            SessionRegistry(path=registry_file).get("telegram:7") == "personal:shopping"
        )
