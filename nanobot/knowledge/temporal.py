"""Temporal knowledge models and canonical UTC normalization."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from nanobot.knowledge.models import DEFAULT_NAMESPACE, DEFAULT_USER, KnowledgeItem

CANONICAL_UTC_FORMAT = "%Y-%m-%dT%H:%M:%S.%fZ"
TEMPORAL_SOURCE = "temporal_override"


def canonical_utc(value: str | datetime | None = None) -> str:
    """Return a timezone-aware instant in fixed-width canonical UTC format.

    String inputs must include an explicit UTC offset. Rejecting naive values is
    deliberate: lexical comparisons in SQLite are correct only after every
    effective timestamp has been normalized to the same representation.
    """
    if value is None:
        parsed = datetime.now(timezone.utc)
    elif isinstance(value, datetime):
        parsed = value
    else:
        text = str(value).strip()
        if not text:
            raise ValueError("timestamp must not be empty")
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError(f"invalid ISO timestamp: {value!r}") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("timestamp must include an explicit UTC offset")
    return parsed.astimezone(timezone.utc).strftime(CANONICAL_UTC_FORMAT)


def new_override_id() -> str:
    return f"override:{uuid4().hex[:16]}"


@dataclass
class TemporalOverride:
    """One bounded property or relation layered over the baseline current view."""

    subject_entity_id: str
    predicate: str
    kind: str  # property | relation
    effective_from: str
    effective_to: str
    value: Any = None
    object_entity_id: str | None = None
    slot_key: str = ""
    id: str = ""
    sensitivity: str = "normal"
    owner_user_id: str = DEFAULT_USER
    namespace_id: str = DEFAULT_NAMESPACE
    source_turn_id: str | None = None
    source_item_id: str | None = None
    created_at: str = ""
    updated_at: str = ""

    def to_item(self, *, value_type: str) -> KnowledgeItem:
        """Project this row into the existing item-shaped read model."""
        return KnowledgeItem(
            id=self.id,
            subject_entity_id=self.subject_entity_id,
            predicate=self.predicate,
            slot_key=self.slot_key,
            value=self.value,
            value_type=value_type,
            object_entity_id=self.object_entity_id,
            sensitivity=self.sensitivity,
            owner_user_id=self.owner_user_id,
            namespace_id=self.namespace_id,
            source_turn_id=self.source_turn_id,
            source_item_id=self.source_item_id,
            metadata={
                "source": TEMPORAL_SOURCE,
                "override_id": self.id,
                "effective_from": self.effective_from,
                "effective_to": self.effective_to,
            },
            created_at=self.created_at,
            updated_at=self.updated_at,
        )

    def snapshot(self) -> dict[str, Any]:
        """Return the complete changelog snapshot required for history replay."""
        return {
            "id": self.id,
            "namespace_id": self.namespace_id,
            "owner_user_id": self.owner_user_id,
            "kind": self.kind,
            "subject_entity_id": self.subject_entity_id,
            "predicate": self.predicate,
            "slot_key": self.slot_key,
            "value_json": self.value,
            "object_entity_id": self.object_entity_id,
            "sensitivity": self.sensitivity,
            "effective_from": self.effective_from,
            "effective_to": self.effective_to,
            "source_turn_id": self.source_turn_id,
            "source_item_id": self.source_item_id,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


@dataclass(frozen=True)
class TemporalMutationResult:
    """Storage-level outcome for cancellation or early termination."""

    status: str  # cancelled | ended_early | already_expired | not_found
    override: TemporalOverride | None = None
    message: str = ""
