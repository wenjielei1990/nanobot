"""Core contracts for modular agent architecture."""

from nanobot.core.contracts import (
    ConsolidationState,
    ContextAssembler,
    MemoryBackend,
    MemoryCapabilities,
    MemoryItem,
    MemoryQuery,
    MemoryQueryPlanner,
    SessionStore,
    TranscriptStore,
)
from nanobot.core.runtime_request import RuntimeRequest
from nanobot.core.runtime_messages import MessageNormalizer, RuntimeMessage
from nanobot.core.runtime_events import RuntimeEvent, RuntimeEventNormalizer

__all__ = [
    "ContextAssembler",
    "ConsolidationState",
    "MessageNormalizer",
    "MemoryBackend",
    "MemoryCapabilities",
    "MemoryItem",
    "MemoryQuery",
    "MemoryQueryPlanner",
    "RuntimeEvent",
    "RuntimeEventNormalizer",
    "RuntimeRequest",
    "RuntimeMessage",
    "SessionStore",
    "TranscriptStore",
]
