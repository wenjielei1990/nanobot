"""WebSocket transport contracts for external adapter integration."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from nanobot.bus.events import InboundMessage, OutboundMessage
from nanobot.core.runtime_events import RuntimeEventNormalizer

PROTOCOL_VERSION = "1.0"

InboundEventType = Literal["session.start", "user.message", "ping", "debug.trace.get"]
OutboundEventType = Literal[
    "session.ack",
    "message.accepted",
    "assistant.delta",
    "assistant.final",
    "turn.complete",
    "progress",
    "error",
    "debug.trace.detail",
    "pong",
]


class TransportInboundEvent(BaseModel):
    """Inbound event envelope received over WebSocket."""

    model_config = ConfigDict(extra="ignore")

    protocol_version: str = PROTOCOL_VERSION
    event_type: InboundEventType
    session_id: str | None = None
    # Explicit source / session routing (preferred over the legacy session_id,
    # which now identifies the transport connection only). ``source_id`` defaults
    # to channel:chat_id; ``requested_session_id`` is set by explicit clients
    # (e.g. a Web UI session picker), left unset by Telegram/voice.
    source_id: str | None = None
    requested_session_id: str | None = None
    turn_id: str | None = None
    trace_id: str | None = None
    seq: int | None = None
    modality: str = "text"
    content_type: str = "text/plain"
    payload: dict[str, Any] = Field(default_factory=dict)
    metadata: dict[str, Any] = Field(default_factory=dict)

    def to_bus_message(self) -> InboundMessage:
        """Convert a user.message event into an internal bus message."""
        if self.event_type != "user.message":
            raise ValueError("Only user.message can be converted to InboundMessage")
        if not self.session_id:
            raise ValueError("session_id is required for user.message")

        text = self.payload.get("text", "")
        if not isinstance(text, str):
            raise ValueError("payload.text must be a string")

        sender_id = self.payload.get("sender_id", "user")
        if not isinstance(sender_id, str):
            raise ValueError("payload.sender_id must be a string")

        channel = self.payload.get("channel", "ws")
        if not isinstance(channel, str):
            raise ValueError("payload.channel must be a string")

        chat_id = self.payload.get("chat_id", self.session_id)
        if not isinstance(chat_id, str):
            raise ValueError("payload.chat_id must be a string")

        media = self.payload.get("media", [])
        if not isinstance(media, list):
            raise ValueError("payload.media must be a list")
        media_paths = [m for m in media if isinstance(m, str)]

        metadata = dict(self.metadata)
        if self.turn_id:
            metadata["turn_id"] = self.turn_id
        if self.trace_id:
            metadata["trace_id"] = self.trace_id
        if self.seq is not None:
            metadata["seq"] = self.seq
        if self.payload.get("message_id"):
            metadata["message_id"] = self.payload["message_id"]

        # Propagate client timezone for context assembly
        tz_str = self.metadata.get("timezone")
        if isinstance(tz_str, str) and tz_str:
            metadata["client_timezone"] = tz_str

        # Propagate client location (city, region) for context assembly
        loc_str = self.metadata.get("location")
        if isinstance(loc_str, str) and loc_str:
            metadata["client_location"] = loc_str

        # Propagate input mode (e.g. "voice") for context assembly
        input_mode_str = self.metadata.get("input_mode")
        if isinstance(input_mode_str, str) and input_mode_str:
            metadata["client_input_mode"] = input_mode_str

        # Propagate output mode (e.g. "audio") for response-style guidance
        output_mode_str = self.metadata.get("output_mode")
        if isinstance(output_mode_str, str) and output_mode_str:
            metadata["client_output_mode"] = output_mode_str

        # Use client-provided timestamp when available
        timestamp = None
        client_ts_str = self.metadata.get("client_ts")
        if isinstance(client_ts_str, str):
            try:
                timestamp = datetime.fromisoformat(client_ts_str)
                metadata["client_timestamp"] = client_ts_str
            except ValueError:
                pass

        kwargs: dict[str, Any] = dict(
            channel=channel,
            sender_id=sender_id,
            chat_id=chat_id,
            content=text,
            media=media_paths,
            metadata=metadata,
            # The agent session comes from the explicit requested_session_id;
            # the legacy session_id is the transport connection key, not a
            # session request, so implicit clients (Telegram/voice) route by
            # source_id (channel:chat_id) to the shared default.
            session_key_override=self.requested_session_id,
            source_id_override=self.source_id,
        )
        if timestamp is not None:
            kwargs["timestamp"] = timestamp
        return InboundMessage(**kwargs)


class TransportOutboundEvent(BaseModel):
    """Outbound event envelope sent over WebSocket."""

    model_config = ConfigDict(extra="ignore")

    protocol_version: str = PROTOCOL_VERSION
    event_id: str = Field(default_factory=lambda: str(uuid4()))
    event_type: OutboundEventType
    timestamp: str = Field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )
    session_id: str | None = None
    turn_id: str | None = None
    trace_id: str | None = None
    seq: int | None = None
    payload: dict[str, Any] = Field(default_factory=dict)
    metadata: dict[str, Any] = Field(default_factory=dict)

    @classmethod
    def from_bus_message(cls, msg: OutboundMessage) -> "TransportOutboundEvent":
        """Map internal outbound message into transport event."""
        runtime_event = RuntimeEventNormalizer.from_outbound_message(msg)
        event_type: OutboundEventType = runtime_event.event_type

        session_id = runtime_event.chat_id if runtime_event.channel == "ws" else None

        payload = {
            "text": runtime_event.content,
            "channel": runtime_event.channel,
            "chat_id": runtime_event.chat_id,
            "reply_to": runtime_event.reply_to,
            "media": list(runtime_event.media or []),
        }

        # Only include client-visible extras in metadata
        client_metadata: dict[str, Any] = {}
        if runtime_event.transcription:
            client_metadata["transcription"] = runtime_event.transcription

        return cls(
            event_type=event_type,
            session_id=session_id,
            turn_id=runtime_event.turn_id,
            trace_id=runtime_event.trace_id,
            seq=runtime_event.seq,
            payload=payload,
            metadata=client_metadata,
        )
