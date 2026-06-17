"""File-backed persistence for TurnCompressionTrace records."""

from __future__ import annotations

import json
from collections import deque
from pathlib import Path

from loguru import logger

from nanobot.core.turn_compression_trace import TurnCompressionTrace
from nanobot.utils.helpers import ensure_dir, safe_filename


class TurnCompressionTraceStore:
    """Persist TurnCompressionTrace records under the workspace debug tree.

    Directory layout:
        debug/memory_traces/turn_compression/<session_key>/
            <compression_id>.json   ← full trace including prompt + LLM output
            index.jsonl             ← lightweight summary rows for listing
    """

    def __init__(self, workspace: Path) -> None:
        self.workspace = workspace
        self.traces_dir = ensure_dir(
            self.workspace / "debug" / "memory_traces" / "turn_compression"
        )

    def _get_session_dir(self, session_key: str) -> Path:
        safe_key = safe_filename(session_key.replace(":", "_"))
        return self.traces_dir / safe_key

    def _get_trace_path(self, session_key: str, compression_id: str) -> Path:
        safe_id = safe_filename(compression_id)
        return self._get_session_dir(session_key) / f"{safe_id}.json"

    def _get_index_path(self, session_key: str) -> Path:
        return self._get_session_dir(session_key) / "index.jsonl"

    @staticmethod
    def _build_summary(trace: TurnCompressionTrace) -> dict[str, object]:
        return {
            "compression_id": trace.compression_id,
            "session_key": trace.session_key,
            "started_at": trace.started_at,
            "finished_at": trace.finished_at,
            "target_turn_count": len(trace.target_turns),
            "produced_item_count": len(trace.produced_items),
            "success": trace.success,
            "latency_ms": trace.latency_ms,
        }

    def save(self, trace: TurnCompressionTrace) -> Path:
        """Persist a single TurnCompressionTrace and update the session index."""
        path = self._get_trace_path(trace.session_key, trace.compression_id)
        ensure_dir(path.parent)

        tmp_path = path.with_suffix(f"{path.suffix}.tmp")
        tmp_path.write_text(
            json.dumps(trace.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8"
        )
        tmp_path.replace(path)

        index_path = self._get_index_path(trace.session_key)
        with open(index_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(self._build_summary(trace), ensure_ascii=False) + "\n")
        return path

    def get(self, session_key: str, compression_id: str) -> TurnCompressionTrace | None:
        """Load one persisted trace by session and compression id."""
        path = self._get_trace_path(session_key, compression_id)
        if not path.exists():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception as e:
            logger.warning("Failed to load compression trace from {}: {}", path, e)
            return None
        if not isinstance(data, dict):
            return None
        try:
            return TurnCompressionTrace(**data)
        except Exception as e:
            logger.warning(
                "Failed to decode compression trace {}/{}: {}",
                session_key,
                compression_id,
                e,
            )
            return None

    def list_recent(
        self,
        *,
        session_key: str,
        limit: int = 50,
    ) -> list[dict[str, object]]:
        """Return lightweight summaries from the session index, oldest-first."""
        if not session_key:
            raise ValueError("session_key is required")
        if limit <= 0:
            return []

        index_path = self._get_index_path(session_key)
        if not index_path.exists():
            return []

        recent: deque[dict[str, object]] = deque(maxlen=limit)
        try:
            with open(index_path, encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    data = json.loads(line)
                    if isinstance(data, dict):
                        recent.append(data)
        except Exception as e:
            logger.warning(
                "Failed to read compression trace index for {}: {}", session_key, e
            )
            return []

        return list(recent)
