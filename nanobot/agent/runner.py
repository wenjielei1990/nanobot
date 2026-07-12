"""AgentRunner: the outer concurrency gateway that owns AgentLoop.

Responsibilities
----------------
* Consume inbound messages from the bus and dispatch them as asyncio Tasks.
* Enforce **per-session** ordering via a lock pool (one ``asyncio.Lock`` per
  ``session_key``) instead of the old global ``_processing_lock``.
* Set ``context_vars`` (channel, chat_id, message_id) inside each session lock
  so that stateless tool singletons read the correct routing context without
  any shared-state mutation.
* Track every in-flight task so server shutdown can wait briefly for completion;
  explicit session cancellation still goes through ``cancel_session()``.

External callers (CLI, serve) should instantiate AgentRunner and call
``runner.run()`` / ``runner.process_direct()``.
"""

from __future__ import annotations

import asyncio
import weakref
from typing import TYPE_CHECKING, Awaitable, Callable

from loguru import logger

from nanobot.agent.context_vars import (
    ctx_channel,
    ctx_chat_id,
    ctx_message_id,
    ctx_request_user_id,
)
from nanobot.agent.dispatcher import CommandDispatcher
from nanobot.agent.loop import AgentLoop
from nanobot.agent.query_preflight import PreflightAbortError
from nanobot.bus.events import InboundMessage
from nanobot.bus.queue import MessageBus
from nanobot.core.json_trace_store import JsonTraceStore
from nanobot.core.runtime_events import RuntimeEvent, RuntimeEventNormalizer
from nanobot.core.runtime_request import RuntimeRequest, parse_system_address
from nanobot.core.session_registry import REGISTRY_FILENAME, SessionRegistry
from nanobot.core.session_router import (
    DEFAULT_SHARED_SESSION,
    SHARED_SESSION_CHANNELS,
    SessionRouter,
)
from nanobot.core.trace_collector import TraceCollector
from nanobot.core.trace_manager import TraceManager
from nanobot.core.turn_trace import TurnTrace
from nanobot.session.session import Session

if TYPE_CHECKING:
    from pathlib import Path

    from nanobot.agent.memstore_memory_backend import MemstoreMemoryBackend
    from nanobot.agent.subagent import SubagentManager
    from nanobot.agent.tools.mcp import McpManager
    from nanobot.config.schema import ChannelsConfig


_ACTIVE_TURN_SHUTDOWN_GRACE_SECONDS = 10.0


