"""Core contracts for modular agent architecture."""

from nanobot.core.contracts import (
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
    TurnIngestStats,
)
from nanobot.core.runtime_events import RuntimeEvent, RuntimeEventNormalizer
from nanobot.core.runtime_messages import MessageNormalizer, RuntimeMessage
from nanobot.core.runtime_request import RuntimeRequest
from nanobot.core.trace_collector import TraceCollector
from nanobot.core.trace_manager import TraceManager
from nanobot.core.turn_compression_trace import TurnCompressionTrace
from nanobot.core.turn_compression_trace_store import TurnCompressionTraceStore
from nanobot.core.turn_trace import TurnTrace

__all__ = [
    "ContextAssembler",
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
    "TurnIngestStats",
    "TurnCompressionTrace",
    "TurnCompressionTraceStore",
    "RuntimeEvent",
    "RuntimeEventNormalizer",
    "RuntimeRequest",
    "RuntimeMessage",
    "TraceCollector",
    "TraceManager",
    "TurnTrace",
]
