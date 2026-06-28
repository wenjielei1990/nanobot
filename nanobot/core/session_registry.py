"""Source → session registry.

Maps a stable ``source_id`` (e.g. ``telegram:123``) to the session it is
currently pointed at. The :class:`SessionRouter` consults this so implicit
clients (Telegram, voice) can be switched between sessions with ``/switch``
without the client tracking any state itself.

V1 is in-memory only and resets on restart. Persistence (atomic JSON under the
workspace) and session lifecycle metadata land in a later commit.
"""

from __future__ import annotations


class SessionRegistry:
    """In-memory map of ``source_id`` -> current session id.

    The backend runs on a single asyncio loop, so a plain dict is sufficient
    here; the durable, lock-guarded variant arrives with persistence.
    """

    def __init__(self) -> None:
        self._current: dict[str, str] = {}

    def get(self, source_id: str) -> str | None:
        """Return the session ``source_id`` is currently pointed at, if any."""
        return self._current.get(source_id)

    def set(self, source_id: str, session_id: str) -> None:
        """Point ``source_id`` at ``session_id``."""
        self._current[source_id] = session_id

    def sessions(self) -> set[str]:
        """Return the distinct session ids any source currently points at."""
        return set(self._current.values())