class AgentRunner:
    """Concurrency gateway: per-session locking, context injection, task tracking.

    This is the **outer** layer — it owns an ``AgentLoop`` and is the entry
    point for external callers.

    Parameters
    ----------
    agent_loop:
        The core cognitive engine.  ``AgentRunner`` calls
        ``agent_loop._process_message`` after acquiring the per-session lock.
    """

    def __init__(
        self,
        agent_loop: "AgentLoop",
        bus: MessageBus,
        channels_config: "ChannelsConfig | None" = None,
        subagents: "SubagentManager | None" = None,
        mcp_manager: "McpManager | None" = None,
        trace_store: JsonTraceStore | None = None,
        memstore_backend: MemstoreMemoryBackend | None = None,
        session_router: SessionRouter | None = None,
        workspace: "Path | None" = None,
    ) -> None:
        """Initialize the outer runtime gateway around an ``AgentLoop``.

        ``AgentRunner`` owns the components that should live outside the
        cognitive loop itself: the message bus, channel configuration,
        subagent lifecycle hooks, MCP lifecycle hooks, task tracking, and
        trace collection.
        """
        self._loop = agent_loop
        self._bus = bus
        self._channels_config = channels_config
        self._subagents = subagents
        self._mcp_manager = mcp_manager
        self._memstore_backend = memstore_backend
        # Source → session routing. The registry (source_id -> current session)
        # is the write point for /switch; persisted under the workspace when one
        # is given, otherwise in-memory. Telegram/voice sources collapse onto a
        # shared default session; other channels stay isolated by source_id.
        self._session_registry = SessionRegistry(
            path=(workspace / REGISTRY_FILENAME) if workspace else None
        )
        self._session_router = session_router or SessionRouter(
            self._session_registry,
            shared_channels=SHARED_SESSION_CHANNELS,
            default_session=DEFAULT_SHARED_SESSION,
        )
        self._running = False
        self._stopped = False

        # Per-session lock pool.  WeakValueDictionary automatically evicts
        # entries when a lock is no longer referenced anywhere else, keeping
        # memory bounded even with many short-lived sessions.
        self._session_locks: weakref.WeakValueDictionary[str, asyncio.Lock] = (
            weakref.WeakValueDictionary()
        )

        # Active-task registry: session_key -> list of running asyncio.Tasks.
        # Used for /stop cancellation and graceful shutdown.
        self._active_tasks: dict[str, list[asyncio.Task]] = {}
        self.trace_manager = TraceManager(trace_store=trace_store)

        self.command_dispatcher = CommandDispatcher(self)

    # ------------------------------------------------------------------
    # Convenience accessors — expose commonly-needed loop attributes so
    # callers don't have to reach through _loop.
    # ------------------------------------------------------------------

    @property
    def agent_loop(self) -> "AgentLoop":
        """The inner cognitive engine."""
        return self._loop

    @property
    def bus(self):
        return self._bus

    @property
    def channels_config(self):
        return self._channels_config

    @property
    def tools(self):
        return self._loop.tools

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _get_session_lock(self, session_key: str) -> asyncio.Lock:
        """Return the lock for *session_key*, creating one if needed."""
        lock = self._session_locks.get(session_key)
        if lock is None:
            lock = asyncio.Lock()
            self._session_locks[session_key] = lock
        return lock

    def _track_task(self, session_key: str, task: asyncio.Task) -> None:
        """Register *task* under *session_key* and auto-remove when done."""
        self._active_tasks.setdefault(session_key, []).append(task)

        def _on_done(t: asyncio.Task, k: str = session_key) -> None:
            bucket = self._active_tasks.get(k, [])
            if t in bucket:
                bucket.remove(t)

        task.add_done_callback(_on_done)

    def _build_completion_event(self, request: RuntimeRequest) -> RuntimeEvent:
        """Build an explicit completion signal for transports that need turn-finalization."""
        return RuntimeEvent(
            event_type="turn.complete",
            channel=request.channel,
            chat_id=request.chat_id,
            content="",
            turn_id=request.turn_id,
            trace_id=request.trace_id,
            seq=request.seq,
        )

    def _make_bus_progress_callback(
        self,
        request: RuntimeRequest,
    ) -> Callable[..., Awaitable[None]]:
        """Build a progress callback that publishes via the runner-owned bus."""

        async def _publish_progress(content: str, *, tool_hint: bool = False) -> None:
            if request.is_system:
                return

            await self._bus.publish_outbound(
                RuntimeEventNormalizer.to_outbound_message(
                    RuntimeEvent(
                        event_type="progress",
                        channel=request.channel,
                        chat_id=request.chat_id,
                        content=content,
                        turn_id=request.turn_id,
                        trace_id=request.trace_id,
                        seq=request.seq,
                        tool_hint=tool_hint,
                    )
                )
            )

        return _publish_progress

    def get_recent_traces(self, *, limit: int | None = None) -> list[TurnTrace]:
        """Return recent collected turn traces, newest first."""
        return self.trace_manager.get_recent_traces(limit=limit)

    def get_trace(self, session_key: str, trace_id: str) -> TurnTrace | None:
        """Return a specific trace by session and trace id, if present."""
        return self.trace_manager.get_trace(session_key, trace_id)

    async def _invoke_loop_under_session_lock(
        self,
        request: RuntimeRequest,
        *,
        on_progress: Callable[[str], Awaitable[None]] | None = None,
        trace_collector: TraceCollector | None = None,
    ) -> RuntimeEvent | None:
        """Run one request inside the per-session critical section.

        The runner is responsible for session serialization and for seeding the
        request-scoped ``context_vars`` that stateless tools read for routing.
        Once those invariants are in place, control is handed to
        ``AgentLoop._process_message``.
        """
        session_lock = self._get_session_lock(request.session_key)

        async with session_lock:
            # Brand the current coroutine with routing context so stateless
            # tool singletons can read them without touching shared state.
            ctx_channel.set(request.channel)
            ctx_chat_id.set(request.chat_id)
            ctx_message_id.set(request.message_id)
            ctx_request_user_id.set(request.request_user_id)

            session = Session(key=request.session_key)
            if self._memstore_backend is not None:
                self._memstore_backend.recover(request.session_key)

            return await self._loop._process_message(
                request,
                session,
                on_progress=on_progress,
                trace_collector=trace_collector,
            )

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    async def run(self) -> None:
        """Drive the long-lived inbound bus consumer until ``stop()`` is called.

        This is the daemon-style entrypoint used by interactive/server modes.
        It connects MCP once, continuously consumes inbound messages, and fans
        each one out into a tracked asyncio task.
        """
        self._running = True

        if self._mcp_manager:
            await self._mcp_manager.connect()

        logger.info("AgentRunner started")

        while self._running:
            try:
                msg = await asyncio.wait_for(self._bus.consume_inbound(), timeout=1.0)
            except asyncio.TimeoutError:
                continue
            except Exception as exc:
                logger.warning("Error consuming inbound message: {}, continuing…", exc)
                continue

            if not self._running:
                break

            session_key = self._resolve_session(msg)
            task = asyncio.create_task(self._dispatch(msg, session_key))
            # Track under the same key the session lock and commands use so
            # /stop can find the task even when the source maps elsewhere.
            self._track_task(session_key, task)

    def stop(self) -> None:
        """Stop accepting new work while allowing active turns to finish.

        Idempotent — safe to call multiple times (e.g. from signal handler
        and then again from ``close()``).
        """
        if self._stopped:
            return
        self._stopped = True
        self._running = False
        logger.info("AgentRunner stopping — waiting for active turns")
        self._loop.turn_persistence_pipeline.stop()

    async def _wait_for_active_tasks(self) -> None:
        """Wait briefly for active turns, then cancel any that remain."""
        current = asyncio.current_task()
        tasks = list(
            {
                task
                for bucket in self._active_tasks.values()
                for task in bucket
                if not task.done() and task is not current
            }
        )
        if not tasks:
            self._active_tasks.clear()
            return

        logger.info(
            "Waiting up to {:.1f}s for {} active turn(s) to finish",
            _ACTIVE_TURN_SHUTDOWN_GRACE_SECONDS,
            len(tasks),
        )
        _, pending = await asyncio.wait(
            tasks,
            timeout=_ACTIVE_TURN_SHUTDOWN_GRACE_SECONDS,
        )
        if pending:
            logger.warning(
                "Cancelling {} active turn(s) after {:.1f}s shutdown grace period",
                len(pending),
                _ACTIVE_TURN_SHUTDOWN_GRACE_SECONDS,
            )
            for task in pending:
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self._active_tasks.clear()

    async def close(self) -> None:
        """Shut down runner-owned background resources in a safe order.

        The runner stops accepting new work, gives active turns a bounded grace
        period to persist and publish their final response, then closes MCP and
        memory resources.
        """
        self.stop()
        await self._wait_for_active_tasks()
        logger.info("Closing runner-owned MCP connections…")
        await self._close_mcp_if_needed()
        logger.info("Draining in-flight memory ingest tasks…")
        await self._loop.turn_persistence_pipeline.close()
        if self._memstore_backend is not None:
            logger.info("Closing memstore backend…")
            await self._memstore_backend.close()

    async def cancel_session(self, session_key: str) -> int:
        """Cancel all active tasks and subagents for *session_key*.

        Returns the total number of cancelled items.
        """
        tasks = self._active_tasks.pop(session_key, [])
        cancelled = sum(1 for t in tasks if not t.done() and t.cancel())
        for t in tasks:
            try:
                await t
            except (asyncio.CancelledError, Exception):
                pass

        sub_cancelled = (
            await self._subagents.cancel_by_session(session_key)
            if self._subagents is not None
            else 0
        )
        return cancelled + sub_cancelled

    async def reset_session(self, session_key: str) -> bool:
        """Reset one session. Always succeeds with memstore backend."""
        del session_key
        return True

    def switch_session(self, source_id: str, session_id: str) -> None:
        """Point ``source_id`` at ``session_id`` (the write path for /switch)."""
        self._session_registry.set(source_id, session_id)

    def list_sessions(self) -> list[str]:
        """Known sessions: the shared default plus any the registry maps to."""
        return sorted({DEFAULT_SHARED_SESSION} | self._session_registry.sessions())

    async def _close_mcp_if_needed(self) -> None:
        """Close MCP connections if they were opened."""
        if self._mcp_manager:
            try:
                await self._mcp_manager.close()
            except (RuntimeError, BaseExceptionGroup):
                pass  # MCP SDK cancel scope cleanup is noisy but harmless

    def _resolve_session(self, msg: InboundMessage) -> str:
        """Resolve the effective session id — the key used for the session lock,
        history, trace, commands, and task tracking.

        System/cron messages keep their own ``channel:chat_id`` (encoded in
        ``chat_id``); everything else is routed by the ``SessionRouter``.
        """
        if msg.channel == "system":
            channel, chat_id = parse_system_address(msg.chat_id)
            return f"{channel}:{chat_id}"
        return self._session_router.resolve(msg.source_id, msg.requested_session_id)

    async def _dispatch(self, msg: InboundMessage, session_key: str) -> None:
        """Handle one inbound bus message end-to-end.

        The effective ``session_key`` is resolved by the caller. Command
        shortcuts run first, keyed on that session; normal user messages are
        translated into ``RuntimeRequest``, traced, executed under the
        per-session lock, and finally published back to the bus.
        """

        # Fast-path: system commands (/stop, /new, /help …)
        handled, cm_resp = await self.command_dispatcher.dispatch(msg, session_key)
        if handled:
            if cm_resp:
                await self._bus.publish_outbound(cm_resp)
            return

        request = RuntimeRequest.from_inbound(msg, effective_session_id=session_key)
        trace_collector = self.trace_manager.start(request)

        try:
            response = await self._invoke_loop_under_session_lock(
                request,
                on_progress=self._make_bus_progress_callback(request),
                trace_collector=trace_collector,
            )
            if response is not None:
                self.trace_manager.finish(trace_collector, response)
                await self._bus.publish_outbound(
                    RuntimeEventNormalizer.to_outbound_message(response)
                )
            else:
                completion_event = self._build_completion_event(request)
                self.trace_manager.finish(trace_collector, completion_event)
                await self._bus.publish_outbound(
                    RuntimeEventNormalizer.to_outbound_message(completion_event)
                )
        except asyncio.CancelledError:
            logger.info("Task cancelled for session {}", session_key)
            raise
        except PreflightAbortError as exc:
            logger.info("Preflight aborted for session {}: {}", session_key, exc)
            error_event = RuntimeEvent(
                event_type="error",
                channel=request.channel,
                chat_id=request.chat_id,
                content=str(exc),
            )
            self.trace_manager.record_error(trace_collector, str(exc))
            self.trace_manager.finish(trace_collector, error_event)
            await self._bus.publish_outbound(
                RuntimeEventNormalizer.to_outbound_message(error_event)
            )
            return
        except Exception:
            logger.exception("Error processing message for session {}", session_key)
            self.trace_manager.record_error(
                trace_collector, "Sorry, I encountered an error."
            )
            error_event = RuntimeEvent(
                event_type="error",
                channel=request.channel,
                chat_id=request.chat_id,
                content="Sorry, I encountered an error.",
            )
            self.trace_manager.finish(trace_collector, error_event)
            await self._bus.publish_outbound(
                RuntimeEventNormalizer.to_outbound_message(error_event)
            )

    async def process_direct(
        self,
        content: str,
        session_key: str = "cli:direct",
        channel: str = "cli",
        chat_id: str = "direct",
        on_progress: Callable[[str], Awaitable[None]] | None = None,
    ) -> str:
        """Process one message without going through the message bus.

        This path is used by direct-call surfaces such as CLI and cron. It
        still goes through the same command dispatch, trace collection, MCP
        setup, and session-locking logic as the bus-driven path.
        """
        if self._mcp_manager:
            await self._mcp_manager.connect()

        requested_session_id = (
            None if session_key == f"{channel}:{chat_id}" else session_key
        )
        msg = InboundMessage(
            channel=channel,
            sender_id="user",
            chat_id=chat_id,
            content=content,
            requested_session_id=requested_session_id,
        )

        session_key = self._resolve_session(msg)

        handled, cm_resp = await self.command_dispatcher.dispatch(msg, session_key)
        if handled:
            return cm_resp.content if cm_resp else ""

        request = RuntimeRequest.from_inbound(msg, effective_session_id=session_key)
        trace_collector = self.trace_manager.start(request)
        response = await self._invoke_loop_under_session_lock(
            request,
            on_progress=on_progress,
            trace_collector=trace_collector,
        )
        if response is not None:
            self.trace_manager.finish(trace_collector, response)
        else:
            self.trace_manager.finish(
                trace_collector, self._build_completion_event(request)
            )
        return response.content if response else ""
