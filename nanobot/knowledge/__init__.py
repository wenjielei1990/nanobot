"""Personal knowledge store — typed entities plus property/relation items.

A structured, graph-ready knowledge layer alongside transcript and memstore
(see docs/memory/personal-knowledge-store-v1-brief.md). This package holds the
storage substrate: entity/item models, the curated predicate registry, and the
SQLite-backed store.
"""

from nanobot.knowledge.backend import (
    EntityCardResult,
    EntityCardSearchResult,
    EntityPropertyResult,
    EntityRelationResult,
    EntityResult,
    GraphEntityResult,
    GraphEntityTypeResult,
    GraphPredicateResult,
    GraphWriteResult,
    KnowledgeBackend,
    KnowledgeItemResult,
)
from nanobot.knowledge.card_generator import (
    EntityCardGenerationResult,
    EntityCardGenerator,
)
from nanobot.knowledge.current_view import KnowledgeCurrentViewResolver
from nanobot.knowledge.doctor import (
    DoctorIssue,
    DoctorReport,
    DoctorSuggestion,
    KnowledgeDoctor,
)
from nanobot.knowledge.models import (
    DEFAULT_NAMESPACE,
    DEFAULT_USER,
    Entity,
    EntityTypeRecord,
    KnowledgeChange,
    KnowledgeItem,
    PredicateRecord,
    new_change_id,
    new_entity_id,
    new_item_id,
)
from nanobot.knowledge.predicates import (
    CURATED_PREDICATES,
    PredicateSpec,
    derive_slot_key,
    resolve_predicate,
)
from nanobot.knowledge.resolver import EntityResolver
from nanobot.knowledge.search import KnowledgeSearchCandidate, KnowledgeSearchEngine
from nanobot.knowledge.store import KnowledgeStore
from nanobot.knowledge.temporal import (
    TemporalMutationResult,
    TemporalOverride,
    canonical_utc,
    new_override_id,
)
from nanobot.knowledge.writer import KnowledgeWriter, WriteResult

__all__ = [
    "CURATED_PREDICATES",
    "DEFAULT_NAMESPACE",
    "DEFAULT_USER",
    "DoctorIssue",
    "DoctorReport",
    "DoctorSuggestion",
    "Entity",
    "EntityCardResult",
    "EntityCardGenerationResult",
    "EntityCardGenerator",
    "EntityCardSearchResult",
    "EntityPropertyResult",
    "EntityRelationResult",
    "EntityResolver",
    "EntityResult",
    "KnowledgeItem",
    "KnowledgeItemResult",
    "GraphEntityResult",
    "GraphEntityTypeResult",
    "GraphPredicateResult",
    "GraphWriteResult",
    "KnowledgeBackend",
    "KnowledgeChange",
    "KnowledgeCurrentViewResolver",
    "KnowledgeDoctor",
    "KnowledgeStore",
    "KnowledgeSearchCandidate",
    "KnowledgeSearchEngine",
    "KnowledgeWriter",
    "PredicateSpec",
    "PredicateRecord",
    "EntityTypeRecord",
    "WriteResult",
    "TemporalMutationResult",
    "TemporalOverride",
    "canonical_utc",
    "derive_slot_key",
    "new_change_id",
    "new_entity_id",
    "new_item_id",
    "new_override_id",
    "resolve_predicate",
]
