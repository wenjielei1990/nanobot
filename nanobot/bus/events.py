"""Event types for the message bus."""

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any


@dataclass
class InboundMessage:
    """Message received from a chat channel."""

    channel: str  # integration this came through: telegram, voice, ws, cli, system
    chat_id: str  # conversation id within the channel (source_id = channel:chat_id)
    sender_id: str  # user identifier

    content: str  # message text
    timestamp: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    media: list[str] = field(default_factory=list)  # Media URLs
    metadata: dict[str, Any] = field(default_factory=dict)  # Channel-specific data

    # Session the client explicitly asked for (e.g. a Web UI session picker);
    # None means "let the backend route" (Telegram/voice).
    requested_session_id: str | None = None

    @property
    def source_id(self) -> str:
        """Stable identifier for where this message came from.

        Derived from ``channel:chat_id`` and decoupled from the session the
        message ultimately joins — the ``SessionRouter`` maps this to an
        ``effective_session_id``.
        """
        return f"{self.channel}:{self.chat_id}"


@dataclass
class OutboundMessage:
    """Message to send to a chat channel."""

    channel: str
    chat_id: str
    content: str
    media: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def destination_id(self) -> str:
        """Endpoint this reply is addressed to: ``channel:chat_id``.

        This equals the originating request's ``source_id`` (the reply's
        destination is the request's source). The WS gateway maps it back to the
        connection the source is currently on.
        """
        return f"{self.channel}:{self.chat_id}"
