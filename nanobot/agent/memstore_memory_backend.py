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


_MEMORY_COMPRESSION_KEY = "memory_compression"
_MEMORY_COMPRESSION_PENDING = "pending"
_MEMORY_COMPRESSION_COMPRESSED = "compressed"
_MEMORY_COMPRESSION_FAILED = "failed"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _build_memory_compression_metadata(
    status: str,
    *,
    compression_id: str | None = None,
    produced_item_count: int | None = None,
    filtered_item_count: int | None = None,
    error: str | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {"status": status, "updated_at": _now_iso()}
    if status == _MEMORY_COMPRESSION_PENDING:
        payload["queued_at"] = payload["updated_at"]
    if status == _MEMORY_COMPRESSION_COMPRESSED:
        payload["compressed_at"] = payload["updated_at"]
    if status == _MEMORY_COMPRESSION_FAILED:
        payload["failed_at"] = payload["updated_at"]
    if compression_id:
        payload["compression_id"] = compression_id
    if produced_item_count is not None:
        payload["produced_item_count"] = produced_item_count
    if filtered_item_count is not None:
        payload["filtered_item_count"] = filtered_item_count
    if error:
        payload["error"] = error
    return payload


def _is_source_item_compressed(item: SourceItem) -> bool:
    metadata = item.metadata if isinstance(item.metadata, dict) else {}
    compression = metadata.get(_MEMORY_COMPRESSION_KEY)
    if not isinstance(compression, dict):
        return False
    return compression.get("status") == _MEMORY_COMPRESSION_COMPRESSED


def _is_completed_chat_turn(messages: list[dict[str, Any]]) -> bool:
    """Return whether persisted messages contain evidence of assistant handling."""
    return any(message.get("role") == "assistant" for message in messages)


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
            if not entry.compressed and _is_completed_chat_turn(entry.messages):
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
        metadata = dict(source_item_metadata or {})
        metadata[_MEMORY_COMPRESSION_KEY] = _build_memory_compression_metadata(
            _MEMORY_COMPRESSION_PENDING
        )

        source_item = SourceItem(
            source_type=SourceType.CHAT_TURN,
            user_id=self._user_id,
            session_id=session_id,
            content=truncated,
            metadata=metadata,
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

        Loads the most recent queue_hard_limit items and restores their
        compressed state from source item metadata.
        Items without compression evidence stay uncompressed so they can still
        be compressed after a restart.
        No-op if the queue is already populated.
        """
        if self._queues.get(session_key):
            return

        session_id = self._get_or_create_session_id(session_key)
        try:
            items = self._store.list_source_items(
                user_id=self._user_id,
                session_id=session_id,
                limit=self._config.queue_hard_limit,
                order="desc",
            )
        except Exception:
            logger.warning("Failed to recover ChatTurnQueue for {}", session_key)
            return

        if not items:
            return

        items.reverse()  # restore chronological order
        queue = self._get_queue(session_key)
        skipped_incomplete = 0
        for item in items:
            messages = item.content if isinstance(item.content, list) else []
            if not _is_completed_chat_turn(messages):
                skipped_incomplete += 1
                logger.warning(
                    "Skipping incomplete persisted chat turn {} for {}",
                    item.id,
                    session_key,
                )
                continue
            source_item_id = item.id or ""
            queue.append(
                ChatTurnEntry(
                    messages=messages,
                    source_item_id=source_item_id,
                    compressed=_is_source_item_compressed(item),
                )
            )
        self._enforce_recovered_compression_prefix(queue)
        self._trim_compressed(queue)
        logger.debug(
            "Recovered {} turns into ChatTurnQueue for {} (skipped_incomplete={})",
            len(queue),
            session_key,
            skipped_incomplete,
        )

    @staticmethod
    def _enforce_recovered_compression_prefix(queue: deque[ChatTurnEntry]) -> None:
        """Keep recovered compression state chronological and conservative.

        Compression always processes the oldest uncompressed turns first. If
        persisted evidence has a gap, for example [uncompressed, compressed],
        the later compressed state is unsafe to trust as previous context. In
        that case keep the first gap uncompressed and mark everything after it
        uncompressed too. This may reprocess a later turn, but it prevents a
        future turn from being injected as history for an older target.
        """
        saw_uncompressed = False
        for entry in queue:
            if not entry.compressed:
                saw_uncompressed = True
                continue
            if saw_uncompressed:
                entry.compressed = False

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
        if uncompressed < self._config.compress_trigger_turns:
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
        session_id = self._get_or_create_session_id(session_key)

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
            session_id=session_id,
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
            self._mark_target_entries_compression_state(
                target_entries,
                status=_MEMORY_COMPRESSION_FAILED,
                compression_id=trace.compression_id,
                produced_item_count=len(result.produced_items),
                filtered_item_count=len(result.filtered_items),
                error=result.error,
            )
            return False

        self._mark_target_entries_compression_state(
            target_entries,
            status=_MEMORY_COMPRESSION_COMPRESSED,
            compression_id=trace.compression_id,
            produced_item_count=len(result.produced_items),
            filtered_item_count=len(result.filtered_items),
        )
        for entry in target_entries:
            entry.compressed = True
        self._trim_compressed(queue)
        return True

    def _mark_target_entries_compression_state(
        self,
        entries: list[ChatTurnEntry],
        *,
        status: str,
        compression_id: str,
        produced_item_count: int,
        filtered_item_count: int,
        error: str | None = None,
    ) -> None:
        """Persist source item memory-compression lifecycle state."""
        metadata_patch = {
            _MEMORY_COMPRESSION_KEY: _build_memory_compression_metadata(
                status,
                compression_id=compression_id,
                produced_item_count=produced_item_count,
                filtered_item_count=filtered_item_count,
                error=error,
            )
        }
        for entry in entries:
            if not entry.source_item_id:
                continue
            try:
                updated = self._store.update_source_item_metadata(
                    user_id=self._user_id,
                    source_item_id=entry.source_item_id,
                    metadata_patch=metadata_patch,
                )
            except Exception:
                logger.warning(
                    "Failed to update memory compression state for source item {}",
                    entry.source_item_id,
                )
                continue
            if updated is None:
                logger.warning(
                    "Source item {} not found while updating memory compression state",
                    entry.source_item_id,
                )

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
            items = self._store.list_memory_items(
                user_id=self._user_id,
                session_id=session_id,
                limit=self._config.compress_l2_context_limit,
            )
            if len(items) >= self._config.compress_l2_context_limit:
                return items
            if session_id == session_key:
                return items
            legacy_items = self._store.list_memory_items(
                user_id=self._user_id,
                session_id=session_key,
                limit=self._config.compress_l2_context_limit - len(items),
            )
            seen = {item.id for item in items if item.id}
            for item in legacy_items:
                if item.id and item.id in seen:
                    continue
                items.append(item)
                if item.id:
                    seen.add(item.id)
                if len(items) >= self._config.compress_l2_context_limit:
                    break
            return items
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
