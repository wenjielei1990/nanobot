"""Source → session routing.

Separates two concepts that ``session_key`` historically conflated:

* **source_id** — where a message came from (the entry point / contact), e.g.
  ``telegram:<chat_id>``, ``voice:main``, ``web:<browser_id>``.
* **effective_session_id** — which conversation context the message joins.

``SessionRouter.resolve`` maps ``(source_id, requested_session_id)`` to the
``effective_session_id`` the rest of the backend (session lock, trace, memory,
context assembly) keys on.

V1 is intentionally identity-preserving: an explicit ``requested_session_id``
wins, otherwise the ``source_id`` is used as-is. A later revision will add a
``SessionRegistry`` so implicit clients (Telegram, voice) can share a default
session and switch with ``/switch``.
"""

from __future__ import annotations


class SessionRouter:
    """Resolve the effective session for an inbound message.

    The router is the single place that decides which conversation context a
    message joins, so source identity and session identity can evolve
    independently.
    """

    def resolve(
        self,
        source_id: str,
        requested_session_id: str | None = None,
    ) -> str:
        """Return the effective session id for ``source_id``.

        Decision order:

        1. An explicit ``requested_session_id`` (e.g. a Web UI session picker)
           always wins.
        2. Otherwise fall back to ``source_id`` itself.

        This preserves today's behavior, where the session key is just
        ``session_key_override or f"{channel}:{chat_id}"``.
        """
        if requested_session_id:
            return requested_session_id
        return source_id
