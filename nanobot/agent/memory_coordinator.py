"""Background memory ingestion coordinator."""

import asyncio

from loguru import logger

from nanobot.core.contracts import MemoryBackend
from nanobot.providers.base import LLMProvider


class MemoryCoordinator:
    """Orchestrates async memory ingest out of the hot reasoning path."""

    def __init__(
        self,
        memory_backend: MemoryBackend,
        provider: LLMProvider,
        model: str,
        memory_window: int,
    ):
        self.memory_backend = memory_backend
        self.provider = provider
        self.model = model
        self.memory_window = memory_window

        self._ingest_tasks: set[asyncio.Task] = set()
        self._stopping = False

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
        """Cancel in-flight ingest tasks."""
        self._stopping = True
        for task in list(self._ingest_tasks):
            if not task.done():
                task.cancel()

    async def close(self) -> None:
        """Drain or cancel in-flight ingest work during shutdown."""
        self.stop()
        if self._ingest_tasks:
            await asyncio.gather(*self._ingest_tasks, return_exceptions=True)
