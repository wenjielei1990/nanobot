"""Internal request model for a single agent turn."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from uuid import uuid4

from nanobot.bus.events import InboundMessage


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
    metadata: dict[str, Any] = field(default_factory=dict)
    is_system: bool = False

    def __post_init__(self) -> None:
        """Ensure request metadata carries a stable canonical user-message id."""
        if not isinstance(self.message_id, str) or not self.message_id:
            self.message_id = f"msg-{uuid4().hex}"

    @classmethod
    def from_inbound(cls, msg: InboundMessage) -> "RuntimeRequest":
        """Normalize a bus envelope into an internal runtime request."""
        metadata = dict(msg.metadata or {})
        raw_message_id = metadata.pop("message_id", None)
        message_id = (
            raw_message_id if isinstance(raw_message_id, str) and raw_message_id else ""
        )

        is_system = msg.channel == "system"
        if is_system:
            channel, chat_id = (
                msg.chat_id.split(":", 1)
                if ":" in msg.chat_id
                else ("cli", msg.chat_id)
            )
            session_key = f"{channel}:{chat_id}"
        else:
            channel = msg.channel
            chat_id = msg.chat_id
            session_key = msg.session_key

        return cls(
            session_key=session_key,
            channel=channel,
            chat_id=chat_id,
            sender_id=msg.sender_id,
            message_id=message_id,
            content=msg.content,
            timestamp=msg.timestamp,
            media=list(msg.media),
            metadata=metadata,
            is_system=is_system,
        )
