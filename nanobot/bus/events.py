"""Event types for the message bus."""

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any


@dataclass
class InboundMessage:
    """Message received from a chat channel."""

    channel: str  # telegram, discord, slack, whatsapp
    sender_id: str  # User identifier
    chat_id: str  # Chat/channel identifier
    content: str  # Message text
    timestamp: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    media: list[str] = field(default_factory=list)  # Media URLs
    metadata: dict[str, Any] = field(default_factory=dict)  # Channel-specific data
    session_key_override: str | None = (
        None  # Optional override for thread-scoped sessions
    )

    @property
    def source_id(self) -> str:
        """Stable identifier for where this message came from.

        Derived from ``channel:chat_id`` and decoupled from the session the
        message ultimately joins — the ``SessionRouter`` maps this to an
        ``effective_session_id``.
        """
        return f"{self.channel}:{self.chat_id}"

    @property
    def requested_session_id(self) -> str | None:
        """Session the client explicitly asked for, if any.

        Currently carried by ``session_key_override`` (e.g. the Web UI session
        picker). ``None`` means "let the backend route".
        """
        return self.session_key_override

    @property
    def session_key(self) -> str:
        """Unique key for session identification."""
        return self.session_key_override or f"{self.channel}:{self.chat_id}"


@dataclass
class OutboundMessage:
    """Message to send to a chat channel."""

    channel: str
    chat_id: str
    content: str
    reply_to: str | None = None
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
