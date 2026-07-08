"""Personal knowledge store — typed entities + property/edge facts.

A structured, graph-ready knowledge layer alongside transcript and memstore
(see docs/memory/personal-knowledge-store-v1-brief.md). This package holds the
storage substrate: the entity/fact models, the curated predicate registry, and
the SQLite-backed store.
"""

from nanobot.knowledge.backend import (
    EntityCardResult,
    EntityPropertyResult,
    EntityRelationResult,
    EntityResult,
    FactResult,
    GraphEntityResult,
    GraphPredicateResult,
    GraphWriteResult,
    KnowledgeBackend,
)
from nanobot.knowledge.models import (
    DEFAULT_NAMESPACE,
    DEFAULT_USER,
    Entity,
    Fact,
    KnowledgeChange,
    PredicateRecord,
    new_change_id,
    new_entity_id,
    new_fact_id,
)
from nanobot.knowledge.predicates import (
    CURATED_PREDICATES,
    PredicateSpec,
    derive_slot_key,
    resolve_predicate,
)
from nanobot.knowledge.resolver import EntityResolver
from nanobot.knowledge.store import KnowledgeStore
from nanobot.knowledge.writer import KnowledgeWriter, WriteResult

__all__ = [
    "CURATED_PREDICATES",
    "DEFAULT_NAMESPACE",
    "DEFAULT_USER",
    "Entity",
    "EntityCardResult",
    "EntityPropertyResult",
    "EntityRelationResult",
    "EntityResolver",
    "EntityResult",
    "Fact",
    "FactResult",
    "GraphEntityResult",
    "GraphPredicateResult",
    "GraphWriteResult",
    "KnowledgeBackend",
    "KnowledgeChange",
    "KnowledgeStore",
    "KnowledgeWriter",
    "PredicateSpec",
    "PredicateRecord",
    "WriteResult",
    "derive_slot_key",
    "new_change_id",
    "new_entity_id",
    "new_fact_id",
    "resolve_predicate",
]
