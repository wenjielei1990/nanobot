"""MemstoreMemoryBackend: memstore-backed memory with ChatTurnQueue."""

from __future__ import annotations

import asyncio
from collections import deque
from dataclasses import dataclass
from typing import Any

from loguru import logger
from memstore.protocol import MemStoreProtocol
from memstore.types import SourceItem, SourceType

from nanobot.config.schema import MemstoreConfig
from nanobot.core.contracts import (
    ConsolidationState,
    MemoryCapabilities,
    MemoryItem,
    MemoryRetrievalPlan,
)
from nanobot.providers.base import LLMProvider


@dataclass
class ChatTurnEntry:
    messages: list[dict[str, Any]]
    source_item_id: str
    compressed: bool = False


def _truncate_tool_results(
    messages: list[dict[str, Any]], max_chars: int
) -> list[dict[str, Any]]:
    """Truncate oversized tool result content before storing in a SourceItem."""
    result = []
    for msg in messages:
        if msg.get("role") == "tool" and isinstance(msg.get("content"), str):
            if len(msg["content"]) > max_chars:
                msg = {**msg, "content": msg["content"][:max_chars] + "…"}
        result.append(msg)
    return result


class MemstoreMemoryBackend:
    """Memory backend backed by memstore SQLite with an in-memory ChatTurnQueue.

    Three layers:
    - ChatTurnQueue  in-memory deque of recent turns, feeds the LLM prompt
    - SourceItems    raw turns persisted to SQLite for crash recovery
    - L2 MemoryItems compressed semantic memories written during compression
    """

    def __init__(
        self,
        store: MemStoreProtocol,
        config: MemstoreConfig,
        provider: LLMProvider,
        model: str,
        user_id: str = "local",
    ) -> None:
        self._store = store
        self._config = config
        self._provider = provider
        self._model = model
        self._user_id = user_id
        self._queues: dict[str, deque[ChatTurnEntry]] = {}
        self._compression_tasks: set[asyncio.Task] = set()
        self._compressing: set[str] = set()
        self._stopping = False

    def _get_queue(self, session_key: str) -> deque[ChatTurnEntry]:
        if session_key not in self._queues:
            self._queues[session_key] = deque()
        return self._queues[session_key]

    # ------------------------------------------------------------------
    # MemoryBackend contract
    # ------------------------------------------------------------------

    def capabilities(self) -> MemoryCapabilities:
        return MemoryCapabilities(
            features={"l2_search", "turn_history", "source_items"},
            async_ingest=True,
            eventual_consistency=True,
        )

    def get_turn_history(
        self,
        *,
        session_key: str,
        max_messages: int,
    ) -> list[dict[str, Any]] | None:
        """Return flattened messages from uncompressed ChatTurnQueue entries.

        This feeds the l1_history block of the LLM prompt, so only the recent
        uncompressed turns are needed. Older history is already compressed into
        L2 MemoryItems and injected separately via get_context_memory() —
        returning raw DB messages here would duplicate that content and defeat
        the purpose of compression.

        Returns an empty list (not None) so the caller does not fall back to
        the session store — this backend always owns its own history.
        """
        queue = self._get_queue(session_key)
        messages: list[dict[str, Any]] = []
        for entry in queue:
            if not entry.compressed:
                messages.extend(entry.messages)
        if max_messages and len(messages) > max_messages:
            return messages[-max_messages:]
        return messages

    def get_context_memory(
        self,
        *,
        session_key: str,
        user_text: str,
        l1_history: list[dict[str, Any]],
        plan: MemoryRetrievalPlan | None = None,
    ) -> list[MemoryItem]:
        if not user_text:
            return []
        top_k = plan.top_k if plan is not None else self._config.l2_top_k
        try:
            results = self._store.search_memory(
                user_id=self._user_id,
                query=user_text,
                top_k=top_k,
                search_mode=self._config.search_mode,
            )
        except Exception:
            logger.exception("search_memory failed for session {}", session_key)
            return []
        return [
            MemoryItem(
                text=r.item.text,
                tier="l2",
                id=r.item.id,
                score=r.score,
                source=r.item.memory_kind,
            )
            for r in results
        ]

    async def ingest_turn(
        self,
        *,
        session_key: str,
        messages: list[dict[str, Any]],
    ) -> None:
        if not messages:
            return

        truncated = _truncate_tool_results(messages, self._config.tool_result_max_chars)

        source_item = SourceItem(
            source_type=SourceType.CHAT_TURN,
            user_id=self._user_id,
            session_id=session_key,
            content=truncated,
        )
        self._store.append_source_item(source_item)

        queue = self._get_queue(session_key)
        queue.append(ChatTurnEntry(messages=truncated, source_item_id=source_item.id))

        self._check_emergency(session_key, queue)
        self._maybe_trigger_compression(session_key, queue)

    async def consolidate(
        self,
        consolidation_state: ConsolidationState,
        provider: LLMProvider,
        model: str,
        *,
        archive_all: bool = False,
        memory_window: int = 50,
    ) -> bool:
        # Compression is driven internally by ingest_turn; this path is unused.
        return False

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def stop(self) -> None:
        self._stopping = True
        for task in list(self._compression_tasks):
            if not task.done():
                task.cancel()

    async def close(self) -> None:
        self.stop()
        if self._compression_tasks:
            await asyncio.gather(*self._compression_tasks, return_exceptions=True)

    # ------------------------------------------------------------------
    # Internal
    # ------------------------------------------------------------------

    def _check_emergency(self, session_key: str, queue: deque[ChatTurnEntry]) -> None:
        if len(queue) <= self._config.queue_hard_limit:
            return
        # Evict from the front regardless of compressed status — evicting an
        # uncompressed entry out of order would leave a gap in the timeline,
        # breaking continuity for the next compression batch.
        queue.popleft()
        self._compressing.discard(session_key)
        logger.error(
            "ChatTurnQueue hard limit ({}) exceeded for {} — force-evicted oldest turn",
            self._config.queue_hard_limit,
            session_key,
        )

    def _maybe_trigger_compression(
        self, session_key: str, queue: deque[ChatTurnEntry]
    ) -> None:
        # Phase 2: async compression not yet implemented.
        uncompressed = sum(1 for e in queue if not e.compressed)
        if uncompressed > self._config.compress_trigger_turns:
            logger.debug(
                "Compression needed for {} ({} uncompressed, trigger={})",
                session_key,
                uncompressed,
                self._config.compress_trigger_turns,
            )
