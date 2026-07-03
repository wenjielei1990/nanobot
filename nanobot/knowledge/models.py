"""Entity / Fact models and shared constants for the knowledge store."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

# V1 defaults (multi-user columns are reserved but defaulted, see brief §0).
DEFAULT_USER = "default"
DEFAULT_NAMESPACE = "household:default"

# Entity types V1 recognizes (brief §3).
ENTITY_TYPES = ("person", "place", "organization", "household", "custom")

# Fact status lifecycle.
STATUS_ACTIVE = "active"
STATUS_SUPERSEDED = "superseded"
STATUS_DELETED = "deleted"

# Sensitivity levels (write/injection policy keys off these).
SENSITIVITY_LEVELS = ("public", "normal", "private", "secret")


def utcnow() -> str:
    """ISO-8601 UTC timestamp."""
    return datetime.now(timezone.utc).isoformat()


def new_entity_id(entity_type: str) -> str:
    """Generated, stable entity id. The human label lives in aliases/name, not here."""
    return f"{entity_type}:{uuid4().hex[:12]}"


def new_fact_id() -> str:
    return f"fact:{uuid4().hex[:16]}"


@dataclass
class Entity:
    """A stable node in the graph — a person, place, organization, or household.

    Facts hang off entities (as subject or object). The id is generated and
    opaque (e.g. ``person:ab12…``); human labels like "dad" / "妈妈" / "home"
    live in ``aliases`` so the resolver can match them without id collisions.
    """

    id: str
    entity_type: str  # person | place | organization | household | custom
    canonical_name: str = ""  # display name, e.g. "Wenjie Lei", "Home"
    aliases: list[str] = field(default_factory=list)  # match keys: ["dad", "爸爸"]
    description: str = ""
    tags: list[str] = field(default_factory=list)
    status: str = STATUS_ACTIVE  # active | archived
    # Two orthogonal multi-user columns (reserved but defaulted in V1, brief §0):
    #   owner_user_id — WHO wrote/owns this row → attribution + edit/delete rights.
    #   namespace_id  — WHERE it's visible (scope): "household:default" is shared
    #     with the family; "personal:<user>" is private to one person.
    # Both are needed because they diverge: one namespace can hold facts from many
    # owners (dad and mom both write to household:default), and one owner can write
    # to several namespaces. Reads filter by namespace (the privacy boundary);
    # owner drives attribution/permissions. Equal by default in single-user V1.
    owner_user_id: str = DEFAULT_USER
    namespace_id: str = DEFAULT_NAMESPACE
    # Provenance: which turn / source item first created this entity.
    source_turn_id: str | None = None
    source_item_id: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    created_at: str = ""
    updated_at: str = ""


@dataclass
class Fact:
    """One edge/property in the graph, read as a triple.

    Property fact (``object_entity_id`` is None) — a literal attribute::

        subject . predicate = value
        place:home . address.city = "Santa Clara"

    Edge fact (``object_entity_id`` set) — a link to another entity::

        subject --predicate--> object
        person:dad --residence.place--> place:home
    """

    # The entity this fact is ABOUT — the node it hangs off (e.g. place:home,
    # person:dad). Always an entity id, never a raw label.
    subject_entity_id: str
    # Canonical semantic key (e.g. "address.city", "residence.place"). The single
    # source of truth for matching; the LLM-supplied key is resolved to this.
    predicate: str
    # Literal value for a PROPERTY fact ("Santa Clara", "fahrenheit", a list).
    # Left None for an edge fact (the payload is the object instead).
    value: Any = None
    value_type: str = "string"  # string | number | address | date | entity_ref | json | ...
    # For an EDGE fact, the target entity the subject points to (e.g. place:home).
    # None means this is a property fact.
    object_entity_id: str | None = None
    # Server-derived uniqueness slot (single-valued → the predicate; multi-edge →
    # "predicate:object"). Only used for the "≤1 active per slot" constraint;
    # never exposed to the LLM. Set by the store on write.
    slot_key: str = ""
    id: str = ""
    confidence: float = 1.0
    sensitivity: str = "normal"  # public | normal | private | secret
    status: str = STATUS_ACTIVE  # active | superseded | deleted
    # Two orthogonal multi-user columns (reserved but defaulted in V1, brief §0):
    #   owner_user_id — WHO wrote/owns this row → attribution + edit/delete rights.
    #   namespace_id  — WHERE it's visible (scope): "household:default" is shared
    #     with the family; "personal:<user>" is private to one person.
    # Both are needed because they diverge: one namespace can hold facts from many
    # owners (dad and mom both write to household:default), and one owner can write
    # to several namespaces. Reads filter by namespace (the privacy boundary);
    # owner drives attribution/permissions. Equal by default in single-user V1.
    owner_user_id: str = DEFAULT_USER
    namespace_id: str = DEFAULT_NAMESPACE
    # Provenance: which turn / source item this fact came from.
    source_turn_id: str | None = None
    source_item_id: str | None = None
    # Set when this fact replaced a prior active one (the update chain).
    supersedes_fact_id: str | None = None
    valid_from: str | None = None
    valid_to: str | None = None  # set when the fact is superseded/deleted
    metadata: dict[str, Any] = field(default_factory=dict)
    created_at: str = ""
    updated_at: str = ""

    @property
    def is_edge(self) -> bool:
        """True for an edge fact (points to another entity), False for a property."""
        return self.object_entity_id is not None
