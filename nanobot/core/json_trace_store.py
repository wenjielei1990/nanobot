"""File-backed persistence for structured debug turn traces."""

from __future__ import annotations

import json
import shutil
from collections import deque
from pathlib import Path

from loguru import logger

from nanobot.core.turn_trace import TurnTrace
from nanobot.utils.helpers import ensure_dir, safe_filename


class JsonTraceStore:
    """Persist structured debug traces under the workspace-local debug tree."""

    def __init__(self, workspace: Path):
        self.workspace = workspace
        self.traces_dir = ensure_dir(self.workspace / "debug" / "turn_traces")

    def _get_session_dir(self, session_key: str) -> Path:
        """Return the per-session directory for persisted traces."""
        safe_key = safe_filename(session_key.replace(":", "_"))
        return self.traces_dir / safe_key

    def _get_trace_path(self, session_key: str, trace_id: str) -> Path:
        """Return the JSON file path for one persisted trace."""
        safe_trace_id = safe_filename(trace_id)
        return self._get_session_dir(session_key) / f"{safe_trace_id}.json"

    def _get_index_path(self, session_key: str) -> Path:
        """Return the append-only recent-trace index path for one session."""
        return self._get_session_dir(session_key) / "index.jsonl"

    @staticmethod
    def _read_trace_data(path: Path) -> dict[str, object] | None:
        """Read one persisted trace JSON payload."""
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception as e:
            logger.warning("Failed to load trace data from {}: {}", path, e)
            return None
        if not isinstance(data, dict):
            logger.warning("Invalid trace payload in {}: expected object root", path)
            return None
        return data

    @staticmethod
    def _build_summary(data: dict[str, object]) -> dict[str, object]:
        """Render a lightweight summary payload for recent-trace listing."""
        errors = data.get("errors")
        error_count = len(errors) if isinstance(errors, list) else 0
        return {
            "trace_id": data.get("trace_id"),
            "turn_id": data.get("turn_id"),
            "session_key": data.get("session_key"),
            "created_at": data.get("created_at"),
            "request_summary": data.get("request_summary") or "",
            "completed": bool(data.get("completed")),
            "error_count": error_count,
        }

    @classmethod
    def _build_summary_from_trace(cls, trace: TurnTrace) -> dict[str, object]:
        """Render the persisted list/index summary for one trace."""
        return cls._build_summary(trace.to_dict())

    def list_recent(
        self,
        *,
        session_key: str,
        limit: int = 50,
    ) -> list[dict[str, object]]:
        """List the most recent persisted trace summaries in chronological order."""
        if not isinstance(session_key, str) or not session_key:
            raise ValueError("session_key is required for trace listing")
        if limit <= 0:
            return []

        index_path = self._get_index_path(session_key)
        if not index_path.exists():
            return []

        recent_items: deque[dict[str, object]] = deque(maxlen=limit)
        try:
            with open(index_path, encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    data = json.loads(line)
                    if not isinstance(data, dict):
                        logger.warning(
                            "Invalid trace index payload in {}: expected object row",
                            index_path,
                        )
                        continue
                    recent_items.append(data)
        except Exception as e:
            logger.warning(
                "Failed to read trace index for session {} from {}: {}",
                session_key,
                index_path,
                e,
            )
            return []

        return list(recent_items)

    def save(self, trace: TurnTrace) -> Path:
        """Persist a single trace as a JSON file and return its path."""
        if not isinstance(trace.trace_id, str) or not trace.trace_id:
            raise ValueError("trace.trace_id is required for persisted traces")

        path = self._get_trace_path(trace.session_key, trace.trace_id)
        ensure_dir(path.parent)

        tmp_path = path.with_suffix(f"{path.suffix}.tmp")
        payload = json.dumps(trace.to_dict(), ensure_ascii=False, indent=2)
        tmp_path.write_text(payload, encoding="utf-8")
        tmp_path.replace(path)

        index_path = self._get_index_path(trace.session_key)
        with open(index_path, "a", encoding="utf-8") as f:
            f.write(
                json.dumps(self._build_summary_from_trace(trace), ensure_ascii=False)
                + "\n"
            )
        return path

    def get(self, session_key: str, trace_id: str) -> TurnTrace | None:
        """Load one persisted trace by session and trace id."""
        path = self._get_trace_path(session_key, trace_id)
        if not path.exists():
            return None

        data = self._read_trace_data(path)
        if data is None:
            return None

        try:
            return TurnTrace(**data)
        except Exception as e:
            logger.warning(
                "Failed to decode trace {} for session {} from {}: {}",
                trace_id,
                session_key,
                path,
                e,
            )
            return None

    def delete_session(self, session_key: str) -> bool:
        """Delete all persisted trace artifacts for one session."""
        session_dir = self._get_session_dir(session_key)
        if not session_dir.exists():
            return False
        shutil.rmtree(session_dir)
        return True
