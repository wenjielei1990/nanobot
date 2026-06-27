"""Source → session routing.

Separates two concepts that ``session_key`` historically conflated:

* **source_id** — where a message came from (the entry point / contact), e.g.
  ``telegram:<chat_id>``, ``voice:main``, ``web:<browser_id>``.
* **effective_session_id** — which conversation context the message joins.

``SessionRouter.resolve`` maps ``(source_id, requested_session_id)`` to the
``effective_session_id`` the rest of the backend (session lock, trace, memory,
context assembly) keys on.

It consults a :class:`SessionRegistry` so implicit clients (Telegram, voice)
can be pointed at a session with ``/switch``. Sources whose channel is in
``shared_channels`` default to one shared ``default_session`` (so the same owner
reaching the assistant from Telegram or voice lands in the same context);
every other source stays isolated under its own ``source_id``.
"""

from __future__ import annotations

from nanobot.core.session_registry import SessionRegistry

# Channels whose sources share one assistant context by default. These are the
# "implicit" remote entry points: the same owner reaches the assistant from
# each, so with no explicit/registry session they collapse onto one session.
SHARED_SESSION_CHANNELS = frozenset({"telegram", "voice"})
DEFAULT_SHARED_SESSION = "personal:main"


class SessionRouter:
    """Resolve the effective session for an inbound message.

    The router is the single place that decides which conversation context a
    message joins, so source identity and session identity can evolve
    independently.
    """

    def __init__(
        self,
        registry: SessionRegistry | None = None,
        *,
        shared_channels: frozenset[str] | set[str] | None = None,
        default_session: str = DEFAULT_SHARED_SESSION,
    ) -> None:
        self._registry = registry
        self._shared_channels = frozenset(shared_channels or ())
        self._default_session = default_session

    def resolve(
        self,
        source_id: str,
        requested_session_id: str | None = None,
    ) -> str:
        """Return the effective session id for ``source_id``.

        Decision order:

        1. An explicit ``requested_session_id`` (e.g. a Web UI session picker)
           always wins.
        2. Otherwise the session the registry currently points ``source_id`` at.
        3. Otherwise the shared ``default_session`` when the source's channel is
           in ``shared_channels``.
        4. Otherwise fall back to ``source_id`` itself (per-source isolation).

        With ``shared_channels`` empty and the registry empty this preserves the
        legacy ``session_key_override or f"{channel}:{chat_id}"`` behavior.
        """
        if requested_session_id:
            return requested_session_id
        if self._registry is not None:
            current = self._registry.get(source_id)
            if current:
                return current
        channel = source_id.split(":", 1)[0]
        if channel in self._shared_channels:
            return self._default_session
        return source_id
