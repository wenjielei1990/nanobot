"""Session-scoped pending confirmation store.

When ``write_item`` needs confirmation it stashes the *already-resolved and
normalized* candidate here under a ``pending_id``; a later ``confirm_pending_item``
pops it and writes it verbatim (no second resolve/normalize → no drift).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from uuid import uuid4


@dataclass
class PendingItem:
    """A resolved, normalized write awaiting user confirmation."""

    subject_entity_id: str
    predicate: str
    value: Any
    value_type: str
    sensitivity: str
    object_entity_id: str | None
    namespace_id: str
    owner_user_id: str
    source_turn_id: str | None = None
    source_item_id: str | None = None
    effective_from: str | None = None
    effective_to: str | None = None
    override_id: str | None = None
    replaces_override_id: str | None = None
    replacement_effective_at: str | None = None


class PendingStore:
    """In-memory pending candidates, scoped by the acting user."""

    def __init__(self) -> None:
        self._items: dict[str, tuple[str, PendingItem]] = {}

    def put(self, candidate: PendingItem, *, actor_user_id: str) -> str:
        pending_id = uuid4().hex[:12]
        self._items[pending_id] = (actor_user_id, candidate)
        return pending_id

    def pop(self, pending_id: str, *, actor_user_id: str) -> PendingItem | None:
        entry = self._items.get(pending_id)
        if entry is None or entry[0] != actor_user_id:  # missing or not the owner
            return None
        del self._items[pending_id]
        return entry[1]
