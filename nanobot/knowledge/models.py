"""Entity / KnowledgeItem models and shared constants for the knowledge store."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from secrets import randbelow
from typing import Any
from uuid import uuid4

# V1 defaults (multi-user columns are reserved but defaulted, see brief §0).
DEFAULT_USER = "default"
DEFAULT_NAMESPACE = "household:default"

# KnowledgeItem status lifecycle.
STATUS_ACTIVE = "active"
STATUS_SUPERSEDED = "superseded"
STATUS_DELETED = "deleted"

# Sensitivity levels (write/injection policy keys off these).
SENSITIVITY_LEVELS = ("public", "normal", "private", "secret")


def utcnow() -> str:
    """ISO-8601 UTC timestamp."""
    return datetime.now(timezone.utc).isoformat()


def new_entity_id() -> str:
    """Return an opaque 18-digit ID whose value carries no entity semantics."""
    return str(100_000_000_000_000_000 + randbelow(900_000_000_000_000_000))


def new_item_id() -> str:
    return f"item:{uuid4().hex[:16]}"


def new_relation_id() -> str:
    return f"relation:{uuid4().hex[:16]}"


def new_change_id() -> str:
    return f"change:{uuid4().hex[:16]}"


@dataclass
class Entity:
    """A stable typed node in the graph.

    Knowledge items hang off entities (as subject or object). The id is generated and
    opaque decimal string (e.g. ``731894205617438021``); human labels like "dad" /
    "妈妈" / "home" live in ``aliases`` so the resolver can match them without id
    collisions. Entity type is stored only in ``entity_type``.
    """

    id: str
    entity_type: str
    canonical_name: str = ""  # display name, e.g. "Example Parent", "Home"
    aliases: list[str] = field(default_factory=list)  # match keys: ["dad", "爸爸"]
    description: str = ""
    summary: str = ""
    summary_updated_at: str | None = None
    summary_source_change_id: str | None = None
    properties: dict[str, dict[str, Any]] = field(default_factory=dict)
    tags: list[str] = field(default_factory=list)
    status: str = STATUS_ACTIVE  # active | archived
    # Two orthogonal multi-user columns (reserved but defaulted in V1, brief §0):
    #   owner_user_id — WHO wrote/owns this row → attribution + edit/delete rights.
    #   namespace_id  — WHERE it's visible (scope): "household:default" is shared
    #     with the family; "personal:<user>" is private to one person.
    # Both are needed because they diverge: one namespace can hold items from many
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
class KnowledgeItem:
    """One edge/property in the graph, read as a triple.

    Property item (``object_entity_id`` is None) — a literal attribute::

        subject . predicate = value
        731894205617438021 . address.city = "Example City"

    Relation item (``object_entity_id`` set) — a link to another entity::

        subject --predicate--> object
        428105973624901557 --residence.place--> 731894205617438021
    """

    # The entity this item is ABOUT. Always an opaque entity id, never a raw label.
    subject_entity_id: str
    # Canonical semantic key (e.g. "address.city", "residence.place"). The single
    # source of truth for matching; the LLM-supplied key is resolved to this.
    predicate: str
    # Literal value for a PROPERTY item ("Example City", "fahrenheit", a list).
    # Left None for a relation item (the payload is the object instead).
    value: Any = None
    value_type: str = (
        "string"  # string | number | address | date | entity_ref | json | ...
    )
    # For a RELATION item, the opaque target entity id.
    # None means this is a property item.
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
    # Both are needed because they diverge: one namespace can hold items from many
    # owners (dad and mom both write to household:default), and one owner can write
    # to several namespaces. Reads filter by namespace (the privacy boundary);
    # owner drives attribution/permissions. Equal by default in single-user V1.
    owner_user_id: str = DEFAULT_USER
    namespace_id: str = DEFAULT_NAMESPACE
    # Provenance: which turn / source item this knowledge item came from.
    source_turn_id: str | None = None
    source_item_id: str | None = None
    # Set when this item replaced a prior active one (the update chain).
    supersedes_item_id: str | None = None
    valid_from: str | None = None
    valid_to: str | None = None  # set when the item is superseded/deleted
    metadata: dict[str, Any] = field(default_factory=dict)
    created_at: str = ""
    updated_at: str = ""

    @property
    def is_edge(self) -> bool:
        """True for a relation item (points to another entity), False for a property."""
        return self.object_entity_id is not None


@dataclass
class EntityTypeRecord:
    """A curated or learned entity type registry row."""

    entity_type: str
    namespace_id: str = DEFAULT_NAMESPACE
    tier: str = "curated"  # curated | learned
    owner_user_id: str | None = DEFAULT_USER
    description: str = ""
    aliases: list[str] = field(default_factory=list)
    status: str = "active"  # active | archived | deprecated
    source_turn_id: str | None = None
    source_item_id: str | None = None
    created_at: str = ""


@dataclass
class PredicateRecord:
    """A predicate registry row.

    Curated predicates are seeded from code into SQLite so tools can expose the
    current inventory to the model. Learned predicates are registered when the
    Agent explicitly declares a new semantic key before first use.
    """

    predicate: str
    namespace_id: str = DEFAULT_NAMESPACE
    tier: str = "curated"  # curated | learned
    owner_user_id: str | None = DEFAULT_USER
    value_type: str = "string"
    cardinality: str = "single_property"
    default_sensitivity: str = "normal"
    values: list[str] = field(default_factory=list)
    aliases: list[str] = field(default_factory=list)
    description: str = ""
    examples: list[str] = field(default_factory=list)
    inverse_predicate: str | None = None
    auto_inverse: bool = False
    created_at: str = ""
    source_turn_id: str | None = None


@dataclass
class KnowledgeChange:
    """Append-only history row for current-view knowledge mutations."""

    id: str
    target_type: str  # entity_property | relation
    target_id: str
    operation: str  # set | delete
    key: str
    reason: str | None = None
    before: Any = None
    after: Any = None
    source_turn_id: str | None = None
    source_item_id: str | None = None
    actor_user_id: str | None = None
    created_at: str = ""
