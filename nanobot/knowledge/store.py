"""SQLite-backed entity-centric knowledge store.

The physical current-view schema is:

* ``knowledge_entities.properties_json`` for literal entity properties.
* ``knowledge_relations`` for typed entity-to-entity relations.
* ``knowledge_changes`` for append-only set/delete history.

The public store methods still accept/return ``KnowledgeItem`` values as a compatibility
DTO for the backend/tool layer. Internally, property items are persisted on the
entity card and relation items are persisted as relation rows.
"""

from __future__ import annotations

import json
import re
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from nanobot.knowledge.entity_types import (
    CURATED_ENTITY_TYPES,
    canonicalize_entity_type_key,
    normalize_entity_type_key,
)
from nanobot.knowledge.models import (
    DEFAULT_NAMESPACE,
    DEFAULT_USER,
    STATUS_ACTIVE,
    STATUS_DELETED,
    STATUS_SUPERSEDED,
    Entity,
    EntityTypeRecord,
    KnowledgeChange,
    KnowledgeItem,
    PredicateRecord,
    new_change_id,
    new_entity_id,
    new_item_id,
    new_relation_id,
    utcnow,
)
from nanobot.knowledge.predicates import (
    CURATED_PREDICATES,
    MULTI_EDGE,
    MULTI_LITERAL,
    SINGLE_EDGE,
    SINGLE_PROPERTY,
    canonicalize_learned_predicate_key,
    derive_slot_key,
    namespace_for,
    normalize_predicate_key,
    predicate_aliases_by_canonical,
    predicate_spec_from_record,
    resolve_predicate,
)
from nanobot.knowledge.temporal import (
    TemporalMutationResult,
    TemporalOverride,
    canonical_utc,
    new_override_id,
)

_PRIVATE = ("private", "secret")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS knowledge_entities (
  id TEXT PRIMARY KEY,
  owner_user_id TEXT NOT NULL,
  namespace_id TEXT NOT NULL,
  entity_type TEXT NOT NULL,
  canonical_name TEXT,
  aliases TEXT,
  description TEXT,
  summary TEXT,
  summary_updated_at TEXT,
  summary_source_change_id TEXT,
  properties_json TEXT,
  tags TEXT,
  status TEXT NOT NULL,
  source_turn_id TEXT,
  source_item_id TEXT,
  metadata TEXT,
  created_at TEXT,
  updated_at TEXT
);

CREATE INDEX IF NOT EXISTS ix_entities_namespace_type
  ON knowledge_entities(namespace_id, entity_type, status);

