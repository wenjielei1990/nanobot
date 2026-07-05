"""Internal request model for a single agent turn."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from uuid import uuid4

from nanobot.bus.events import InboundMessage


def parse_system_address(chat_id: str) -> tuple[str, str]:
    """Split a system/cron message's encoded address into (channel, chat_id).

    System messages carry their real ``channel:chat_id`` packed into ``chat_id``
    (e.g. ``cron:job1``); a value without a colon defaults to the ``cli`` channel.
    """
    if ":" in chat_id:
        channel, rest = chat_id.split(":", 1)
        return channel, rest
    return "cli", chat_id


@dataclass
class RuntimeRequest:
    """Canonical internal input for AgentLoop and query preflight."""

    session_key: str
    channel: str
    chat_id: str
    sender_id: str
    message_id: str
    content: str
    timestamp: datetime
    media: list[str] = field(default_factory=list)
    is_system: bool = False
    # Client context injected by transport layer
    client_timezone: str | None = None
    client_location: str | None = None
    client_input_mode: str | None = None
    client_output_mode: str | None = None
    # Sequence number from the transport envelope
    seq: int | None = None
    # Tracing — populated by TraceManager when debug tracing is enabled
    turn_id: str | None = None
    trace_id: str | None = None
    debug_mode: bool | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.message_id, str) or not self.message_id:
            self.message_id = f"msg-{uuid4().hex}"

    @property
    def request_user_id(self) -> str:
        """Account-level identity for the knowledge store: ``<channel>:<sender_id>``.

        Channel-scoped so sender ids from different channels can't collide.
        """
        return f"{self.channel}:{self.sender_id}"

    @classmethod
    def from_inbound(
        cls, msg: InboundMessage, effective_session_id: str | None = None
    ) -> "RuntimeRequest":
        """Normalize a bus envelope into an internal runtime request.

        ``effective_session_id``, when provided by the runner's
        ``SessionRouter``, becomes the ``session_key`` for non-system messages.
        System messages keep their own ``channel:chat_id`` session semantics.
        """
        metadata: dict[str, Any] = dict(msg.metadata or {})
        raw_message_id = metadata.get("message_id")
        message_id = (
            raw_message_id if isinstance(raw_message_id, str) and raw_message_id else ""
        )

        is_system = msg.channel == "system"
        if is_system:
            channel, chat_id = parse_system_address(msg.chat_id)
            session_key = f"{channel}:{chat_id}"
        else:
            channel = msg.channel
            chat_id = msg.chat_id
            session_key = effective_session_id or msg.source_id

        # Parse debug_mode: accept bool or string
        raw_debug = metadata.get("debug_mode")
        debug_mode: bool | None = None
        if raw_debug is True:
            debug_mode = True
        elif raw_debug is False:
            debug_mode = False
        elif isinstance(raw_debug, str):
            debug_mode = raw_debug.strip().lower() not in {"", "off", "false", "0"}

        tz = metadata.get("client_timezone")
        loc = metadata.get("client_location")
        input_mode = metadata.get("client_input_mode")
        output_mode = metadata.get("client_output_mode")
        seq = metadata.get("seq")

        turn_id_raw = metadata.get("turn_id")
        trace_id_raw = metadata.get("trace_id")

        return cls(
            session_key=session_key,
            channel=channel,
            chat_id=chat_id,
            sender_id=msg.sender_id,
            message_id=message_id,
            content=msg.content,
            timestamp=msg.timestamp,
            media=list(msg.media),
            is_system=is_system,
            client_timezone=tz if isinstance(tz, str) and tz else None,
            client_location=loc if isinstance(loc, str) and loc else None,
            client_input_mode=input_mode if isinstance(input_mode, str) and input_mode else None,
            client_output_mode=output_mode if isinstance(output_mode, str) and output_mode else None,
            seq=seq if isinstance(seq, int) else None,
            turn_id=turn_id_raw if isinstance(turn_id_raw, str) and turn_id_raw else None,
            trace_id=trace_id_raw if isinstance(trace_id_raw, str) and trace_id_raw else None,
            debug_mode=debug_mode,
        )
