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
    # The agent session a client explicitly requests (e.g. a Web UI session
    # picker); left unset by Telegram/voice, which route by source_id
    # (channel:chat_id). The legacy session_id identifies the connection only.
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

        # The internal bus metadata carries only what the runtime consumes
        # (see RuntimeRequest.from_inbound). Arbitrary client-supplied metadata
        # keys are not propagated — nothing downstream reads them.
        metadata: dict[str, Any] = {}
        if self.turn_id:
            metadata["turn_id"] = self.turn_id
        if self.trace_id:
            metadata["trace_id"] = self.trace_id
        if self.seq is not None:
            metadata["seq"] = self.seq
        if self.payload.get("message_id"):
            metadata["message_id"] = self.payload["message_id"]

        # Client context (provided in the wire metadata) for context assembly:
        # timezone/location, and the voice/audio input/output modes.
        wire = self.metadata or {}
        for wire_key, bus_key in (
            ("timezone", "client_timezone"),
            ("location", "client_location"),
            ("input_mode", "client_input_mode"),
            ("output_mode", "client_output_mode"),
        ):
            value = wire.get(wire_key)
            if isinstance(value, str) and value:
                metadata[bus_key] = value
        if "debug_mode" in wire:
            metadata["debug_mode"] = wire["debug_mode"]

        # A client-provided timestamp becomes the message timestamp.
        timestamp = None
        client_ts_str = wire.get("client_ts")
        if isinstance(client_ts_str, str):
            try:
                timestamp = datetime.fromisoformat(client_ts_str)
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
            requested_session_id=self.requested_session_id,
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

        payload = {
            "text": runtime_event.content,
            "channel": runtime_event.channel,
            "chat_id": runtime_event.chat_id,
            "media": list(runtime_event.media or []),
        }

        # Only include client-visible extras in metadata
        client_metadata: dict[str, Any] = {}
        if runtime_event.transcription:
            client_metadata["transcription"] = runtime_event.transcription

        return cls(
            event_type=event_type,
            # Client-facing session label (which conversation the reply belongs
            # to — the Web UI uses it to pick the tab). Routing is the gateway's
            # job via OutboundMessage.destination_id, not this field.
            session_id=runtime_event.chat_id,
            turn_id=runtime_event.turn_id,
            trace_id=runtime_event.trace_id,
            seq=runtime_event.seq,
            payload=payload,
            metadata=client_metadata,
        )
