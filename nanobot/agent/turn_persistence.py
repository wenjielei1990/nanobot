"""Turn finalization persistence pipeline."""

from __future__ import annotations

from typing import Any

from loguru import logger

from nanobot.agent.context import DefaultContextAssembler
from nanobot.core.contracts import MemoryBackend, TurnIngestStats
from nanobot.core.runtime_messages import MessageNormalizer, RuntimeMessage
from nanobot.core.runtime_request import RuntimeRequest


class TurnPersistencePipeline:
    """Persist a completed turn into the memory backend."""

    def __init__(
        self,
        *,
        memory_backend: MemoryBackend,
        runtime_context_tag: str = DefaultContextAssembler._RUNTIME_CONTEXT_TAG,
    ) -> None:
        self._memory_backend = memory_backend
        self.runtime_context_tag = runtime_context_tag

    def persist_completed_turn(
        self,
        *,
        session_key: str,
        session: Any,
        request: RuntimeRequest,
        history_count: int,
        all_runtime_messages: list[RuntimeMessage],
        is_system: bool,
    ) -> TurnIngestStats | None:
        """Forward a completed turn into the memory backend and return queue stats."""
        if is_system:
            return None

        all_message_dicts = MessageNormalizer.to_message_dicts(all_runtime_messages)
        turn_skip = 1 + history_count

        messages = self._build_turn_memory_ingest_entries(
            request=request,
            all_message_dicts=all_message_dicts,
            turn_skip=turn_skip,
        )
        if not messages:
            return None

        try:
            return self._memory_backend.ingest_turn(
                session_key=session_key, messages=messages
            )
        except Exception:
            logger.exception("Per-turn memory ingest failed for {}", session_key)
            return None

    def stop(self) -> None:
        pass

    async def close(self) -> None:
        pass

    @staticmethod
    def _build_turn_memory_ingest_entries(
        *,
        request: RuntimeRequest,
        all_message_dicts: list[dict[str, Any]],
        turn_skip: int,
    ) -> list[dict[str, object]]:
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
