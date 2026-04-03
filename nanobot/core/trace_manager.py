"""Lifecycle helpers for turn-scoped debug trace collection."""

from __future__ import annotations

import os
from collections import deque
from uuid import uuid4

from nanobot.core.runtime_events import RuntimeEvent
from nanobot.core.runtime_request import RuntimeRequest
from nanobot.core.trace_collector import TraceCollector
from nanobot.core.turn_trace import TurnTrace


class TraceManager:
    """Own trace enablement, ids, and recent-trace storage."""

    def __init__(self, *, max_recent: int = 100) -> None:
        self._recent_traces: deque[TurnTrace] = deque(maxlen=max_recent)

    @staticmethod
    def _trace_debug_enabled(request: RuntimeRequest) -> bool:
        """Whether structured turn tracing is enabled for this request."""
        raw = request.metadata.get("debug_mode")
        if raw is True:
            return True
        if isinstance(raw, str) and raw.strip().lower() not in {"", "off", "false", "0"}:
            return True
        env = os.environ.get("NANOBOT_DEBUG_TRACE", "").strip().lower()
        return env not in {"", "0", "false", "off"}

    @staticmethod
    def _ensure_request_trace_metadata(request: RuntimeRequest) -> None:
        """Populate turn/trace ids when trace collection is enabled."""
        if not isinstance(request.metadata.get("turn_id"), str):
            request.metadata["turn_id"] = f"turn-{uuid4().hex}"
        if not isinstance(request.metadata.get("trace_id"), str):
            request.metadata["trace_id"] = f"trace-{uuid4().hex}"

    def start(self, request: RuntimeRequest) -> TraceCollector:
        """Create a collector for a request, enabling it when configured."""
        enabled = self._trace_debug_enabled(request)
        if enabled:
            self._ensure_request_trace_metadata(request)
        return TraceCollector(request, enabled=enabled)

    def record_error(self, collector: TraceCollector, error: str) -> None:
        """Record a turn-scoped error on the collector."""
        collector.record_error(error)

    def finish(self, collector: TraceCollector, event: RuntimeEvent) -> None:
        """Finalize a trace with its final event and persist it in memory."""
        collector.record_final_event(event)
        trace = collector.build()
        if trace is not None:
            self._recent_traces.append(trace)

    def get_recent_traces(self, *, limit: int | None = None) -> list[TurnTrace]:
        """Return recent collected turn traces, newest first."""
        traces = list(self._recent_traces)
        traces.reverse()
        return traces[:limit] if limit is not None else traces

    def get_trace(self, trace_id: str) -> TurnTrace | None:
        """Return a specific trace by trace_id, if present."""
        for trace in reversed(self._recent_traces):
            if trace.trace_id == trace_id:
                return trace
        return None
