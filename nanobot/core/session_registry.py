"""Source → session registry.

Maps a stable ``source_id`` (e.g. ``telegram:123``) to the session it is
currently pointed at. The :class:`SessionRouter` consults this so implicit
clients (Telegram, voice) can be switched between sessions with ``/switch``
without the client tracking any state itself.

When constructed with a ``path`` the map is loaded from that JSON file on start
and atomically rewritten on every mutation (write-through), so a ``/switch``
survives a restart. Without a ``path`` it stays purely in-memory (e.g. tests).
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from loguru import logger

# Canonical filename for the persisted registry; callers join it onto a
# workspace directory to get the full path.
REGISTRY_FILENAME = "session_registry.json"


class SessionRegistry:
    """Map of ``source_id`` -> current session id, optionally persisted.

    The backend runs on a single asyncio loop, so ``set`` never interleaves and
    a plain dict is sufficient. Durability comes from an atomic temp-file +
    rename on each write, which protects against a crash leaving a half-written
    file — not from concurrency.
    """

    def __init__(self, path: Path | None = None) -> None:
        self._path = path
        self._current: dict[str, str] = {}
        if path is not None:
            self._load()

    def get(self, source_id: str) -> str | None:
        """Return the session ``source_id`` is currently pointed at, if any."""
        return self._current.get(source_id)

    def set(self, source_id: str, session_id: str) -> None:
        """Point ``source_id`` at ``session_id`` and persist (if path-backed)."""
        self._current[source_id] = session_id
        self._persist()

    def sessions(self) -> set[str]:
        """Return the distinct session ids any source currently points at."""
        return set(self._current.values())

    def _load(self) -> None:
        """Load the source→session map, tolerating a missing/corrupt file."""
        assert self._path is not None
        if not self._path.exists():
            return
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
            sources = data.get("sources", {})
            self._current = {str(k): str(v) for k, v in sources.items()}
        except (OSError, ValueError) as exc:
            # ValueError covers json.JSONDecodeError. Start empty rather than
            # letting a bad file block startup.
            logger.warning("Ignoring unreadable session registry {}: {}", self._path, exc)

    def _persist(self) -> None:
        """Atomically write the map: temp file in the same dir, then rename.

        ``os.replace`` is an atomic rename on the same filesystem, so a reader
        (or the next startup) only ever sees the old or new complete file.
        """
        if self._path is None:
            return
        self._path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps({"sources": self._current}, ensure_ascii=False, indent=2)
        tmp = self._path.with_name(f"{self._path.name}.tmp")
        tmp.write_text(payload, encoding="utf-8")
        os.replace(tmp, self._path)
