"""Session identity model."""

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any


@dataclass
class Session:
    """Lightweight conversation session identity.

    Represents the boundary of one conversation context.  Storage concerns
    (message history, consolidation state) are handled by the active backend
    (memstore or a subclass such as JsonlSession).
    """

    key: str  # channel:chat_id
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    metadata: dict[str, Any] = field(default_factory=dict)