CREATE TABLE IF NOT EXISTS knowledge_entity_id_aliases (
  old_entity_id TEXT PRIMARY KEY,
  entity_id TEXT NOT NULL,
  migrated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS ix_entity_id_alias_target
  ON knowledge_entity_id_aliases(entity_id);

CREATE TABLE IF NOT EXISTS knowledge_entity_types (
  entity_type TEXT NOT NULL,
  namespace_id TEXT NOT NULL,
  tier TEXT NOT NULL,
  owner_user_id TEXT,
  description TEXT,
  aliases TEXT,
  status TEXT NOT NULL,
  source_turn_id TEXT,
  source_item_id TEXT,
  created_at TEXT,
  PRIMARY KEY (entity_type, namespace_id)
);

CREATE INDEX IF NOT EXISTS ix_entity_types_namespace_status
  ON knowledge_entity_types(namespace_id, status, tier);

CREATE TABLE IF NOT EXISTS knowledge_relations (
  id TEXT PRIMARY KEY,
  owner_user_id TEXT NOT NULL,
  namespace_id TEXT NOT NULL,
  subject_entity_id TEXT NOT NULL,
  relation_type TEXT NOT NULL,
  slot_key TEXT NOT NULL,
  object_entity_id TEXT NOT NULL,
  confidence REAL,
  sensitivity TEXT,
  status TEXT NOT NULL,
  source_turn_id TEXT,
  source_item_id TEXT,
  supersedes_relation_id TEXT,
  valid_from TEXT,
  valid_to TEXT,
  metadata TEXT,
  created_at TEXT,
  updated_at TEXT
);

CREATE UNIQUE INDEX IF NOT EXISTS ux_relations_one_active
  ON knowledge_relations(namespace_id, subject_entity_id, slot_key)
  WHERE status = 'active';

CREATE INDEX IF NOT EXISTS ix_relations_lookup
  ON knowledge_relations(namespace_id, subject_entity_id, relation_type, status);

CREATE TABLE IF NOT EXISTS knowledge_temporal_overrides (
  id TEXT PRIMARY KEY,
  owner_user_id TEXT NOT NULL,
  namespace_id TEXT NOT NULL,
  kind TEXT NOT NULL,
  subject_entity_id TEXT NOT NULL,
  predicate TEXT NOT NULL,
  slot_key TEXT NOT NULL,
  value_json TEXT,
  object_entity_id TEXT,
  effective_from TEXT NOT NULL,
  effective_to TEXT NOT NULL,
  sensitivity TEXT NOT NULL,
  source_turn_id TEXT,
  source_item_id TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  CHECK(kind IN ('property', 'relation')),
  CHECK(effective_from < effective_to)
);

CREATE INDEX IF NOT EXISTS ix_temporal_override_overlap
  ON knowledge_temporal_overrides(
    namespace_id, subject_entity_id, slot_key, effective_from, effective_to
  );

CREATE INDEX IF NOT EXISTS ix_temporal_override_effective
  ON knowledge_temporal_overrides(namespace_id, effective_from, effective_to);

CREATE TABLE IF NOT EXISTS knowledge_predicates (
  predicate TEXT NOT NULL,
  namespace_id TEXT NOT NULL,
  tier TEXT NOT NULL,
  owner_user_id TEXT,
  value_type TEXT,
  cardinality TEXT,
  default_sensitivity TEXT,
  object_type TEXT,
  subject_types TEXT,
  values_json TEXT,
  aliases TEXT,
  description TEXT,
  examples_json TEXT,
  inverse_predicate TEXT,
  auto_inverse INTEGER,
  created_at TEXT,
  source_turn_id TEXT,
  PRIMARY KEY (predicate, namespace_id)
);

CREATE TABLE IF NOT EXISTS knowledge_changes (
  id TEXT PRIMARY KEY,
  target_type TEXT NOT NULL,
  target_id TEXT NOT NULL,
  operation TEXT NOT NULL,
  key TEXT NOT NULL,
  reason TEXT,
  before_json TEXT,
  after_json TEXT,
  source_turn_id TEXT,
  source_item_id TEXT,
  actor_user_id TEXT,
  created_at TEXT
);

CREATE INDEX IF NOT EXISTS ix_changes_target
  ON knowledge_changes(target_type, target_id, created_at);
"""

_ENTITY_COLUMNS = (
    "id owner_user_id namespace_id entity_type canonical_name aliases description "
    "summary summary_updated_at summary_source_change_id properties_json "
    "tags status source_turn_id source_item_id metadata "
    "created_at updated_at"
).split()

_ENTITY_TYPE_COLUMNS = (
    "entity_type namespace_id tier owner_user_id description aliases status "
    "source_turn_id source_item_id created_at"
).split()

_RELATION_COLUMNS = (
    "id owner_user_id namespace_id subject_entity_id relation_type slot_key "
    "object_entity_id confidence sensitivity status source_turn_id source_item_id "
    "supersedes_relation_id valid_from valid_to metadata created_at updated_at"
).split()

_PREDICATE_COLUMNS = (
    "predicate namespace_id tier owner_user_id value_type cardinality "
    "default_sensitivity values_json aliases description examples_json inverse_predicate "
    "auto_inverse created_at source_turn_id"
).split()

_TEMPORAL_COLUMNS = (
    "id owner_user_id namespace_id kind subject_entity_id predicate slot_key "
    "value_json object_entity_id effective_from effective_to sensitivity "
    "source_turn_id source_item_id created_at updated_at"
).split()

_CHANGE_COLUMNS = (
    "id target_type target_id operation key reason before_json after_json "
    "source_turn_id source_item_id actor_user_id created_at"
).split()


class KnowledgeStore:
    """Entity-card CRUD with relation edges and append-only change history."""

    def __init__(self, db_path: str | Path) -> None:
        self._path = str(db_path)
        self._conn = sqlite3.connect(self._path, timeout=5.0)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA busy_timeout = 5000")
        self._conn.executescript(_SCHEMA)
        self._ensure_schema_columns()
        self._conn.commit()
        self._seed_curated_entity_types()
        self._register_legacy_custom_type()
        self._seed_curated_predicates()

    def _ensure_schema_columns(self) -> None:
        """Apply forward-only additive columns needed by the current schema."""
        change_columns = {
            str(row["name"])
            for row in self._conn.execute("PRAGMA table_info(knowledge_changes)")
        }
        if "reason" not in change_columns:
            self._conn.execute("ALTER TABLE knowledge_changes ADD COLUMN reason TEXT")
        predicate_columns = {
            str(row["name"])
            for row in self._conn.execute("PRAGMA table_info(knowledge_predicates)")
        }
        if "examples_json" not in predicate_columns:
            self._conn.execute(
                "ALTER TABLE knowledge_predicates ADD COLUMN examples_json TEXT"
            )

    @contextmanager
    def _immediate_transaction(self) -> Iterator[None]:
        """Serialize check-then-write operations across SQLite connections."""
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            yield
        except Exception:
            self._conn.rollback()
            raise
        else:
            self._conn.commit()

    def _seed_curated_predicates(self) -> None:
        """Mirror curated predicates into SQLite for runtime discovery."""
        aliases = predicate_aliases_by_canonical()
        for predicate, spec in CURATED_PREDICATES.items():
            self.upsert_predicate(
                PredicateRecord(
                    predicate=predicate,
                    namespace_id=DEFAULT_NAMESPACE,
                    tier="curated",
                    owner_user_id="system",
                    value_type=spec.value_type,
                    cardinality=spec.cardinality,
                    default_sensitivity=spec.sensitivity,
                    values=list(spec.values or []),
                    aliases=aliases.get(predicate, []),
                    description=spec.description,
                    examples=list(spec.examples),
                    inverse_predicate=spec.inverse_predicate,
                    auto_inverse=spec.auto_inverse,
                )
            )

    def _seed_curated_entity_types(self) -> None:
        """Seed the active system entity type catalog without overwriting rows."""
        for spec in CURATED_ENTITY_TYPES.values():
            self.register_entity_type(
                EntityTypeRecord(
                    entity_type=spec.entity_type,
                    namespace_id=DEFAULT_NAMESPACE,
                    tier="curated",
                    owner_user_id="system",
                    description=spec.description,
                    aliases=list(spec.aliases),
                )
            )

    def _register_legacy_custom_type(self) -> None:
        """Keep existing custom entities readable without exposing custom for creation."""
        row = self._conn.execute(
            "SELECT 1 FROM knowledge_entities WHERE entity_type = 'custom' LIMIT 1"
        ).fetchone()
        if row is None:
            return
        self.register_entity_type(
            EntityTypeRecord(
                entity_type="custom",
                namespace_id=DEFAULT_NAMESPACE,
                tier="learned",
                owner_user_id="system",
                description="Deprecated legacy fallback entity type.",
                status="deprecated",
            )
        )

    def close(self) -> None:
        self._conn.close()

    # --- entity types ----------------------------------------------------

    def register_entity_type(self, record: EntityTypeRecord) -> EntityTypeRecord:
        """Insert a type definition once; existing definitions are immutable in V1."""
        canonical = canonicalize_entity_type_key(record.entity_type)
        if not canonical:
            raise ValueError("entity type must be a lowercase snake_case key")
        existing = self.get_entity_type_record(
            canonical,
            namespace_id=record.namespace_id,
        )
        if existing is not None:
            return existing
        incoming_aliases = {
            normalize_entity_type_key(alias)
            for alias in record.aliases
            if normalize_entity_type_key(alias)
        }
        for registered in self.list_entity_types(
            namespace_id=record.namespace_id,
            include_learned=True,
            include_deprecated=False,
            limit=1000,
        ):
            registered_names = {
                registered.entity_type,
                *(
                    normalize_entity_type_key(alias)
                    for alias in registered.aliases
                    if normalize_entity_type_key(alias)
                ),
            }
            if canonical in registered_names or incoming_aliases & registered_names:
                raise ValueError(
                    f"entity type {canonical!r} or one of its aliases conflicts "
                    f"with registered type {registered.entity_type!r}"
                )
        record.entity_type = canonical
        record.created_at = record.created_at or utcnow()
        self._conn.execute(
            f"INSERT INTO knowledge_entity_types ({','.join(_ENTITY_TYPE_COLUMNS)}) "
            f"VALUES ({','.join('?' for _ in _ENTITY_TYPE_COLUMNS)})",
            self._entity_type_row(record),
        )
        self._conn.commit()
        return record

    def get_entity_type_record(
        self,
        entity_type: str,
        *,
        namespace_id: str = DEFAULT_NAMESPACE,
    ) -> EntityTypeRecord | None:
        """Return an exact canonical registry row, including deprecated rows."""
        canonical = canonicalize_entity_type_key(entity_type)
        if not canonical:
            return None
        row = self._conn.execute(
            "SELECT * FROM knowledge_entity_types "
            "WHERE entity_type = ? AND namespace_id = ?",
            (canonical, namespace_id),
        ).fetchone()
        return self._row_to_entity_type(row) if row else None

    def list_entity_types(
        self,
        *,
        namespace_id: str = DEFAULT_NAMESPACE,
        include_learned: bool = True,
        include_deprecated: bool = False,
        limit: int = 100,
    ) -> list[EntityTypeRecord]:
        """List entity types visible to Agent tools."""
        sql = ["SELECT * FROM knowledge_entity_types WHERE namespace_id = ?"]
        params: list[Any] = [namespace_id]
        if not include_learned:
            sql.append("AND tier = 'curated'")
        if not include_deprecated:
            sql.append("AND status = 'active'")
        sql.append(
            "ORDER BY CASE tier WHEN 'curated' THEN 0 ELSE 1 END, entity_type LIMIT ?"
        )
        params.append(max(limit, 1))
        rows = self._conn.execute(" ".join(sql), params).fetchall()
        return [self._row_to_entity_type(row) for row in rows]

    def resolve_entity_type(
        self,
        key: str,
        *,
        namespace_id: str = DEFAULT_NAMESPACE,
    ) -> EntityTypeRecord | None:
        """Resolve an active canonical type or alias."""
        normalized = normalize_entity_type_key(key)
        exact = self.get_entity_type_record(normalized, namespace_id=namespace_id)
        if exact is not None and exact.status == "active":
            return exact
        for record in self.list_entity_types(
            namespace_id=namespace_id,
            include_learned=True,
            include_deprecated=False,
            limit=500,
        ):
            if any(
                normalize_entity_type_key(alias) == normalized
                for alias in record.aliases
            ):
                return record
        return None

    def archive_entity_type(
        self,
        entity_type: str,
        *,
        namespace_id: str = DEFAULT_NAMESPACE,
    ) -> bool:
        """Hide a learned type from new declarations without retyping its entities."""
        record = self.get_entity_type_record(entity_type, namespace_id=namespace_id)
        if record is None:
            return False
        if record.tier == "curated":
            raise ValueError("curated entity types cannot be archived")
        if record.status == "archived":
            return False
        self._conn.execute(
            "UPDATE knowledge_entity_types SET status = 'archived' "
            "WHERE entity_type = ? AND namespace_id = ?",
            (record.entity_type, namespace_id),
        )
        self._conn.commit()
        return True

    # --- predicates -------------------------------------------------------

    def upsert_predicate(self, record: PredicateRecord) -> PredicateRecord:
        """Insert/update a predicate registry row."""
        now = utcnow()
        existing = self.get_predicate_record(
            record.predicate,
            namespace_id=record.namespace_id,
        )
        record.created_at = (
            existing.created_at if existing else (record.created_at or now)
        )
        self._conn.execute(
            f"INSERT OR REPLACE INTO knowledge_predicates "
            f"({','.join(_PREDICATE_COLUMNS)}) "
            f"VALUES ({','.join('?' for _ in _PREDICATE_COLUMNS)})",
            self._predicate_row(record),
        )
        self._conn.commit()
        return record

    def get_predicate_record(
        self,
        predicate: str,
        *,
        namespace_id: str = DEFAULT_NAMESPACE,
    ) -> PredicateRecord | None:
        """Return one predicate registry row by canonical predicate id."""
        row = self._conn.execute(
            "SELECT * FROM knowledge_predicates WHERE predicate = ? AND namespace_id = ?",
            (predicate, namespace_id),
        ).fetchone()
        return self._row_to_predicate(row) if row else None

    def list_predicates(
        self,
        *,
        namespace_id: str = DEFAULT_NAMESPACE,
        include_learned: bool = True,
        limit: int = 100,
    ) -> list[PredicateRecord]:
        """List registry predicates visible to tools and debug UI."""
        sql = ["SELECT * FROM knowledge_predicates WHERE namespace_id = ?"]
        params: list[Any] = [namespace_id]
        if not include_learned:
            sql.append("AND tier = ?")
            params.append("curated")
        sql.append(
            "ORDER BY CASE tier WHEN 'curated' THEN 0 ELSE 1 END, predicate LIMIT ?"
        )
        params.append(max(limit, 1))
        rows = self._conn.execute(" ".join(sql), params).fetchall()
        return [self._row_to_predicate(row) for row in rows]

    def resolve_predicate(
        self,
        key: str,
        *,
        namespace_id: str = DEFAULT_NAMESPACE,
    ):
        """Resolve a key/alias through curated aliases, then the DB registry."""
        norm = normalize_predicate_key(key)
        predicate, spec = resolve_predicate(key)
        if spec is not None:
            fallback = self.get_predicate_record(predicate, namespace_id=namespace_id)
            if fallback is not None:
                return fallback.predicate, predicate_spec_from_record(fallback)
            return predicate, spec

        exact = self.get_predicate_record(norm, namespace_id=namespace_id)
        if exact is not None:
            return exact.predicate, predicate_spec_from_record(exact)

        for record in self.list_predicates(namespace_id=namespace_id, limit=500):
            if any(normalize_predicate_key(alias) == norm for alias in record.aliases):
                return record.predicate, predicate_spec_from_record(record)

        fallback = self.get_predicate_record(predicate, namespace_id=namespace_id)
        if fallback is not None:
            return fallback.predicate, predicate_spec_from_record(fallback)
        return predicate, spec

    def ensure_learned_predicate(
        self,
        predicate: str,
        *,
        namespace_id: str = DEFAULT_NAMESPACE,
        owner_user_id: str = DEFAULT_USER,
        value_type: str = "string",
        cardinality: str = "single_property",
        default_sensitivity: str = "normal",
        source_turn_id: str | None = None,
    ) -> PredicateRecord:
        """Register a non-curated literal predicate if it does not exist yet."""
        canonical = canonicalize_learned_predicate_key(predicate)
        existing = self.get_predicate_record(canonical, namespace_id=namespace_id)
        if existing is not None:
            return existing
        return self.upsert_predicate(
            PredicateRecord(
                predicate=canonical,
                namespace_id=namespace_id,
                tier="learned",
                owner_user_id=owner_user_id,
                value_type=value_type,
                cardinality=cardinality,
                default_sensitivity=default_sensitivity,
                source_turn_id=source_turn_id,
            )
        )

    def _derive_slot_key(
        self,
        predicate: str,
        object_entity_id: str | None,
        value: object | None,
    ) -> str:
        record = self.get_predicate_record(predicate)
        cardinality = record.cardinality if record else None
        if cardinality == MULTI_EDGE and object_entity_id is not None:
            return f"{predicate}:{object_entity_id}"
        if cardinality == MULTI_LITERAL:
            literal = re.sub(r"\s+", " ", str(value).strip().lower())
            return f"{predicate}:{literal}"
        if cardinality is not None:
            return predicate
        return derive_slot_key(predicate, object_entity_id, value)

    # --- entities ---------------------------------------------------------

    def upsert_entity(self, entity: Entity) -> Entity:
        now = utcnow()
        if not entity.id:
            for _ in range(10):
                candidate = new_entity_id()
                if self.get_entity(candidate) is None:
                    entity.id = candidate
                    break
            else:
                raise RuntimeError("could not generate a unique entity id")
        else:
            canonical = self.resolve_entity_id(entity.id)
            if canonical is not None:
                entity.id = canonical
        entity.updated_at = now
        existing = self.get_entity(entity.id)
        entity.created_at = (
            existing.created_at if existing else (entity.created_at or now)
        )
        if existing is not None:
            if not entity.properties and existing.properties:
                entity.properties = dict(existing.properties)
            if not entity.description and existing.description:
                entity.description = existing.description
            entity.summary = entity.summary or existing.summary
            entity.summary_updated_at = (
                entity.summary_updated_at or existing.summary_updated_at
            )
            entity.summary_source_change_id = (
                entity.summary_source_change_id or existing.summary_source_change_id
            )
            metadata = dict(existing.metadata)
            metadata.update(entity.metadata)
            entity.metadata = metadata
        self._set_auto_description(entity)
        self._conn.execute(
            f"INSERT OR REPLACE INTO knowledge_entities "
            f"({','.join(_ENTITY_COLUMNS)}) "
            f"VALUES ({','.join('?' for _ in _ENTITY_COLUMNS)})",
            self._entity_row(entity),
        )
        self._conn.commit()
        return entity

    def resolve_entity_id(self, entity_id: str) -> str | None:
        """Resolve a current ID or a retained pre-migration ID alias."""
        row = self._conn.execute(
            "SELECT id FROM knowledge_entities WHERE id = ?", (entity_id,)
        ).fetchone()
        if row is not None:
            return str(row["id"])
        alias = self._conn.execute(
            "SELECT entity_id FROM knowledge_entity_id_aliases WHERE old_entity_id = ?",
            (entity_id,),
        ).fetchone()
        if alias is None:
            return None
        canonical = str(alias["entity_id"])
        row = self._conn.execute(
            "SELECT id FROM knowledge_entities WHERE id = ?", (canonical,)
        ).fetchone()
        return canonical if row is not None else None

    def get_entity(self, entity_id: str) -> Entity | None:
        canonical = self.resolve_entity_id(entity_id)
        if canonical is None:
            return None
        row = self._conn.execute(
            "SELECT * FROM knowledge_entities WHERE id = ?", (canonical,)
        ).fetchone()
        return self._row_to_entity(row) if row else None

    def search_entities(
        self,
        *,
        entity_type: str | None = None,
        text: str | None = None,
        namespace_id: str | None = None,
        owner_user_id: str | None = None,
        limit: int = 50,
    ) -> list[Entity]:
        sql = ["SELECT * FROM knowledge_entities WHERE status = ?"]
        params: list[Any] = [STATUS_ACTIVE]
        if owner_user_id is not None:
            sql.append("AND owner_user_id = ?")
            params.append(owner_user_id)
        if namespace_id is not None:
            sql.append("AND namespace_id = ?")
            params.append(namespace_id)
        if entity_type is not None:
            sql.append("AND entity_type = ?")
            params.append(entity_type)
        sql.append("ORDER BY updated_at DESC LIMIT ?")
        params.append(limit)
        rows = self._conn.execute(" ".join(sql), params).fetchall()
        entities = [self._row_to_entity(r) for r in rows]
        if text:
            needle = text.strip().lower()
            entities = [
                e
                for e in entities
                if needle in e.canonical_name.lower()
                or needle in e.description.lower()
                or needle in e.summary.lower()
                or any(needle in a.lower() for a in e.aliases)
                or any(needle in tag.lower() for tag in e.tags)
            ]
        return entities

    # --- property/relation facts -----------------------------------------

    def _validate_item_entities(self, fact: KnowledgeItem) -> None:
        """Ensure fact endpoints are stored entity ids, not raw labels."""
        subject_id = self.resolve_entity_id(fact.subject_entity_id)
        if subject_id is None:
            raise ValueError(
                "fact.subject_entity_id must reference an existing entity: "
                f"{fact.subject_entity_id!r}"
            )
        fact.subject_entity_id = subject_id
        if fact.object_entity_id:
            object_id = self.resolve_entity_id(fact.object_entity_id)
            if object_id is None:
                raise ValueError(
                    "fact.object_entity_id must reference an existing entity: "
                    f"{fact.object_entity_id!r}"
                )
            fact.object_entity_id = object_id

    def upsert_item(self, fact: KnowledgeItem) -> KnowledgeItem:
        """Upsert a literal property or relation into the entity-centric schema."""
        self._validate_item_entities(fact)
        if fact.object_entity_id:
            return self._upsert_relation(fact)
        return self._upsert_property(fact)

    def _upsert_property(self, fact: KnowledgeItem) -> KnowledgeItem:
        fact.slot_key = self._derive_slot_key(fact.predicate, None, fact.value)
        now = utcnow()
        with self._conn:
            entity = self.get_entity(fact.subject_entity_id)
            if entity is None:
                raise ValueError(
                    "fact.subject_entity_id must reference an existing entity: "
                    f"{fact.subject_entity_id!r}"
                )
            properties = dict(entity.properties)
            prior = properties.get(fact.slot_key)
            if prior is not None and prior.get("value") == fact.value:
                return self._property_to_item(entity.id, fact.slot_key, prior)

            prior_id = str(prior.get("id") or "") if isinstance(prior, dict) else ""
            fact.id = fact.id or new_item_id()
            if prior_id:
                fact.supersedes_item_id = prior_id
            fact.status = STATUS_ACTIVE
            fact.created_at = str(
                prior.get("created_at") if prior else fact.created_at or now
            )
            fact.updated_at = now
            fact.valid_from = str(
                prior.get("valid_from") if prior else fact.valid_from or now
            )
            fact.valid_to = None
            record = self._property_record_from_item(
                fact,
                prior=prior if isinstance(prior, dict) else None,
                now=now,
            )
            before = dict(prior) if isinstance(prior, dict) else None
            properties[fact.slot_key] = record
            entity.properties = properties
            self._set_auto_description(entity)
            self._update_entity_current_view(entity, now=now)
            change = self._insert_change(
                KnowledgeChange(
                    id="",
                    target_type="entity_property",
                    target_id=entity.id,
                    operation="set",
                    key=fact.predicate,
                    before=self._property_snapshot(entity.id, fact.slot_key, before)
                    if before
                    else None,
                    after=self._property_snapshot(entity.id, fact.slot_key, record),
                    source_turn_id=fact.source_turn_id,
                    source_item_id=fact.source_item_id,
                    actor_user_id=fact.owner_user_id,
                    created_at=now,
                )
            )
            record["last_change_id"] = change.id
            entity.properties = properties
            self._set_auto_description(entity)
            self._update_entity_current_view(entity, now=now)
        return self._property_to_item(fact.subject_entity_id, fact.slot_key, record)

    def _upsert_relation(self, fact: KnowledgeItem) -> KnowledgeItem:
        fact.slot_key = self._derive_slot_key(
            fact.predicate,
            fact.object_entity_id,
            fact.value,
        )
        now = utcnow()
        with self._conn:
            prior = self._conn.execute(
                "SELECT * FROM knowledge_relations WHERE namespace_id = ? AND "
                "subject_entity_id = ? AND slot_key = ? AND status = ?",
                (
                    fact.namespace_id,
                    fact.subject_entity_id,
                    fact.slot_key,
                    STATUS_ACTIVE,
                ),
            ).fetchone()
            if prior is not None:
                prior_fact = self._row_to_relation_item(prior)
                if prior_fact.object_entity_id == fact.object_entity_id:
                    return prior_fact
                self._conn.execute(
                    "UPDATE knowledge_relations SET status = ?, valid_to = ?, "
                    "updated_at = ? WHERE id = ?",
                    (STATUS_SUPERSEDED, now, now, prior_fact.id),
                )
                fact.supersedes_item_id = prior_fact.id

            fact.id = fact.id or new_relation_id()
            fact.status = STATUS_ACTIVE
            fact.created_at = fact.created_at or now
            fact.updated_at = now
            fact.valid_from = fact.valid_from or now
            self._conn.execute(
                f"INSERT INTO knowledge_relations "
                f"({','.join(_RELATION_COLUMNS)}) "
                f"VALUES ({','.join('?' for _ in _RELATION_COLUMNS)})",
                self._relation_row(fact),
            )
            self._insert_change(
                KnowledgeChange(
                    id="",
                    target_type="relation",
                    target_id=fact.id,
                    operation="set",
                    key=fact.predicate,
                    before=self._item_snapshot(prior_fact)
                    if prior is not None
                    else None,
                    after=self._item_snapshot(fact),
                    source_turn_id=fact.source_turn_id,
                    source_item_id=fact.source_item_id,
                    actor_user_id=fact.owner_user_id,
                    created_at=now,
                )
            )
            self._refresh_auto_description(fact.subject_entity_id, now=now)
            if fact.object_entity_id:
                self._refresh_auto_description(fact.object_entity_id, now=now)
        return fact

    def get_item(
        self,
        *,
        subject_entity_id: str,
        predicate: str,
        namespace_id: str = DEFAULT_NAMESPACE,
        owner_user_id: str | None = None,
    ) -> KnowledgeItem | None:
        """Return the newest active property/relation for a predicate."""
        facts = self.search_items(
            subject_entity_id=subject_entity_id,
            predicates=[predicate],
            namespace_ids=[namespace_id],
            include_sensitive=True,
            owner_user_id=owner_user_id,
            limit=1,
        )
        return facts[0] if facts else None

    def search_items(
        self,
        *,
        subject_entity_id: str | None = None,
        predicates: list[str] | None = None,
        namespace_ids: list[str] | None = None,
        include_sensitive: bool = False,
        owner_user_id: str | None = None,
        limit: int = 50,
    ) -> list[KnowledgeItem]:
        """Search active current-view properties and relations."""
        if subject_entity_id is not None:
            subject_entity_id = self.resolve_entity_id(subject_entity_id)
            if subject_entity_id is None:
                return []
        results: list[KnowledgeItem] = []
        predicate_set = set(predicates or [])
        namespace_set = set(namespace_ids or [])
        for fact in self._iter_property_items(
            subject_entity_id=subject_entity_id,
            predicate_set=predicate_set,
            namespace_set=namespace_set,
            include_sensitive=include_sensitive,
            owner_user_id=owner_user_id,
        ):
            results.append(fact)
            if len(results) >= limit:
                return sorted(results, key=lambda f: f.updated_at, reverse=True)

        sql = ["SELECT * FROM knowledge_relations WHERE status = ?"]
        params: list[Any] = [STATUS_ACTIVE]
        if owner_user_id is not None:
            sql.append("AND owner_user_id = ?")
            params.append(owner_user_id)
        if namespace_ids:
            sql.append(f"AND namespace_id IN ({','.join('?' for _ in namespace_ids)})")
            params.extend(namespace_ids)
        if subject_entity_id is not None:
            sql.append("AND subject_entity_id = ?")
            params.append(subject_entity_id)
        if predicates:
            sql.append(f"AND relation_type IN ({','.join('?' for _ in predicates)})")
            params.extend(predicates)
        if not include_sensitive:
            sql.append(f"AND sensitivity NOT IN ({','.join('?' for _ in _PRIVATE)})")
            params.extend(_PRIVATE)
        sql.append("ORDER BY updated_at DESC LIMIT ?")
        params.append(max(limit - len(results), 1))
        rows = self._conn.execute(" ".join(sql), params).fetchall()
        results.extend(self._row_to_relation_item(row) for row in rows)
        return sorted(results, key=lambda f: f.updated_at, reverse=True)[:limit]

    # --- temporal overrides ---------------------------------------------

    def upsert_temporal_override(
        self,
        override: TemporalOverride,
    ) -> TemporalOverride:
        """Create or correct one bounded override in an immediate transaction."""
        self._validate_temporal_override(override)
        now = canonical_utc()
        override.effective_from = canonical_utc(override.effective_from)
        override.effective_to = canonical_utc(override.effective_to)
        if override.effective_from >= override.effective_to:
            raise ValueError("effective_from must be before effective_to")

        expected_namespace = namespace_for(override.predicate, override.owner_user_id)
        if override.namespace_id != expected_namespace:
            raise ValueError(
                f"temporal override namespace must be {expected_namespace!r} "
                f"for {override.predicate!r}"
            )
        override.slot_key = derive_slot_key(
            override.predicate,
            override.object_entity_id,
            override.value,
        )

        with self._immediate_transaction():
            prior = (
                self._get_temporal_override_row(override.id) if override.id else None
            )
            if prior is not None:
                previous = self._row_to_temporal_override(prior)
                self._validate_temporal_correction(previous, override)
                override.created_at = previous.created_at
                reason = "correction"
            else:
                override.id = override.id or new_override_id()
                override.created_at = override.created_at or now
                reason = "created"

            overlap = self._conn.execute(
                "SELECT id FROM knowledge_temporal_overrides "
                "WHERE namespace_id = ? AND subject_entity_id = ? AND slot_key = ? "
                "AND effective_to > ? AND effective_from < ? AND id != ? LIMIT 1",
                (
                    override.namespace_id,
                    override.subject_entity_id,
                    override.slot_key,
                    override.effective_from,
                    override.effective_to,
                    override.id,
                ),
            ).fetchone()
            if overlap is not None:
                raise ValueError(
                    "temporal override overlaps an existing interval "
                    f"for slot {override.slot_key!r}"
                )

            override.updated_at = now
            self._conn.execute(
                f"INSERT OR REPLACE INTO knowledge_temporal_overrides "
                f"({','.join(_TEMPORAL_COLUMNS)}) "
                f"VALUES ({','.join('?' for _ in _TEMPORAL_COLUMNS)})",
                self._temporal_row(override),
            )
            self._insert_change(
                KnowledgeChange(
                    id="",
                    target_type="temporal_override",
                    target_id=override.id,
                    operation="set",
                    key=override.predicate,
                    reason=reason,
                    before=(
                        self._row_to_temporal_override(prior).snapshot()
                        if prior is not None
                        else None
                    ),
                    after=override.snapshot(),
                    source_turn_id=override.source_turn_id,
                    source_item_id=override.source_item_id,
                    actor_user_id=override.owner_user_id,
                    created_at=now,
                )
            )
        return override

    def get_temporal_override(self, override_id: str) -> TemporalOverride | None:
        row = self._get_temporal_override_row(override_id)
        return self._row_to_temporal_override(row) if row is not None else None

    def replace_temporal_override(
        self,
        old_override_id: str,
        replacement: TemporalOverride,
        *,
        effective_at: str | None = None,
        actor_user_id: str = DEFAULT_USER,
    ) -> tuple[TemporalOverride, TemporalMutationResult]:
        """Atomically cancel/shorten one override and create its replacement."""
        self._validate_temporal_override(replacement)
        replacement.effective_from = canonical_utc(replacement.effective_from)
        replacement.effective_to = canonical_utc(replacement.effective_to)
        if replacement.effective_from >= replacement.effective_to:
            raise ValueError("effective_from must be before effective_to")
        expected_namespace = namespace_for(
            replacement.predicate,
            replacement.owner_user_id,
        )
        if replacement.namespace_id != expected_namespace:
            raise ValueError(
                f"temporal override namespace must be {expected_namespace!r} "
                f"for {replacement.predicate!r}"
            )
        replacement.slot_key = derive_slot_key(
            replacement.predicate,
            replacement.object_entity_id,
            replacement.value,
        )
        instant = canonical_utc(effective_at)
        now = canonical_utc()

        with self._immediate_transaction():
            row = self._get_temporal_override_row(old_override_id)
            if row is None:
                raise ValueError(
                    f"temporal override {old_override_id!r} does not exist"
                )
            old = self._row_to_temporal_override(row)
            if old.owner_user_id != actor_user_id:
                raise ValueError("temporal override does not belong to this user")
            if (
                old.namespace_id,
                old.subject_entity_id,
                old.slot_key,
            ) != (
                replacement.namespace_id,
                replacement.subject_entity_id,
                replacement.slot_key,
            ):
                raise ValueError("replacement must target the same temporal slot")
            if instant >= old.effective_to:
                raise ValueError("cannot replace an already expired override")

            old_before = old.snapshot()
            if instant <= old.effective_from:
                self._conn.execute(
                    "DELETE FROM knowledge_temporal_overrides WHERE id = ?",
                    (old.id,),
                )
                old_result = TemporalMutationResult(status="cancelled", override=old)
                old_operation = "delete"
                old_reason = "cancelled"
                old_after = None
            else:
                old.effective_to = instant
                old.updated_at = now
                self._conn.execute(
                    "UPDATE knowledge_temporal_overrides "
                    "SET effective_to = ?, updated_at = ? WHERE id = ?",
                    (instant, now, old.id),
                )
                old_result = TemporalMutationResult(status="ended_early", override=old)
                old_operation = "set"
                old_reason = "ended_early"
                old_after = old.snapshot()

            overlap = self._conn.execute(
                "SELECT id FROM knowledge_temporal_overrides "
                "WHERE namespace_id = ? AND subject_entity_id = ? AND slot_key = ? "
                "AND effective_to > ? AND effective_from < ? LIMIT 1",
                (
                    replacement.namespace_id,
                    replacement.subject_entity_id,
                    replacement.slot_key,
                    replacement.effective_from,
                    replacement.effective_to,
                ),
            ).fetchone()
            if overlap is not None:
                raise ValueError(
                    "replacement overlaps an existing interval "
                    f"for slot {replacement.slot_key!r}"
                )

            replacement.id = replacement.id or new_override_id()
            replacement.created_at = replacement.created_at or now
            replacement.updated_at = now
            self._conn.execute(
                f"INSERT INTO knowledge_temporal_overrides "
                f"({','.join(_TEMPORAL_COLUMNS)}) "
                f"VALUES ({','.join('?' for _ in _TEMPORAL_COLUMNS)})",
                self._temporal_row(replacement),
            )
            self._insert_change(
                KnowledgeChange(
                    id="",
                    target_type="temporal_override",
                    target_id=old.id,
                    operation=old_operation,
                    key=old.predicate,
                    reason=old_reason,
                    before=old_before,
                    after=old_after,
                    source_turn_id=old.source_turn_id,
                    source_item_id=old.source_item_id,
                    actor_user_id=actor_user_id,
                    created_at=now,
                )
            )
            self._insert_change(
                KnowledgeChange(
                    id="",
                    target_type="temporal_override",
                    target_id=replacement.id,
                    operation="set",
                    key=replacement.predicate,
                    reason="created",
                    before=None,
                    after=replacement.snapshot(),
                    source_turn_id=replacement.source_turn_id,
                    source_item_id=replacement.source_item_id,
                    actor_user_id=actor_user_id,
                    created_at=now,
                )
            )
        return replacement, old_result

    def search_temporal_overrides(
        self,
        *,
        subject_entity_id: str | None = None,
        predicates: list[str] | None = None,
        namespace_ids: list[str] | None = None,
        include_sensitive: bool = False,
        owner_user_id: str | None = None,
        as_of: str | None = None,
        mode: str = "effective",
        include_history: bool = False,
        limit: int = 100,
    ) -> list[TemporalOverride]:
        """List effective, scheduled, or all retained override rows."""
        if mode not in {"effective", "scheduled", "all"}:
            raise ValueError(
                "temporal search mode must be effective, scheduled, or all"
            )
        if subject_entity_id is not None:
            subject_entity_id = self.resolve_entity_id(subject_entity_id)
            if subject_entity_id is None:
                return []
        instant = canonical_utc(as_of)
        sql = ["SELECT * FROM knowledge_temporal_overrides WHERE 1 = 1"]
        params: list[Any] = []
        if mode == "effective" and include_history:
            sql.append("AND effective_from <= ? AND ? < effective_to")
            params.extend([instant, instant])
        elif mode == "scheduled":
            sql.append("AND effective_from > ?")
            params.append(instant)
        if subject_entity_id is not None:
            sql.append("AND subject_entity_id = ?")
            params.append(subject_entity_id)
        if predicates:
            sql.append(f"AND predicate IN ({','.join('?' for _ in predicates)})")
            params.extend(predicates)
        if namespace_ids:
            sql.append(f"AND namespace_id IN ({','.join('?' for _ in namespace_ids)})")
            params.extend(namespace_ids)
        if owner_user_id is not None:
            sql.append("AND owner_user_id = ?")
            params.append(owner_user_id)
        if not include_sensitive:
            sql.append(f"AND sensitivity NOT IN ({','.join('?' for _ in _PRIVATE)})")
            params.extend(_PRIVATE)
        sql.append("ORDER BY effective_from ASC, id ASC LIMIT ?")
        params.append(max(limit, 1))
        rows = self._conn.execute(" ".join(sql), params).fetchall()
        overrides = {row["id"]: self._row_to_temporal_override(row) for row in rows}
        if mode == "effective":
            for override in self._fold_temporal_history():
                if override.id in overrides:
                    continue
                if not (override.effective_from <= instant < override.effective_to):
                    continue
                if (
                    subject_entity_id
                    and override.subject_entity_id != subject_entity_id
                ):
                    continue
                if predicates and override.predicate not in predicates:
                    continue
                if namespace_ids and override.namespace_id not in namespace_ids:
                    continue
                if owner_user_id and override.owner_user_id != owner_user_id:
                    continue
                if not include_sensitive and override.sensitivity in _PRIVATE:
                    continue
                overrides[override.id] = override
        return sorted(
            overrides.values(),
            key=lambda item: (item.effective_from, item.id),
        )[: max(limit, 1)]

    def temporal_override_to_item(self, override: TemporalOverride) -> KnowledgeItem:
        record = self.get_predicate_record(override.predicate)
        value_type = (
            record.value_type
            if record is not None
            else ("entity_ref" if override.object_entity_id else "string")
        )
        return override.to_item(value_type=value_type)

    def cancel_temporal_override(
        self,
        override_id: str,
        *,
        effective_at: str | None = None,
        actor_user_id: str = DEFAULT_USER,
    ) -> TemporalMutationResult:
        """Cancel a scheduled override or shorten an already-active interval."""
        instant = canonical_utc(effective_at)
        now = canonical_utc()
        with self._immediate_transaction():
            row = self._get_temporal_override_row(override_id)
            if row is None:
                return TemporalMutationResult(
                    status="not_found", message="override not found"
                )
            override = self._row_to_temporal_override(row)
            if override.owner_user_id != actor_user_id:
                return TemporalMutationResult(
                    status="not_found",
                    message="override not found for this user",
                )
            before = override.snapshot()
            if instant <= override.effective_from:
                self._insert_change(
                    KnowledgeChange(
                        id="",
                        target_type="temporal_override",
                        target_id=override.id,
                        operation="delete",
                        key=override.predicate,
                        reason="cancelled",
                        before=before,
                        after=None,
                        source_turn_id=override.source_turn_id,
                        source_item_id=override.source_item_id,
                        actor_user_id=actor_user_id,
                        created_at=now,
                    )
                )
                self._conn.execute(
                    "DELETE FROM knowledge_temporal_overrides WHERE id = ?",
                    (override.id,),
                )
                return TemporalMutationResult(status="cancelled", override=override)
            if instant < override.effective_to:
                override.effective_to = instant
                override.updated_at = now
                self._conn.execute(
                    "UPDATE knowledge_temporal_overrides "
                    "SET effective_to = ?, updated_at = ? WHERE id = ?",
                    (instant, now, override.id),
                )
                self._insert_change(
                    KnowledgeChange(
                        id="",
                        target_type="temporal_override",
                        target_id=override.id,
                        operation="set",
                        key=override.predicate,
                        reason="ended_early",
                        before=before,
                        after=override.snapshot(),
                        source_turn_id=override.source_turn_id,
                        source_item_id=override.source_item_id,
                        actor_user_id=actor_user_id,
                        created_at=now,
                    )
                )
                return TemporalMutationResult(status="ended_early", override=override)
            return TemporalMutationResult(status="already_expired", override=override)

    def delete_expired_temporal_overrides(self, *, as_of: str | None = None) -> int:
        """Move expired rows out of the retained table while preserving history."""
        instant = canonical_utc(as_of)
        recorded_at = canonical_utc()
        removed = 0
        with self._immediate_transaction():
            rows = self._conn.execute(
                "SELECT * FROM knowledge_temporal_overrides WHERE effective_to <= ? "
                "ORDER BY effective_to, id",
                (instant,),
            ).fetchall()
            for row in rows:
                override = self._row_to_temporal_override(row)
                self._insert_change(
                    KnowledgeChange(
                        id="",
                        target_type="temporal_override",
                        target_id=override.id,
                        operation="delete",
                        key=override.predicate,
                        reason="expired",
                        before=override.snapshot(),
                        after=None,
                        source_turn_id=override.source_turn_id,
                        source_item_id=override.source_item_id,
                        actor_user_id="knowledge_doctor",
                        created_at=recorded_at,
                    )
                )
                self._conn.execute(
                    "DELETE FROM knowledge_temporal_overrides WHERE id = ?",
                    (override.id,),
                )
                removed += 1
        return removed

    def _validate_temporal_override(self, override: TemporalOverride) -> None:
        if override.kind not in {"property", "relation"}:
            raise ValueError("temporal override kind must be property or relation")
        if not override.effective_to:
            raise ValueError("temporal override requires effective_to")
        if not override.effective_from:
            override.effective_from = canonical_utc()
        subject_id = self.resolve_entity_id(override.subject_entity_id)
        if subject_id is None:
            raise ValueError("temporal override subject must reference an entity")
        override.subject_entity_id = subject_id
        if override.kind == "relation":
            object_id = self.resolve_entity_id(override.object_entity_id or "")
            if object_id is None:
                raise ValueError("temporal relation object must reference an entity")
            override.object_entity_id = object_id
        elif override.object_entity_id is not None:
            raise ValueError("temporal property cannot have an object entity")

        record = self.get_predicate_record(override.predicate)
        if record is None:
            raise ValueError(f"predicate {override.predicate!r} is not registered")
        if record.cardinality not in {SINGLE_PROPERTY, SINGLE_EDGE}:
            raise ValueError("unsupported_temporal_cardinality")
        expected_kind = "relation" if record.cardinality == SINGLE_EDGE else "property"
        if override.kind != expected_kind:
            raise ValueError(
                f"{override.predicate} temporal item must be {expected_kind}"
            )

    @staticmethod
    def _validate_temporal_correction(
        prior: TemporalOverride,
        updated: TemporalOverride,
    ) -> None:
        immutable = (
            "owner_user_id",
            "namespace_id",
            "kind",
            "subject_entity_id",
            "predicate",
        )
        for field in immutable:
            if getattr(prior, field) != getattr(updated, field):
                raise ValueError(f"temporal correction cannot change {field}")

    def _get_temporal_override_row(self, override_id: str) -> sqlite3.Row | None:
        if not override_id:
            return None
        return self._conn.execute(
            "SELECT * FROM knowledge_temporal_overrides WHERE id = ?",
            (override_id,),
        ).fetchone()

    def _fold_temporal_history(self) -> list[TemporalOverride]:
        """Rebuild final effective intervals from append-only temporal changes."""
        rows = self._conn.execute(
            "SELECT rowid, * FROM knowledge_changes "
            "WHERE target_type = ? ORDER BY created_at ASC, rowid ASC",
            ("temporal_override",),
        ).fetchall()
        snapshots: dict[str, dict[str, Any]] = {}
        for row in rows:
            change = self._row_to_change(row)
            if change.operation == "set" and isinstance(change.after, dict):
                snapshots[change.target_id] = change.after
                continue
            if change.operation != "delete":
                continue
            if change.reason == "expired" and isinstance(change.before, dict):
                snapshots[change.target_id] = change.before
            elif change.reason in {"cancelled", "user_delete"}:
                snapshots.pop(change.target_id, None)
        results: list[TemporalOverride] = []
        for snapshot in snapshots.values():
            override = self._temporal_snapshot_to_override(snapshot)
            if override is not None:
                results.append(override)
        return results

    @staticmethod
    def _temporal_snapshot_to_override(snapshot: Any) -> TemporalOverride | None:
        if not isinstance(snapshot, dict):
            return None
        required = (
            "id",
            "namespace_id",
            "owner_user_id",
            "kind",
            "subject_entity_id",
            "predicate",
            "slot_key",
            "effective_from",
            "effective_to",
        )
        if any(not snapshot.get(field) for field in required):
            return None
        return TemporalOverride(
            id=str(snapshot["id"]),
            owner_user_id=str(snapshot["owner_user_id"]),
            namespace_id=str(snapshot["namespace_id"]),
            kind=str(snapshot["kind"]),
            subject_entity_id=str(snapshot["subject_entity_id"]),
            predicate=str(snapshot["predicate"]),
            slot_key=str(snapshot["slot_key"]),
            value=snapshot.get("value_json"),
            object_entity_id=snapshot.get("object_entity_id"),
            effective_from=str(snapshot["effective_from"]),
            effective_to=str(snapshot["effective_to"]),
            sensitivity=str(snapshot.get("sensitivity") or "normal"),
            source_turn_id=snapshot.get("source_turn_id"),
            source_item_id=snapshot.get("source_item_id"),
            created_at=str(snapshot.get("created_at") or ""),
            updated_at=str(snapshot.get("updated_at") or ""),
        )

    def delete_item(self, item_id: str) -> None:
        """Delete a current-view property or relation by current fact id."""
        if self._delete_property(item_id):
            return
        self._delete_relation(item_id)

    def _delete_property(self, item_id: str) -> bool:
        now = utcnow()
        with self._conn:
            found = self._find_property_by_id(item_id)
            if found is None:
                return False
            entity, slot_key, record = found
            properties = dict(entity.properties)
            properties.pop(slot_key, None)
            entity.properties = properties
            self._set_auto_description(entity)
            self._update_entity_current_view(entity, now=now)
            deleted = dict(record)
            deleted["status"] = STATUS_DELETED
            deleted["valid_to"] = now
            deleted["updated_at"] = now
            self._insert_change(
                KnowledgeChange(
                    id="",
                    target_type="entity_property",
                    target_id=entity.id,
                    operation="delete",
                    key=str(record.get("predicate") or slot_key),
                    before=self._property_snapshot(entity.id, slot_key, record),
                    after=self._property_snapshot(entity.id, slot_key, deleted),
                    source_turn_id=record.get("source_turn_id"),
                    source_item_id=record.get("source_item_id"),
                    actor_user_id=record.get("owner_user_id"),
                    created_at=now,
                )
            )
        return True

    def _delete_relation(self, relation_id: str) -> bool:
        now = utcnow()
        with self._conn:
            prior = self._conn.execute(
                "SELECT * FROM knowledge_relations WHERE id = ?",
                (relation_id,),
            ).fetchone()
            if prior is None:
                return False
            prior_fact = self._row_to_relation_item(prior)
            self._conn.execute(
                "UPDATE knowledge_relations SET status = ?, valid_to = ?, "
                "updated_at = ? WHERE id = ?",
                (STATUS_DELETED, now, now, relation_id),
            )
            after_fact = self._row_to_relation_item(
                self._conn.execute(
                    "SELECT * FROM knowledge_relations WHERE id = ?",
                    (relation_id,),
                ).fetchone()
            )
            self._insert_change(
                KnowledgeChange(
                    id="",
                    target_type="relation",
                    target_id=relation_id,
                    operation="delete",
                    key=prior_fact.predicate,
                    before=self._item_snapshot(prior_fact),
                    after=self._item_snapshot(after_fact),
                    source_turn_id=after_fact.source_turn_id,
                    source_item_id=after_fact.source_item_id,
                    actor_user_id=after_fact.owner_user_id,
                    created_at=now,
                )
            )
            self._refresh_auto_description(prior_fact.subject_entity_id, now=now)
            if prior_fact.object_entity_id:
                self._refresh_auto_description(prior_fact.object_entity_id, now=now)
        return True

    def hard_delete_item(self, item_id: str) -> bool:
        """Physically remove one current property/relation. Local debug only."""
        if self._hard_delete_property(item_id):
            return True
        with self._conn:
            temporal_cursor = self._conn.execute(
                "DELETE FROM knowledge_temporal_overrides WHERE id = ?",
                (item_id,),
            )
            if temporal_cursor.rowcount:
                self._conn.execute(
                    "DELETE FROM knowledge_changes WHERE target_type = ? AND target_id = ?",
                    ("temporal_override", item_id),
                )
                return True
            cursor = self._conn.execute(
                "DELETE FROM knowledge_relations WHERE id = ?",
                (item_id,),
            )
            self._conn.execute(
                "DELETE FROM knowledge_changes WHERE target_type = ? AND target_id = ?",
                ("relation", item_id),
            )
        return cursor.rowcount > 0

    def _hard_delete_property(self, item_id: str) -> bool:
        with self._conn:
            found = self._find_property_by_id(item_id)
            if found is None:
                return False
            entity, slot_key, record = found
            properties = dict(entity.properties)
            properties.pop(slot_key, None)
            entity.properties = properties
            self._set_auto_description(entity)
            self._update_entity_current_view(entity, now=utcnow())
            self._conn.execute(
                "DELETE FROM knowledge_changes WHERE target_type = ? "
                "AND target_id = ? AND key = ?",
                (
                    "entity_property",
                    entity.id,
                    str(record.get("predicate") or slot_key),
                ),
            )
        return True

    def hard_delete_entity(self, entity_id: str) -> dict[str, int]:
        """Physically remove an entity and every attached property/relation."""
        entity = self.get_entity(entity_id)
        if entity is not None:
            entity_id = entity.id
        property_count = len(entity.properties) if entity is not None else 0
        with self._conn:
            temporal_rows = self._conn.execute(
                "SELECT id FROM knowledge_temporal_overrides "
                "WHERE subject_entity_id = ? OR object_entity_id = ?",
                (entity_id, entity_id),
            ).fetchall()
            temporal_ids = [str(row["id"]) for row in temporal_rows]
            self._conn.execute(
                "DELETE FROM knowledge_temporal_overrides "
                "WHERE subject_entity_id = ? OR object_entity_id = ?",
                (entity_id, entity_id),
            )
            if temporal_ids:
                self._conn.execute(
                    f"DELETE FROM knowledge_changes WHERE target_type = ? "
                    f"AND target_id IN ({','.join('?' for _ in temporal_ids)})",
                    ["temporal_override", *temporal_ids],
                )
            relation_cursor = self._conn.execute(
                "DELETE FROM knowledge_relations "
                "WHERE subject_entity_id = ? OR object_entity_id = ?",
                (entity_id, entity_id),
            )
            entity_cursor = self._conn.execute(
                "DELETE FROM knowledge_entities WHERE id = ?",
                (entity_id,),
            )
            self._conn.execute(
                "DELETE FROM knowledge_entity_id_aliases "
                "WHERE old_entity_id = ? OR entity_id = ?",
                (entity_id, entity_id),
            )
        return {
            "entities": max(entity_cursor.rowcount, 0),
            "properties": property_count,
            "relations": max(relation_cursor.rowcount, 0),
        }

    def history(
        self,
        *,
        subject_entity_id: str,
        predicate: str,
        namespace_id: str = DEFAULT_NAMESPACE,
    ) -> list[KnowledgeItem]:
        """Best-effort property/relation history reconstructed from changes."""
        canonical_subject_id = self.resolve_entity_id(subject_entity_id)
        if canonical_subject_id is None:
            return []
        subject_entity_id = canonical_subject_id
        active = self.get_item(
            subject_entity_id=subject_entity_id,
            predicate=predicate,
            namespace_id=namespace_id,
        )
        facts: list[KnowledgeItem] = [active] if active is not None else []
        rows = self._conn.execute(
            "SELECT * FROM knowledge_changes WHERE key = ? AND created_at IS NOT NULL "
            "ORDER BY created_at DESC",
            (predicate,),
        ).fetchall()
        seen = {active.id} if active else set()
        for row in rows:
            change = self._row_to_change(row)
            snapshots = [change.before]
            if active is None and change.after:
                snapshots.insert(0, change.after)
            for snapshot in snapshots:
                fact = self._snapshot_to_item(snapshot)
                if fact is None:
                    continue
                if fact.subject_entity_id != subject_entity_id:
                    continue
                if fact.namespace_id != namespace_id:
                    continue
                if fact.id in seen:
                    continue
                if snapshot is change.before and change.operation == "set":
                    fact.status = STATUS_SUPERSEDED
                    fact.valid_to = change.created_at
                seen.add(fact.id)
                facts.append(fact)
        return facts

    def list_changes(
        self,
        *,
        target_type: str | None = None,
        target_id: str | None = None,
        limit: int = 100,
    ) -> list[KnowledgeChange]:
        """List append-only knowledge changes, newest first."""
        sql = ["SELECT * FROM knowledge_changes WHERE 1 = 1"]
        params: list[Any] = []
        if target_type is not None:
            sql.append("AND target_type = ?")
            params.append(target_type)
        if target_id is not None:
            sql.append("AND target_id = ?")
            params.append(target_id)
        sql.append("ORDER BY created_at DESC LIMIT ?")
        params.append(max(limit, 1))
        rows = self._conn.execute(" ".join(sql), params).fetchall()
        return [self._row_to_change(row) for row in rows]

    # --- row/current-view helpers ----------------------------------------

    def _insert_change(self, change: KnowledgeChange) -> KnowledgeChange:
        change.id = change.id or new_change_id()
        change.created_at = change.created_at or utcnow()
        self._conn.execute(
            f"INSERT INTO knowledge_changes "
            f"({','.join(_CHANGE_COLUMNS)}) "
            f"VALUES ({','.join('?' for _ in _CHANGE_COLUMNS)})",
            self._change_row(change),
        )
        return change

    def _update_entity_current_view(self, entity: Entity, *, now: str) -> None:
        entity.updated_at = now
        self._conn.execute(
            f"INSERT OR REPLACE INTO knowledge_entities "
            f"({','.join(_ENTITY_COLUMNS)}) "
            f"VALUES ({','.join('?' for _ in _ENTITY_COLUMNS)})",
            self._entity_row(entity),
        )

    def _refresh_auto_description(self, entity_id: str, *, now: str) -> None:
        entity = self.get_entity(entity_id)
        if entity is None:
            return
        before = entity.description
        self._set_auto_description(entity)
        if entity.description != before:
            self._update_entity_current_view(entity, now=now)

    def _set_auto_description(self, entity: Entity) -> None:
        source = entity.metadata.get("description_source")
        if source not in {None, "", "auto"}:
            return
        if source in {None, ""} and entity.description:
            entity.metadata["description_source"] = "provided"
            return
        entity.description = self._build_auto_description(entity)
        entity.metadata["description_source"] = "auto"

    def _build_auto_description(self, entity: Entity) -> str:
        name = entity.canonical_name or (
            entity.aliases[0] if entity.aliases else entity.id
        )
        role = self._entity_role(entity)
        return f"{name}, {role}."

    def _entity_role(self, entity: Entity) -> str:
        if entity.entity_type == "person":
            if self._has_active_relation(
                subject_entity_id=entity.id,
                relation_type="family.parent",
            ) or self._has_active_relation(
                object_entity_id=entity.id,
                relation_type="family.child",
            ):
                return "family child"
            if self._has_active_relation(
                subject_entity_id=entity.id,
                relation_type="family.child",
            ) or self._has_active_relation(
                object_entity_id=entity.id,
                relation_type="family.parent",
            ):
                return "family parent"
            if self._has_active_relation(
                subject_entity_id=entity.id,
                relation_type="family.spouse",
            ) or self._has_active_relation(
                object_entity_id=entity.id,
                relation_type="family.spouse",
            ):
                return "family spouse"
            if self._has_active_relation(
                object_entity_id=entity.id,
                relation_prefix="healthcare.",
            ):
                return "healthcare provider"
            return "person"
        if entity.entity_type == "place":
            if self._has_active_relation(
                object_entity_id=entity.id,
                relation_type="residence.place",
            ):
                return "residence place"
            if self._has_active_relation(
                object_entity_id=entity.id,
                relation_type="work.place",
            ):
                return "workplace"
            if self._has_active_relation(
                object_entity_id=entity.id,
                relation_type="healthcare.pharmacy",
            ):
                return "pharmacy"
            return "place"
        if entity.entity_type == "organization":
            if self._has_active_relation(
                object_entity_id=entity.id,
                relation_type="work.organization",
            ):
                return "work organization"
            return "organization"
        return entity.entity_type or "entity"

    def _has_active_relation(
        self,
        *,
        subject_entity_id: str | None = None,
        object_entity_id: str | None = None,
        relation_type: str | None = None,
        relation_prefix: str | None = None,
    ) -> bool:
        sql = ["SELECT 1 FROM knowledge_relations WHERE status = ?"]
        params: list[Any] = [STATUS_ACTIVE]
        if subject_entity_id is not None:
            sql.append("AND subject_entity_id = ?")
            params.append(subject_entity_id)
        if object_entity_id is not None:
            sql.append("AND object_entity_id = ?")
            params.append(object_entity_id)
        if relation_type is not None:
            sql.append("AND relation_type = ?")
            params.append(relation_type)
        if relation_prefix is not None:
            sql.append("AND relation_type LIKE ?")
            params.append(f"{relation_prefix}%")
        sql.append("LIMIT 1")
        return self._conn.execute(" ".join(sql), params).fetchone() is not None

    def _iter_property_items(
        self,
        *,
        subject_entity_id: str | None,
        predicate_set: set[str],
        namespace_set: set[str],
        include_sensitive: bool,
        owner_user_id: str | None,
    ) -> list[KnowledgeItem]:
        sql = ["SELECT * FROM knowledge_entities WHERE status = ?"]
        params: list[Any] = [STATUS_ACTIVE]
        if subject_entity_id is not None:
            sql.append("AND id = ?")
            params.append(subject_entity_id)
        rows = self._conn.execute(" ".join(sql), params).fetchall()
        facts: list[KnowledgeItem] = []
        for row in rows:
            entity = self._row_to_entity(row)
            for slot_key, record in entity.properties.items():
                if not isinstance(record, dict):
                    continue
                predicate = str(record.get("predicate") or slot_key)
                if predicate_set and predicate not in predicate_set:
                    continue
                namespace_id = str(record.get("namespace_id") or entity.namespace_id)
                if namespace_set and namespace_id not in namespace_set:
                    continue
                if (
                    owner_user_id is not None
                    and record.get("owner_user_id") != owner_user_id
                ):
                    continue
                sensitivity = str(record.get("sensitivity") or "normal")
                if not include_sensitive and sensitivity in _PRIVATE:
                    continue
                facts.append(self._property_to_item(entity.id, slot_key, record))
        return sorted(facts, key=lambda f: f.updated_at, reverse=True)

    def _find_property_by_id(
        self, item_id: str
    ) -> tuple[Entity, str, dict[str, Any]] | None:
        for entity in self.search_entities(limit=10000):
            for slot_key, record in entity.properties.items():
                if isinstance(record, dict) and record.get("id") == item_id:
                    return entity, slot_key, record
        return None

    @staticmethod
    def _property_record_from_item(
        fact: KnowledgeItem,
        *,
        prior: dict[str, Any] | None,
        now: str,
    ) -> dict[str, Any]:
        return {
            "id": fact.id,
            "predicate": fact.predicate,
            "slot_key": fact.slot_key,
            "value": fact.value,
            "value_type": fact.value_type,
            "confidence": fact.confidence,
            "sensitivity": fact.sensitivity,
            "status": STATUS_ACTIVE,
            "namespace_id": fact.namespace_id,
            "owner_user_id": fact.owner_user_id,
            "source_turn_id": fact.source_turn_id,
            "source_item_id": fact.source_item_id,
            "valid_from": prior.get("valid_from") if prior else fact.valid_from or now,
            "valid_to": None,
            "metadata": dict(fact.metadata),
            "supersedes_item_id": fact.supersedes_item_id,
            "created_at": prior.get("created_at") if prior else fact.created_at or now,
            "updated_at": now,
            "version": int(prior.get("version", 0)) + 1 if prior else 1,
            "last_change_id": prior.get("last_change_id") if prior else None,
        }

    @staticmethod
    def _property_to_item(
        subject_entity_id: str,
        slot_key: str,
        record: dict[str, Any],
    ) -> KnowledgeItem:
        return KnowledgeItem(
            id=str(record.get("id") or ""),
            subject_entity_id=subject_entity_id,
            predicate=str(record.get("predicate") or slot_key),
            slot_key=str(record.get("slot_key") or slot_key),
            value=record.get("value"),
            value_type=str(record.get("value_type") or "string"),
            object_entity_id=None,
            confidence=float(record.get("confidence") or 1.0),
            sensitivity=str(record.get("sensitivity") or "normal"),
            status=str(record.get("status") or STATUS_ACTIVE),
            owner_user_id=str(record.get("owner_user_id") or DEFAULT_USER),
            namespace_id=str(record.get("namespace_id") or DEFAULT_NAMESPACE),
            source_turn_id=record.get("source_turn_id"),
            source_item_id=record.get("source_item_id"),
            supersedes_item_id=record.get("supersedes_item_id"),
            valid_from=record.get("valid_from"),
            valid_to=record.get("valid_to"),
            metadata=dict(record.get("metadata") or {}),
            created_at=str(record.get("created_at") or ""),
            updated_at=str(record.get("updated_at") or ""),
        )

    @staticmethod
    def _property_snapshot(
        subject_entity_id: str,
        slot_key: str,
        record: dict[str, Any] | None,
    ) -> dict[str, Any] | None:
        if record is None:
            return None
        snapshot = dict(record)
        snapshot["subject_entity_id"] = subject_entity_id
        snapshot["predicate"] = snapshot.get("predicate") or slot_key
        snapshot["slot_key"] = snapshot.get("slot_key") or slot_key
        snapshot["object_entity_id"] = None
        return snapshot

    @staticmethod
    def _item_snapshot(f: KnowledgeItem) -> dict[str, Any]:
        return {
            "id": f.id,
            "subject_entity_id": f.subject_entity_id,
            "predicate": f.predicate,
            "slot_key": f.slot_key,
            "value": f.value,
            "value_type": f.value_type,
            "object_entity_id": f.object_entity_id,
            "sensitivity": f.sensitivity,
            "status": f.status,
            "namespace_id": f.namespace_id,
            "owner_user_id": f.owner_user_id,
            "supersedes_item_id": f.supersedes_item_id,
            "valid_from": f.valid_from,
            "valid_to": f.valid_to,
            "created_at": f.created_at,
            "updated_at": f.updated_at,
        }

    def _snapshot_to_item(self, snapshot: Any) -> KnowledgeItem | None:
        if not isinstance(snapshot, dict):
            return None
        if snapshot.get("object_entity_id"):
            return KnowledgeItem(
                id=str(snapshot.get("id") or ""),
                subject_entity_id=str(snapshot.get("subject_entity_id") or ""),
                predicate=str(snapshot.get("predicate") or ""),
                slot_key=str(snapshot.get("slot_key") or ""),
                value=snapshot.get("value"),
                value_type=str(snapshot.get("value_type") or "entity_ref"),
                object_entity_id=str(snapshot.get("object_entity_id") or ""),
                sensitivity=str(snapshot.get("sensitivity") or "normal"),
                status=str(snapshot.get("status") or STATUS_ACTIVE),
                owner_user_id=str(snapshot.get("owner_user_id") or DEFAULT_USER),
                namespace_id=str(snapshot.get("namespace_id") or DEFAULT_NAMESPACE),
                supersedes_item_id=snapshot.get("supersedes_item_id"),
                valid_from=snapshot.get("valid_from"),
                valid_to=snapshot.get("valid_to"),
                created_at=str(snapshot.get("created_at") or ""),
                updated_at=str(snapshot.get("updated_at") or ""),
            )
        slot_key = str(snapshot.get("slot_key") or snapshot.get("predicate") or "")
        subject_entity_id = str(
            snapshot.get("subject_entity_id") or snapshot.get("target_id") or ""
        )
        if not subject_entity_id or not slot_key:
            return None
        return self._property_to_item(subject_entity_id, slot_key, snapshot)

    @staticmethod
    def _entity_row(e: Entity) -> tuple:
        return (
            e.id,
            e.owner_user_id,
            e.namespace_id,
            e.entity_type,
            e.canonical_name,
            json.dumps(e.aliases, ensure_ascii=False),
            e.description,
            e.summary,
            e.summary_updated_at,
            e.summary_source_change_id,
            json.dumps(e.properties, ensure_ascii=False),
            json.dumps(e.tags, ensure_ascii=False),
            e.status,
            e.source_turn_id,
            e.source_item_id,
            json.dumps(e.metadata, ensure_ascii=False),
            e.created_at,
            e.updated_at,
        )

    @staticmethod
    def _row_to_entity(r: sqlite3.Row) -> Entity:
        return Entity(
            id=r["id"],
            entity_type=r["entity_type"],
            canonical_name=r["canonical_name"] or "",
            aliases=json.loads(r["aliases"] or "[]"),
            description=r["description"] or "",
            summary=r["summary"] or "",
            summary_updated_at=r["summary_updated_at"],
            summary_source_change_id=r["summary_source_change_id"],
            properties=json.loads(r["properties_json"] or "{}"),
            tags=json.loads(r["tags"] or "[]"),
            status=r["status"],
            owner_user_id=r["owner_user_id"],
            namespace_id=r["namespace_id"],
            source_turn_id=r["source_turn_id"],
            source_item_id=r["source_item_id"],
            metadata=json.loads(r["metadata"] or "{}"),
            created_at=r["created_at"] or "",
            updated_at=r["updated_at"] or "",
        )

    @staticmethod
    def _relation_row(f: KnowledgeItem) -> tuple:
        return (
            f.id,
            f.owner_user_id,
            f.namespace_id,
            f.subject_entity_id,
            f.predicate,
            f.slot_key,
            f.object_entity_id,
            f.confidence,
            f.sensitivity,
            f.status,
            f.source_turn_id,
            f.source_item_id,
            f.supersedes_item_id,
            f.valid_from,
            f.valid_to,
            json.dumps(f.metadata, ensure_ascii=False),
            f.created_at,
            f.updated_at,
        )

    @staticmethod
    def _row_to_relation_item(r: sqlite3.Row) -> KnowledgeItem:
        return KnowledgeItem(
            id=r["id"],
            subject_entity_id=r["subject_entity_id"],
            predicate=r["relation_type"],
            slot_key=r["slot_key"],
            value=None,
            value_type="entity_ref",
            object_entity_id=r["object_entity_id"],
            confidence=r["confidence"],
            sensitivity=r["sensitivity"],
            status=r["status"],
            owner_user_id=r["owner_user_id"],
            namespace_id=r["namespace_id"],
            source_turn_id=r["source_turn_id"],
            source_item_id=r["source_item_id"],
            supersedes_item_id=r["supersedes_relation_id"],
            valid_from=r["valid_from"],
            valid_to=r["valid_to"],
            metadata=json.loads(r["metadata"] or "{}"),
            created_at=r["created_at"] or "",
            updated_at=r["updated_at"] or "",
        )

    @staticmethod
    def _temporal_row(override: TemporalOverride) -> tuple:
        return (
            override.id,
            override.owner_user_id,
            override.namespace_id,
            override.kind,
            override.subject_entity_id,
            override.predicate,
            override.slot_key,
            json.dumps(override.value, ensure_ascii=False),
            override.object_entity_id,
            override.effective_from,
            override.effective_to,
            override.sensitivity,
            override.source_turn_id,
            override.source_item_id,
            override.created_at,
            override.updated_at,
        )

    @staticmethod
    def _row_to_temporal_override(r: sqlite3.Row) -> TemporalOverride:
        return TemporalOverride(
            id=r["id"],
            owner_user_id=r["owner_user_id"],
            namespace_id=r["namespace_id"],
            kind=r["kind"],
            subject_entity_id=r["subject_entity_id"],
            predicate=r["predicate"],
            slot_key=r["slot_key"],
            value=json.loads(r["value_json"]) if r["value_json"] is not None else None,
            object_entity_id=r["object_entity_id"],
            effective_from=r["effective_from"],
            effective_to=r["effective_to"],
            sensitivity=r["sensitivity"],
            source_turn_id=r["source_turn_id"],
            source_item_id=r["source_item_id"],
            created_at=r["created_at"] or "",
            updated_at=r["updated_at"] or "",
        )

    @staticmethod
    def _predicate_row(p: PredicateRecord) -> tuple:
        return (
            p.predicate,
            p.namespace_id,
            p.tier,
            p.owner_user_id,
            p.value_type,
            p.cardinality,
            p.default_sensitivity,
            json.dumps(p.values, ensure_ascii=False),
            json.dumps(p.aliases, ensure_ascii=False),
            p.description,
            json.dumps(p.examples, ensure_ascii=False),
            p.inverse_predicate,
            1 if p.auto_inverse else 0,
            p.created_at,
            p.source_turn_id,
        )

    @staticmethod
    def _row_to_predicate(r: sqlite3.Row) -> PredicateRecord:
        return PredicateRecord(
            predicate=r["predicate"],
            namespace_id=r["namespace_id"],
            tier=r["tier"],
            owner_user_id=r["owner_user_id"],
            value_type=r["value_type"] or "string",
            cardinality=r["cardinality"] or "single_property",
            default_sensitivity=r["default_sensitivity"] or "normal",
            values=json.loads(r["values_json"] or "[]"),
            aliases=json.loads(r["aliases"] or "[]"),
            description=r["description"] or "",
            examples=json.loads(r["examples_json"] or "[]"),
            inverse_predicate=r["inverse_predicate"],
            auto_inverse=bool(r["auto_inverse"]),
            created_at=r["created_at"] or "",
            source_turn_id=r["source_turn_id"],
        )

    @staticmethod
    def _entity_type_row(record: EntityTypeRecord) -> tuple:
        return (
            record.entity_type,
            record.namespace_id,
            record.tier,
            record.owner_user_id,
            record.description,
            json.dumps(record.aliases, ensure_ascii=False),
            record.status,
            record.source_turn_id,
            record.source_item_id,
            record.created_at,
        )

    @staticmethod
    def _row_to_entity_type(row: sqlite3.Row) -> EntityTypeRecord:
        return EntityTypeRecord(
            entity_type=row["entity_type"],
            namespace_id=row["namespace_id"],
            tier=row["tier"],
            owner_user_id=row["owner_user_id"],
            description=row["description"] or "",
            aliases=json.loads(row["aliases"] or "[]"),
            status=row["status"] or "active",
            source_turn_id=row["source_turn_id"],
            source_item_id=row["source_item_id"],
            created_at=row["created_at"] or "",
        )

    @staticmethod
    def _change_row(c: KnowledgeChange) -> tuple:
        return (
            c.id,
            c.target_type,
            c.target_id,
            c.operation,
            c.key,
            c.reason,
            json.dumps(c.before, ensure_ascii=False),
            json.dumps(c.after, ensure_ascii=False),
            c.source_turn_id,
            c.source_item_id,
            c.actor_user_id,
            c.created_at,
        )

    @staticmethod
    def _row_to_change(r: sqlite3.Row) -> KnowledgeChange:
        return KnowledgeChange(
            id=r["id"],
            target_type=r["target_type"],
            target_id=r["target_id"],
            operation=r["operation"],
            key=r["key"],
            reason=r["reason"],
            before=json.loads(r["before_json"]) if r["before_json"] else None,
            after=json.loads(r["after_json"]) if r["after_json"] else None,
            source_turn_id=r["source_turn_id"],
            source_item_id=r["source_item_id"],
            actor_user_id=r["actor_user_id"],
            created_at=r["created_at"] or "",
        )
