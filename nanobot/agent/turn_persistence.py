"""Turn finalization persistence pipeline."""

from __future__ import annotations

from typing import Any

from loguru import logger

from nanobot.agent.context import DefaultContextAssembler
from nanobot.agent.memory_coordinator import MemoryCoordinator
from nanobot.core.contracts import SessionStore, TranscriptStore
from nanobot.core.runtime_messages import MessageNormalizer, RuntimeMessage
from nanobot.core.runtime_request import RuntimeRequest


class TurnPersistencePipeline:
    """Persist a completed turn into transcript, session checkpoint, and memory layers.

    Session checkpoint writes are batched: the checkpoint file is only rewritten
    every ``checkpoint_save_interval`` turns per session.  Transcript (the durable
    source of truth) is always written immediately.  Call
    :meth:`flush_pending_checkpoints` on shutdown to drain any unsaved sessions.

    Both ``session_store`` and ``transcript_store`` are optional.  When None,
    the corresponding writes are skipped — used when the memstore backend owns
    all persistence.
    """

    def __init__(
        self,
        *,
        session_store: SessionStore | None,
        transcript_store: TranscriptStore | None,
        memory_coordinator: MemoryCoordinator,
        runtime_context_tag: str = DefaultContextAssembler._RUNTIME_CONTEXT_TAG,
        tool_result_max_chars: int = 500,
        checkpoint_save_interval: int = 10,
    ) -> None:
        self.session_store = session_store
        self.transcript_store = transcript_store
        self.memory_coordinator = memory_coordinator
        self.runtime_context_tag = runtime_context_tag
        self.tool_result_max_chars = tool_result_max_chars

        self._checkpoint_save_interval = max(1, checkpoint_save_interval)
        self._turns_since_checkpoint: dict[str, int] = {}
        self._pending_sessions: dict[str, Any] = {}

    def persist_completed_turn(
        self,
        *,
        session_key: str,
        session: Any,
        request: RuntimeRequest,
        history_count: int,
        all_runtime_messages: list[RuntimeMessage],
        is_system: bool,
    ) -> None:
        """Persist a completed turn with the required write ordering."""
        if self.transcript_store is not None:
            self.transcript_store.append_runtime_messages(
                session_key,
                all_runtime_messages,
                skip=1 + history_count + (0 if is_system else 1),
            )

        all_message_dicts = MessageNormalizer.to_message_dicts(all_runtime_messages)
        turn_skip = 1 + history_count

        if self.session_store is not None:
            self.session_store.persist_turn_messages(
                session,
                all_message_dicts,
                skip=turn_skip,
                runtime_context_tag=self.runtime_context_tag,
                tool_result_max_chars=self.tool_result_max_chars,
            )
            self._batched_checkpoint_save(session_key, session)

        if is_system:
            return

        self.memory_coordinator.ingest_turn(
            session_key=session_key,
            messages=self._build_turn_memory_ingest_entries(
                request=request,
                all_message_dicts=all_message_dicts,
                turn_skip=turn_skip,
            ),
        )
        self.memory_coordinator.maybe_trigger_consolidation(session)

    def _batched_checkpoint_save(self, session_key: str, session: Any) -> None:
        """Save the checkpoint only when the per-session turn counter reaches the interval."""
        count = self._turns_since_checkpoint.get(session_key, 0) + 1
        if count >= self._checkpoint_save_interval:
            self.session_store.save(session)  # type: ignore[union-attr]
            self._turns_since_checkpoint.pop(session_key, None)
            self._pending_sessions.pop(session_key, None)
            logger.debug(
                "Checkpoint flushed for {} (batched {} turns)",
                session_key,
                count,
            )
        else:
            self._turns_since_checkpoint[session_key] = count
            self._pending_sessions[session_key] = session
            logger.debug(
                "Checkpoint deferred for {} ({}/{} turns)",
                session_key,
                count,
                self._checkpoint_save_interval,
            )

    def flush_pending_checkpoints(self) -> None:
        """Save all sessions that have pending (unsaved) checkpoint writes."""
        if not self._pending_sessions:
            logger.info("No pending session checkpoints to flush")
            return
        if self.session_store is None:
            self._pending_sessions.clear()
            self._turns_since_checkpoint.clear()
            return
        count = len(self._pending_sessions)
        logger.info("Flushing {} pending session checkpoint(s)…", count)
        for key, session in self._pending_sessions.items():
            self.session_store.save(session)
            logger.info("Checkpoint flushed for {} on shutdown", key)
        self._pending_sessions.clear()
        self._turns_since_checkpoint.clear()

    @staticmethod
    def _build_turn_memory_ingest_entries(
        *,
        request: RuntimeRequest,
        all_message_dicts: list[dict[str, Any]],
        turn_skip: int,
    ) -> list[dict[str, object]]:
        """Build exact completed-turn entries for memory ingest."""
        user_content: object = request.content
        if request.media:
            content_blocks: list[dict[str, object]] = []
            if request.content:
                content_blocks.append({"type": "text", "text": request.content})
            content_blocks.extend(
                {"type": "image_url", "image_url": {"url": item}}
                for item in request.media
            )
            user_content = content_blocks

        entries: list[dict[str, object]] = [
            {
                "role": "user",
                "message_id": request.message_id,
                "content": user_content,
                "timestamp": request.timestamp.isoformat(),
            }
        ]
        entries.extend(dict(entry) for entry in all_message_dicts[turn_skip + 1 :])
        return entries
