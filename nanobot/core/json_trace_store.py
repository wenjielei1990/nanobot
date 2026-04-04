"""File-backed persistence for structured debug turn traces."""

from __future__ import annotations

import json
from pathlib import Path

from loguru import logger

from nanobot.core.turn_trace import TurnTrace
from nanobot.utils.helpers import ensure_dir, safe_filename


class JsonTraceStore:
    """Persist structured debug traces under the workspace-local debug tree."""

    def __init__(self, workspace: Path):
        self.workspace = workspace
        self.traces_dir = ensure_dir(self.workspace / ".nanobot" / "debug" / "traces")

    def _get_session_dir(self, session_key: str) -> Path:
        """Return the per-session directory for persisted traces."""
        safe_key = safe_filename(session_key.replace(":", "_"))
        return self.traces_dir / safe_key

    def _get_trace_path(self, session_key: str, trace_id: str) -> Path:
        """Return the JSON file path for one persisted trace."""
        safe_trace_id = safe_filename(trace_id)
        return self._get_session_dir(session_key) / f"{safe_trace_id}.json"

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
        return path

    def get(self, session_key: str, trace_id: str) -> TurnTrace | None:
        """Load one persisted trace by session and trace id."""
        path = self._get_trace_path(session_key, trace_id)
        if not path.exists():
            return None

        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return TurnTrace(**data)
        except Exception as e:
            logger.warning(
                "Failed to load trace {} for session {} from {}: {}",
                trace_id, session_key, path, e,
            )
            return None
