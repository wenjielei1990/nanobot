"""Turn finalization persistence pipeline."""

from __future__ import annotations

from typing import Any

from loguru import logger

from nanobot.core.contracts import MemoryBackend, TurnIngestStats
from nanobot.core.runtime_messages import MessageNormalizer, RuntimeMessage
from nanobot.core.runtime_request import RuntimeRequest
from nanobot.voice.utils import is_audio_path


class TurnPersistencePipeline:
    """Persist a completed turn into the memory backend."""

    def __init__(
        self,
        *,
        memory_backend: MemoryBackend,
    ) -> None:
        self._memory_backend = memory_backend

    def persist_completed_turn(
        self,
        *,
        session_key: str,
        request: RuntimeRequest,
        turn_messages: list[RuntimeMessage],
        is_system: bool,
        transcribed_text: str | None = None,
    ) -> TurnIngestStats | None:
        """Forward a completed turn into the memory backend and return queue stats."""
        if is_system:
            return None

        messages = self._build_turn_memory_ingest_entries(
            request=request,
            turn_message_dicts=MessageNormalizer.to_message_dicts(turn_messages),
            transcribed_text=transcribed_text,
        )
        if not messages:
            return None

        source_item_metadata: dict[str, object] | None = None
        if transcribed_text:
            audio_files = [m for m in (request.media or []) if is_audio_path(m)]
            source_item_metadata = {"input_mode": "voice", "transcription": transcribed_text}
            if audio_files:
                source_item_metadata["audio_file"] = audio_files[0]

        try:
            return self._memory_backend.ingest_turn(
                session_key=session_key,
                messages=messages,
                source_item_metadata=source_item_metadata,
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
        turn_message_dicts: list[dict[str, Any]],
        transcribed_text: str | None = None,
    ) -> list[dict[str, object]]:
        # Prefer the transcribed text for voice turns; fall back to request.content.
        text = transcribed_text or request.content

        # Filter raw file paths: only keep non-audio media (images stay as image_url).
        # Audio paths must never reach the LLM history — they cause provider errors.
        image_media = [
            m for m in (request.media or []) if not is_audio_path(m)
        ]

        user_content: object = text
        if image_media:
            content_blocks: list[dict[str, object]] = []
            if text:
                content_blocks.append({"type": "text", "text": text})
            content_blocks.extend(
                {"type": "image_url", "image_url": {"url": item}}
                for item in image_media
            )
            user_content = content_blocks

        turn_metadata = {
            key: value
            for key, value in {
                "turn_id": request.turn_id,
                "trace_id": request.trace_id,
            }.items()
            if value
        }

        user_entry: dict[str, object] = {
            "role": "user",
            "message_id": request.message_id,
            "content": user_content,
            "timestamp": request.timestamp.isoformat(),
        }
        if turn_metadata:
            user_entry["metadata"] = dict(turn_metadata)
        if transcribed_text:
            user_entry["input_mode"] = "voice"

        invalid_roles = sorted(
            {
                str(message.get("role"))
                for message in turn_message_dicts
                if message.get("role") in {"system", "user"}
            }
        )
        if invalid_roles:
            logger.warning(
                "Refusing to persist turn {} with invalid output roles: {}",
                request.turn_id,
                invalid_roles,
            )
            return []

        if not any(message.get("role") == "assistant" for message in turn_message_dicts):
            logger.warning(
                "Refusing to persist turn {} without an assistant message",
                request.turn_id,
            )
            return []

        persisted_turn_messages: list[dict[str, object]] = []
        for entry in turn_message_dicts:
            persisted_entry: dict[str, object] = dict(entry)
            if turn_metadata:
                metadata = persisted_entry.get("metadata")
                merged_metadata = dict(metadata) if isinstance(metadata, dict) else {}
                for key, value in turn_metadata.items():
                    merged_metadata.setdefault(key, value)
                persisted_entry["metadata"] = merged_metadata
            persisted_turn_messages.append(persisted_entry)

        return [user_entry, *persisted_turn_messages]
