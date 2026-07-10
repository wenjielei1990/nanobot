"""Turn-scoped debug trace model."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any


@dataclass
class TurnTrace:
    """Structured observability record for a single agent turn."""

    session_key: str
    channel: str
    chat_id: str
    turn_id: str | None = None
    trace_id: str | None = None
    created_at: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )
    request: dict[str, Any] = field(default_factory=dict)
    request_summary: str = ""
    routing: dict[str, Any] | None = None
    preflight: dict[str, Any] = field(default_factory=dict)
    assembled_context: dict[str, Any] = field(default_factory=dict)
    provider_calls: list[dict[str, Any]] = field(default_factory=list)
    tool_steps: list[dict[str, Any]] = field(default_factory=list)
    retrieval: list[dict[str, Any]] = field(default_factory=list)
    retrieval_summary: dict[str, Any] = field(default_factory=dict)
    final_event: dict[str, Any] | None = None
    errors: list[str] = field(default_factory=list)
    completed: bool = False
    memory_ingest: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        """Render the trace as a plain dict."""
        return asdict(self)
