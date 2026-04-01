"""Runtime event model and normalization helpers."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

from nanobot.bus.events import OutboundMessage

RuntimeEventType = Literal["assistant.final", "progress", "turn.complete", "error"]

_RUNTIME_EVENT_TYPES: set[str] = {"assistant.final", "progress", "turn.complete", "error"}


@dataclass
class RuntimeEvent:
    """Canonical runtime event for outbound assistant/progress/completion signals."""

    event_type: RuntimeEventType
    channel: str
    chat_id: str
    content: str = ""
    reply_to: str | None = None
    media: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)


class RuntimeEventNormalizer:
    """Normalize runtime events to/from the bus outbound envelope."""

    @staticmethod
    def to_outbound_message(event: RuntimeEvent) -> OutboundMessage:
        """Render a runtime event into the current bus OutboundMessage shape."""
        metadata = dict(event.metadata)
        metadata["_runtime_event_type"] = event.event_type
        if event.event_type == "progress":
            metadata["_progress"] = True
        elif event.event_type == "turn.complete":
            metadata["_completion"] = True
        elif event.event_type == "error":
            metadata["_error"] = True
        return OutboundMessage(
            channel=event.channel,
            chat_id=event.chat_id,
            content=event.content,
            reply_to=event.reply_to,
            media=list(event.media),
            metadata=metadata,
        )

    @staticmethod
    def from_outbound_message(message: OutboundMessage) -> RuntimeEvent:
        """Recover canonical runtime event semantics from an outbound envelope."""
        metadata = dict(message.metadata or {})
        raw_type = metadata.get("_runtime_event_type")
        if isinstance(raw_type, str) and raw_type in _RUNTIME_EVENT_TYPES:
            event_type: RuntimeEventType = raw_type  # type: ignore[assignment]
        elif metadata.get("_progress"):
            event_type = "progress"
        elif metadata.get("_completion"):
            event_type = "turn.complete"
        elif metadata.get("_error"):
            event_type = "error"
        else:
            event_type = "assistant.final"
        return RuntimeEvent(
            event_type=event_type,
            channel=message.channel,
            chat_id=message.chat_id,
            content=message.content,
            reply_to=message.reply_to,
            media=list(message.media or []),
            metadata=metadata,
        )
