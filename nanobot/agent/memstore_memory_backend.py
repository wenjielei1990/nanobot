"""MemstoreMemoryBackend: memstore-backed memory with ChatTurnQueue."""

from __future__ import annotations

import asyncio
import uuid
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from loguru import logger
from memstore.protocol import MemStoreProtocol
from memstore.types import MemoryItem as StoreMemoryItem
from memstore.types import Session as MemstoreSession
from memstore.types import SourceItem, SourceType

from nanobot.agent.memstore_compressor import MemstoreCompressor
from nanobot.agent.turn_projector import DeterministicTurnProjector
from nanobot.config.schema import MemstoreConfig
from nanobot.core.contracts import (
    MemoryCapabilities,
    MemoryItem,
    MemoryRetrievalPlan,
    TurnIngestStats,
)
from nanobot.core.turn_compression_trace import TurnCompressionTrace
from nanobot.core.turn_compression_trace_store import TurnCompressionTraceStore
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
        trace_store: TurnCompressionTraceStore | None = None,
    ) -> None:
        self._store = store
        self._config = config
        self._model = model
        self._user_id = user_id
        self._trace_store = trace_store
        self._queues: dict[str, deque[ChatTurnEntry]] = {}
        self._compression_tasks: set[asyncio.Task] = set()
        self._compressing: set[str] = set()
        self._stopping = False
        self._turn_projector = DeterministicTurnProjector()
        # Maps session_key (human-readable name) → UUID session_id in the sessions table.
        # Populated lazily on first access; persists for the lifetime of this backend.
        self._session_id_cache: dict[str, str] = {}
        self._compressor = MemstoreCompressor(
            store,
            provider,
            model,
            user_id,
            require_current_citation=config.compress_require_current_citation,
            require_any_citation=config.compress_require_any_citation,
        )

    def _get_queue(self, session_key: str) -> deque[ChatTurnEntry]:
        if session_key not in self._queues:
            self._queues[session_key] = deque()
        return self._queues[session_key]

    def _get_or_create_session_id(self, session_key: str) -> str:
        """Return the UUID session_id for session_key, creating a sessions row if needed.

        session_key is stored as the human-readable `name`; the UUID is the
        canonical identifier used for all store operations.
        """
        if session_key in self._session_id_cache:
            return self._session_id_cache[session_key]
        existing = self._store.list_sessions(user_id=self._user_id, limit=10_000)
        for s in existing:
            if s.name == session_key:
                self._session_id_cache[session_key] = s.session_id
                return s.session_id
        ms = self._store.create_session(
            MemstoreSession(user_id=self._user_id, name=session_key)
        )
        self._session_id_cache[session_key] = ms.session_id
        return ms.session_id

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
                created_at=r.item.created_at,
            )
            for r in results
        ]

    def ingest_turn(
        self,
        *,
        session_key: str,
        messages: list[dict[str, Any]],
        source_item_metadata: dict[str, Any] | None = None,
    ) -> TurnIngestStats:
        if not messages:
            return TurnIngestStats(
                queue_total=0,
                compressed_turns=0,
                uncompressed_turns=0,
                compression_triggered=False,
            )

        truncated = _truncate_tool_results(messages, self._config.tool_result_max_chars)
        session_id = self._get_or_create_session_id(session_key)

        source_item = SourceItem(
            source_type=SourceType.CHAT_TURN,
            user_id=self._user_id,
            session_id=session_id,
            content=truncated,
            metadata=source_item_metadata or {},
        )
        self._store.append_source_item(source_item)

        queue = self._get_queue(session_key)
        queue.append(ChatTurnEntry(messages=truncated, source_item_id=source_item.id))

        self._check_emergency(session_key, queue)
        compression_triggered = self._maybe_trigger_compression(session_key, queue)

        compressed = sum(1 for e in queue if e.compressed)
        return TurnIngestStats(
            queue_total=len(queue),
            compressed_turns=compressed,
            uncompressed_turns=len(queue) - compressed,
            compression_triggered=compression_triggered,
        )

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
        for session_key in list(self._queues):
            await self._drain_session(session_key)

    def recover(self, session_key: str) -> None:
        """Rebuild ChatTurnQueue from persisted SourceItems after a restart.

        Loads the most recent compress_context_turns items and marks them all
        as compressed, populating the overlap buffer for future compression.
        Turns that were uncompressed at crash time are not recoverable.
        No-op if the queue is already populated.
        """
        if self._queues.get(session_key):
            return

        session_id = self._get_or_create_session_id(session_key)
        try:
            items = self._store.list_source_items(
                user_id=self._user_id,
                session_id=session_id,
                limit=self._config.compress_context_turns,
                order="desc",
            )
        except Exception:
            logger.warning("Failed to recover ChatTurnQueue for {}", session_key)
            return

        if not items:
            return

        items.reverse()  # restore chronological order
        queue = self._get_queue(session_key)
        for item in items:
            messages = item.content if isinstance(item.content, list) else []
            queue.append(
                ChatTurnEntry(
                    messages=messages,
                    source_item_id=item.id or "",
                    compressed=True,
                )
            )
        logger.debug(
            "Recovered {} turns into ChatTurnQueue for {}", len(items), session_key
        )

    # ------------------------------------------------------------------
    # Internal — emergency eviction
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

    # ------------------------------------------------------------------
    # Internal — async compression scheduling
    # ------------------------------------------------------------------

    def _maybe_trigger_compression(
        self, session_key: str, queue: deque[ChatTurnEntry]
    ) -> bool:
        if self._stopping:
            return False
        uncompressed = sum(1 for e in queue if not e.compressed)
        if uncompressed <= self._config.compress_trigger_turns:
            return False
        if session_key in self._compressing:
            return False

        self._compressing.add(session_key)

        async def _run() -> None:
            try:
                await self._compress_batch_async(session_key)
            except Exception:
                logger.exception(
                    "Unexpected error in compression task for {}", session_key
                )
            finally:
                self._compressing.discard(session_key)
                task = asyncio.current_task()
                if task is not None:
                    self._compression_tasks.discard(task)

        task = asyncio.create_task(_run())
        self._compression_tasks.add(task)
        return True

    async def _drain_session(self, session_key: str) -> None:
        """Compress all remaining uncompressed turns at session close.

        Lookahead context is used where available; the last batch naturally has
        no lookahead when no turns follow it.  Stops on the first LLM failure.
        """
        queue = self._queues.get(session_key)
        if not queue:
            return
        max_iters = 20
        for _ in range(max_iters):
            if not any(not e.compressed for e in queue):
                break
            result_success = await self._compress_batch_async(session_key)
            if not result_success:
                logger.warning(
                    "Drain compression failed for {}; remaining turns not compressed",
                    session_key,
                )
                break
        else:
            remaining = sum(1 for e in queue if not e.compressed)
            if remaining:
                logger.warning(
                    "drain_session gave up after {} iterations for {}; {} turns remain",
                    max_iters,
                    session_key,
                    remaining,
                )

    async def _compress_batch_async(self, session_key: str) -> bool:
        queue = self._get_queue(session_key)

        prev_entries = [e for e in queue if e.compressed][
            -self._config.compress_context_turns :
        ]
        uncompressed = [e for e in queue if not e.compressed]

        batch = self._config.compress_batch_size
        target_entries = uncompressed[:batch]
        lookahead_entries = uncompressed[batch : batch + self._config.lookahead_turns]

        if not target_entries:
            return True

        recent_l2 = self._fetch_l2_context(session_key)

        trace = TurnCompressionTrace(
            session_key=session_key,
            compression_id=str(uuid.uuid4()),
            model=self._model,
            prev_turns=[
                {"source_item_id": e.source_item_id, "messages": e.messages}
                for e in prev_entries
            ],
            target_turns=[
                {"source_item_id": e.source_item_id, "messages": e.messages}
                for e in target_entries
            ],
            lookahead_turns=[
                {"source_item_id": e.source_item_id, "messages": e.messages}
                for e in lookahead_entries
            ],
            l2_context=[
                {"id": item.id, "text": item.text, "memory_kind": item.memory_kind}
                for item in recent_l2
            ],
        )

        compress_prev_entries = self._project_entries_for_compression(prev_entries)
        compress_target_entries = self._project_entries_for_compression(target_entries)
        compress_lookahead_entries = self._project_entries_for_compression(
            lookahead_entries
        )

        result = await self._compressor.compress(
            session_key,
            compress_prev_entries,
            compress_target_entries,
            recent_l2,
            compress_lookahead_entries,
        )

        trace.finished_at = datetime.now(timezone.utc).isoformat()
        trace.prompt_messages = result.prompt_messages
        trace.raw_llm_output = result.raw_llm_output
        trace.produced_items = result.produced_items
        trace.filtered_items = result.filtered_items
        trace.latency_ms = result.latency_ms
        trace.success = result.success
        trace.error = result.error

        if self._trace_store is not None:
            try:
                self._trace_store.save(trace)
            except Exception:
                logger.warning(
                    "Failed to save TurnCompressionTrace for {}", session_key
                )

        if not result.success:
            return False

        for entry in target_entries:
            entry.compressed = True
        self._trim_compressed(queue)
        return True

    def _project_entries_for_compression(
        self, entries: list[ChatTurnEntry]
    ) -> list[ChatTurnEntry]:
        """Return compression-view entries without mutating raw queue entries."""
        return [
            ChatTurnEntry(
                messages=(
                    self._turn_projector.project(entry.messages).compression_messages
                ),
                source_item_id=entry.source_item_id,
                compressed=entry.compressed,
            )
            for entry in entries
        ]

    def _fetch_l2_context(self, session_key: str) -> list[StoreMemoryItem]:
        if self._config.compress_l2_context_limit <= 0:
            return []
        session_id = self._session_id_cache.get(session_key)
        if session_id is None:
            return []
        try:
            return self._store.list_memory_items(
                user_id=self._user_id,
                session_id=session_id,
                limit=self._config.compress_l2_context_limit,
            )
        except Exception:
            logger.warning(
                "Failed to fetch L2 context for compression ({})", session_key
            )
            return []

    def _trim_compressed(self, queue: deque[ChatTurnEntry]) -> None:
        """Remove oldest compressed entries, keeping compress_context_turns most recent."""
        compressed_count = sum(1 for e in queue if e.compressed)
        to_remove = max(0, compressed_count - self._config.compress_context_turns)
        removed = 0
        while removed < to_remove and queue and queue[0].compressed:
            queue.popleft()
            removed += 1
