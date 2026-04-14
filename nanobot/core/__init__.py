"""Core contracts for modular agent architecture."""

from nanobot.core.contracts import (
    ConsolidationState,
    ContextAssembler,
    MemoryBackend,
    MemoryCapabilities,
    MemoryItem,
    MemoryRetrievalPlan,
    MemoryRetrievalPlanner,
    QuerySketch,
    ReferenceSearcher,
    ReferenceSearchPlan,
    ReferenceSearchPlanner,
    ReferenceSnippet,
    SessionStore,
    TranscriptStore,
)
from nanobot.core.runtime_request import RuntimeRequest
from nanobot.core.runtime_messages import MessageNormalizer, RuntimeMessage
from nanobot.core.runtime_events import RuntimeEvent, RuntimeEventNormalizer
from nanobot.core.trace_manager import TraceManager
from nanobot.core.turn_trace import TurnTrace
from nanobot.core.trace_collector import TraceCollector

__all__ = [
    "ContextAssembler",
    "ConsolidationState",
    "MessageNormalizer",
    "MemoryBackend",
    "MemoryCapabilities",
    "MemoryItem",
    "MemoryRetrievalPlan",
    "MemoryRetrievalPlanner",
    "QuerySketch",
    "ReferenceSearcher",
    "ReferenceSearchPlan",
    "ReferenceSearchPlanner",
    "ReferenceSnippet",
    "RuntimeEvent",
    "RuntimeEventNormalizer",
    "RuntimeRequest",
    "RuntimeMessage",
    "SessionStore",
    "TraceCollector",
    "TraceManager",
    "TranscriptStore",
    "TurnTrace",
]
