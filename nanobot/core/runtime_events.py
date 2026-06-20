"""Runtime event model and normalization helpers."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

from nanobot.bus.events import OutboundMessage

RuntimeEventType = Literal["assistant.final", "progress", "turn.complete", "error"]

_RUNTIME_EVENT_TYPES: set[str] = {
    "assistant.final",
    "progress",
    "turn.complete",
    "error",
}


@dataclass
class RuntimeEvent:
    """Canonical runtime event for outbound assistant/progress/completion signals."""

    event_type: RuntimeEventType
    channel: str
    chat_id: str
    content: str = ""
    reply_to: str | None = None
    media: list[str] = field(default_factory=list)
    turn_id: str | None = None
    trace_id: str | None = None
    seq: int | None = None
    transcription: str | None = None
    tool_hint: bool = False


class RuntimeEventNormalizer:
    """Normalize runtime events to/from the bus outbound envelope."""

    @staticmethod
    def to_outbound_message(event: RuntimeEvent) -> OutboundMessage:
        """Render a runtime event into the current bus OutboundMessage shape."""
        metadata: dict[str, Any] = {"_runtime_event_type": event.event_type}
        if event.turn_id:
            metadata["turn_id"] = event.turn_id
        if event.trace_id:
            metadata["trace_id"] = event.trace_id
        if event.seq is not None:
            metadata["seq"] = event.seq
        if event.transcription:
            metadata["transcription"] = event.transcription
        if event.tool_hint:
            metadata["_tool_hint"] = True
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
        metadata: dict[str, Any] = dict(message.metadata or {})
        raw_type = metadata.get("_runtime_event_type")
        if isinstance(raw_type, str) and raw_type in _RUNTIME_EVENT_TYPES:
            event_type: RuntimeEventType = raw_type  # type: ignore[assignment]
        else:
            event_type = "assistant.final"

        turn_id = metadata.get("turn_id")
        trace_id = metadata.get("trace_id")
        seq = metadata.get("seq")
        transcription = metadata.get("transcription")
        tool_hint = bool(metadata.get("_tool_hint", False))

        return RuntimeEvent(
            event_type=event_type,
            channel=message.channel,
            chat_id=message.chat_id,
            content=message.content,
            reply_to=message.reply_to,
            media=list(message.media or []),
            turn_id=turn_id if isinstance(turn_id, str) else None,
            trace_id=trace_id if isinstance(trace_id, str) else None,
            seq=seq if isinstance(seq, int) else None,
            transcription=transcription if isinstance(transcription, str) else None,
            tool_hint=tool_hint,
        )
