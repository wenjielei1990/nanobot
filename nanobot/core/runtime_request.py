"""Internal request model for a single agent turn."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from nanobot.bus.events import InboundMessage


@dataclass
class RuntimeRequest:
    """Canonical internal input for AgentLoop and query preflight."""

    session_key: str
    channel: str
    chat_id: str
    sender_id: str
    content: str
    timestamp: datetime
    media: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)
    is_system: bool = False

    @classmethod
    def from_inbound(cls, msg: InboundMessage) -> "RuntimeRequest":
        """Normalize a bus envelope into an internal runtime request."""
        is_system = msg.channel == "system"
        if is_system:
            channel, chat_id = (
                msg.chat_id.split(":", 1) if ":" in msg.chat_id else ("cli", msg.chat_id)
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
            content=msg.content,
            timestamp=msg.timestamp,
            media=list(msg.media),
            metadata=dict(msg.metadata or {}),
            is_system=is_system,
        )
