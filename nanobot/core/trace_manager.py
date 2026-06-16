"""Lifecycle helpers for turn-scoped debug trace collection."""

from __future__ import annotations

import os
from collections import deque
from pathlib import Path
from uuid import uuid4

from loguru import logger

from nanobot.core.json_trace_store import JsonTraceStore
from nanobot.core.runtime_events import RuntimeEvent
from nanobot.core.runtime_request import RuntimeRequest
from nanobot.core.trace_collector import TraceCollector
from nanobot.core.turn_trace import TurnTrace


class TraceManager:
    """Own trace enablement, ids, and recent-trace storage."""

    def __init__(
        self,
        *,
        max_recent: int = 100,
        trace_store: JsonTraceStore | None = None,
        workspace: Path | None = None,
    ) -> None:
        self._recent_traces: deque[TurnTrace] = deque(maxlen=max_recent)
        self._trace_store = trace_store or (
            JsonTraceStore(workspace) if workspace is not None else None
        )

    @staticmethod
    def _trace_debug_enabled(request: RuntimeRequest) -> bool:
        """Whether structured turn tracing is enabled for this request."""
        if "debug_mode" in request.metadata:
            raw = request.metadata.get("debug_mode")
            if raw is True:
                return True
            if raw is False or raw is None:
                return False
            if isinstance(raw, str):
                return raw.strip().lower() not in {"", "off", "false", "0"}
            return bool(raw)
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
        trace_id = request.metadata.get("trace_id", "?")
        logger.debug(
            "TraceManager.start: enabled={}, trace_id={}, debug_mode={}",
            enabled,
            trace_id,
            request.metadata.get("debug_mode"),
        )
        return TraceCollector(request, enabled=enabled)

    def record_error(self, collector: TraceCollector, error: str) -> None:
        """Record a turn-scoped error on the collector."""
        collector.record_error(error)

    def finish(self, collector: TraceCollector, event: RuntimeEvent) -> None:
        """Finalize a trace with its final event and persist it in memory and on disk."""
        collector.record_final_event(event)
        trace = collector.build()
        if trace is not None:
            self._recent_traces.append(trace)
            if self._trace_store is not None:
                try:
                    path = self._trace_store.save(trace)
                    logger.debug(
                        "TraceManager.finish: persisted trace_id={} to {}",
                        trace.trace_id,
                        path,
                    )
                except Exception as exc:
                    logger.warning(
                        "TraceManager.finish: failed to persist trace_id={}: {}",
                        trace.trace_id,
                        exc,
                    )
            logger.debug(
                "TraceManager.finish: stored trace_id={} (total={})",
                trace.trace_id,
                len(self._recent_traces),
            )
        else:
            logger.debug("TraceManager.finish: trace not stored (collection disabled)")

    def get_recent_traces(self, *, limit: int | None = None) -> list[TurnTrace]:
        """Return recent collected turn traces, newest first."""
        traces = list(self._recent_traces)
        traces.reverse()
        return traces[:limit] if limit is not None else traces

    def get_trace(self, session_key: str, trace_id: str) -> TurnTrace | None:
        """Return a specific trace by session and trace id, if present."""
        for trace in reversed(self._recent_traces):
            if trace.session_key == session_key and trace.trace_id == trace_id:
                return trace

        if self._trace_store is not None:
            stored = self._trace_store.get(session_key, trace_id)
            if stored is not None:
                return stored

        stored_ids = [f"{t.session_key}:{t.trace_id}" for t in self._recent_traces]
        logger.debug(
            "TraceManager.get_trace: {}/{} not found among {} stored traces: {}",
            session_key,
            trace_id,
            len(stored_ids),
            stored_ids[-5:] if stored_ids else "[]",
        )
        return None
