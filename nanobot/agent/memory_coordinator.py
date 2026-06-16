"""Background memory consolidation coordinator for managing session sizes."""

import asyncio
import weakref
from typing import Any

from loguru import logger

from nanobot.core.contracts import MemoryBackend, SessionStore
from nanobot.providers.base import LLMProvider


class MemoryCoordinator:
    """Orchestrates memory compression and archival out of the hot reasoning path."""

    def __init__(
        self,
        session_store: SessionStore | None,
        memory_backend: MemoryBackend,
        provider: LLMProvider,
        model: str,
        memory_window: int,
    ):
        self.session_store = session_store
        self.memory_backend = memory_backend
        self.provider = provider
        self.model = model
        self.memory_window = memory_window

        self._consolidating: set[str] = set()
        self._consolidation_tasks: set[asyncio.Task] = set()
        self._ingest_tasks: set[asyncio.Task] = set()
        self._consolidation_locks: weakref.WeakValueDictionary[str, asyncio.Lock] = (
            weakref.WeakValueDictionary()
        )
        self._stopping = False

    async def _consolidate_memory(
        self, session: Any, archive_all: bool = False
    ) -> bool:
        """Delegate to the configured memory backend. Returns True on success."""
        consolidation_state = self.session_store.build_consolidation_state(
            session,
            archive_all=archive_all,
        )
        result = await self.memory_backend.consolidate(
            consolidation_state,
            self.provider,
            self.model,
            archive_all=archive_all,
            memory_window=self.memory_window,
        )
        if result:
            self.session_store.apply_consolidation_result(
                session,
                consolidation_state,
                archive_all=archive_all,
            )
        return result

    def maybe_trigger_consolidation(self, session: Any) -> None:
        """Trigger an asynchronous memory consolidation if the session needs it."""
        if self._stopping or self.session_store is None:
            return

        unconsolidated = self.session_store.get_unconsolidated_count(session)
        session_key_value = self.session_store.get_key(session)

        if (
            unconsolidated >= self.memory_window
            and session_key_value not in self._consolidating
        ):
            self._consolidating.add(session_key_value)
            lock = self._consolidation_locks.setdefault(
                session_key_value, asyncio.Lock()
            )

            async def _consolidate_and_unlock() -> None:
                try:
                    async with lock:
                        await self._consolidate_memory(session)
                finally:
                    self._consolidating.discard(session_key_value)
                    _task = asyncio.current_task()
                    if _task is not None:
                        self._consolidation_tasks.discard(_task)

            _task = asyncio.create_task(_consolidate_and_unlock())
            self._consolidation_tasks.add(_task)

    def ingest_turn(
        self, *, session_key: str, messages: list[dict[str, object]]
    ) -> None:
        """Asynchronously forward completed exact turns into the memory backend."""
        if self._stopping or not messages:
            return

        async def _ingest() -> None:
            try:
                await self.memory_backend.ingest_turn(
                    session_key=session_key, messages=messages
                )
            except Exception:
                logger.exception("Per-turn memory ingest failed for {}", session_key)
            finally:
                _task = asyncio.current_task()
                if _task is not None:
                    self._ingest_tasks.discard(_task)

        _task = asyncio.create_task(_ingest())
        self._ingest_tasks.add(_task)

    def stop(self) -> None:
        """Stop scheduling new consolidation work and cancel in-flight tasks."""
        self._stopping = True
        for task in list(self._consolidation_tasks):
            if not task.done():
                task.cancel()
        for task in list(self._ingest_tasks):
            if not task.done():
                task.cancel()

    async def close(self) -> None:
        """Drain or cancel in-flight consolidation work during shutdown."""
        self.stop()
        tasks = list(self._consolidation_tasks) + list(self._ingest_tasks)
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    async def reset_and_archive(self, session_key: str) -> bool:
        """Wait for locks, firmly consolidate the remaining context, and clear the session."""
        if self.session_store is None:
            return True
        session = self.session_store.get_or_create(session_key)
        lock = self._consolidation_locks.setdefault(session_key, asyncio.Lock())
        self._consolidating.add(session_key)
        try:
            async with lock:
                if self.session_store.get_unconsolidated_count(session) > 0:
                    temp = self.session_store.snapshot_unconsolidated(session)
                    if not await self._consolidate_memory(temp, archive_all=True):
                        return False
        except Exception:
            logger.exception("/new archival failed for {}", session_key)
            return False
        finally:
            self._consolidating.discard(session_key)

        self.session_store.reset(session)
        return True
