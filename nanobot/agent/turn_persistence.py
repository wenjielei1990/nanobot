"""Turn finalization persistence pipeline."""

from __future__ import annotations

from typing import Any

from nanobot.agent.context import DefaultContextAssembler
from nanobot.agent.memory_coordinator import MemoryCoordinator
from nanobot.core.runtime_messages import MessageNormalizer, RuntimeMessage
from nanobot.core.runtime_request import RuntimeRequest


class TurnPersistencePipeline:
    """Persist a completed turn into the memory backend."""

    def __init__(
        self,
        *,
        memory_coordinator: MemoryCoordinator,
        runtime_context_tag: str = DefaultContextAssembler._RUNTIME_CONTEXT_TAG,
    ) -> None:
        self.memory_coordinator = memory_coordinator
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
    ) -> None:
        """Forward a completed turn into the memory backend."""
        if is_system:
            return

        all_message_dicts = MessageNormalizer.to_message_dicts(all_runtime_messages)
        turn_skip = 1 + history_count

        self.memory_coordinator.ingest_turn(
            session_key=session_key,
            messages=self._build_turn_memory_ingest_entries(
                request=request,
                all_message_dicts=all_message_dicts,
                turn_skip=turn_skip,
            ),
        )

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
