"""SQLite-backed knowledge store: entities + property/edge facts.

Standalone SQLite file (separate from memstore). Enforces at-most-one-active
fact per ``(namespace, subject, slot_key)`` via a partial unique index; updates
supersede the prior active fact in a single transaction.
"""

from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path
from typing import Any

from nanobot.knowledge.models import (
    DEFAULT_NAMESPACE,
    DEFAULT_USER,
    STATUS_ACTIVE,
    STATUS_DELETED,
    STATUS_SUPERSEDED,
    Entity,
    Fact,
    KnowledgeChange,
    PredicateRecord,
    new_change_id,
    new_entity_id,
    new_fact_id,
    utcnow,
)
from nanobot.knowledge.predicates import (
    CURATED_PREDICATES,
    MULTI_EDGE,
    MULTI_LITERAL,
    SINGLE_PROPERTY,
    canonicalize_learned_predicate_key,
    derive_slot_key,
    normalize_predicate_key,
    predicate_aliases_by_canonical,
    predicate_spec_from_record,
    resolve_predicate,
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
  tags TEXT,
  status TEXT NOT NULL,
  source_turn_id TEXT,
  source_item_id TEXT,
  metadata TEXT,
  created_at TEXT,
  updated_at TEXT
);

CREATE TABLE IF NOT EXISTS knowledge_facts (
  id TEXT PRIMARY KEY,
  owner_user_id TEXT NOT NULL,
  namespace_id TEXT NOT NULL,
  subject_entity_id TEXT NOT NULL,
  predicate TEXT NOT NULL,
  slot_key TEXT NOT NULL,
  value TEXT,
  value_type TEXT NOT NULL,
  object_entity_id TEXT,
  confidence REAL,
  sensitivity TEXT,
  status TEXT NOT NULL,
  source_turn_id TEXT,
  source_item_id TEXT,
  supersedes_fact_id TEXT,
  valid_from TEXT,
  valid_to TEXT,
  metadata TEXT,
  created_at TEXT,
  updated_at TEXT
);

CREATE UNIQUE INDEX IF NOT EXISTS ux_facts_one_active
  ON knowledge_facts(namespace_id, subject_entity_id, slot_key)
  WHERE status = 'active';

CREATE INDEX IF NOT EXISTS ix_facts_lookup
  ON knowledge_facts(namespace_id, subject_entity_id, predicate, status);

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
    "tags status source_turn_id source_item_id metadata created_at updated_at"
).split()

_FACT_COLUMNS = (
    "id owner_user_id namespace_id subject_entity_id predicate slot_key value "
    "value_type object_entity_id confidence sensitivity status source_turn_id "
    "source_item_id supersedes_fact_id valid_from valid_to metadata created_at "
    "updated_at"
).split()

_PREDICATE_COLUMNS = (
    "predicate namespace_id tier owner_user_id value_type cardinality "
    "default_sensitivity object_type subject_types values_json aliases description "
    "inverse_predicate auto_inverse created_at source_turn_id"
).split()

_CHANGE_COLUMNS = (
    "id target_type target_id operation key before_json after_json "
    "source_turn_id source_item_id actor_user_id created_at"
).split()

_PREDICATE_SCHEMA_ADDITIONS = {
    "object_type": "TEXT",
    "subject_types": "TEXT",
    "values_json": "TEXT",
    "description": "TEXT",
    "inverse_predicate": "TEXT",
    "auto_inverse": "INTEGER DEFAULT 0",
}


class KnowledgeStore:
    """Entity + fact CRUD with supersede-on-update."""

    def __init__(self, db_path: str | Path) -> None:
        self._path = str(db_path)
        self._conn = sqlite3.connect(self._path)
        self._conn.row_factory = sqlite3.Row
        self._conn.executescript(_SCHEMA)
        self._conn.commit()
        self._ensure_predicate_schema()
        self._seed_curated_predicates()

    def _ensure_predicate_schema(self) -> None:
        """Add predicate-registry columns missing from older local DBs."""
        existing = {
            row["name"]
            for row in self._conn.execute("PRAGMA table_info(knowledge_predicates)")
        }
        for column, column_type in _PREDICATE_SCHEMA_ADDITIONS.items():
            if column not in existing:
                self._conn.execute(
                    f"ALTER TABLE knowledge_predicates ADD COLUMN {column} {column_type}"
                )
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
                    object_type=spec.object_type,
                    subject_types=list(spec.subject_types),
                    values=list(spec.values or []),
                    aliases=aliases.get(predicate, []),
                    description=spec.description,
                    inverse_predicate=spec.inverse_predicate,
                    auto_inverse=spec.auto_inverse,
                )
            )

    def close(self) -> None:
        self._conn.close()

    # --- predicates -------------------------------------------------------

    def upsert_predicate(self, record: PredicateRecord) -> PredicateRecord:
        """Insert/update a predicate registry row."""
        now = utcnow()
        existing = self.get_predicate_record(
            record.predicate,
            namespace_id=record.namespace_id,
        )
        record.created_at = existing.created_at if existing else (record.created_at or now)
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
        """Resolve a key/alias through curated aliases, then the DB registry.

        Unknown keys are returned as learned-predicate candidates with ``spec``
        None. The write path registers them if they pass policy.
        """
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
        cardinality: str = SINGLE_PROPERTY,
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
            entity.id = new_entity_id(entity.entity_type)
        entity.updated_at = now
        existing = self.get_entity(entity.id)
        entity.created_at = existing.created_at if existing else (entity.created_at or now)
        self._conn.execute(
            f"INSERT OR REPLACE INTO knowledge_entities "
            f"({','.join(_ENTITY_COLUMNS)}) "
            f"VALUES ({','.join('?' for _ in _ENTITY_COLUMNS)})",
            self._entity_row(entity),
        )
        self._conn.commit()
        return entity

    def get_entity(self, entity_id: str) -> Entity | None:
        row = self._conn.execute(
            "SELECT * FROM knowledge_entities WHERE id = ?", (entity_id,)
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
        sql.append("LIMIT ?")
        params.append(limit)
        rows = self._conn.execute(" ".join(sql), params).fetchall()
        entities = [self._row_to_entity(r) for r in rows]
        if text:
            needle = text.strip().lower()
            entities = [
                e
                for e in entities
                if needle in e.canonical_name.lower()
                or any(needle in a.lower() for a in e.aliases)
            ]
        return entities

    # --- facts ------------------------------------------------------------

    def _validate_fact_entities(self, fact: Fact) -> None:
        """Ensure fact endpoints are stored entity ids, not raw labels."""
        if not fact.subject_entity_id or self.get_entity(fact.subject_entity_id) is None:
            raise ValueError(
                "fact.subject_entity_id must reference an existing entity: "
                f"{fact.subject_entity_id!r}"
            )
        if fact.object_entity_id and self.get_entity(fact.object_entity_id) is None:
            raise ValueError(
                "fact.object_entity_id must reference an existing entity: "
                f"{fact.object_entity_id!r}"
            )

    def upsert_fact(self, fact: Fact) -> Fact:
        """Insert ``fact`` as active, superseding any prior active in the same slot.

        No-op (returns the existing fact) when the active fact already holds the
        same value/object — avoids churning history on idempotent writes.
        """
        self._validate_fact_entities(fact)
        fact.slot_key = self._derive_slot_key(
            fact.predicate,
            fact.object_entity_id,
            fact.value,
        )
        now = utcnow()
        with self._conn:  # single transaction
            prior = self._conn.execute(
                "SELECT * FROM knowledge_facts WHERE namespace_id = ? AND "
                "subject_entity_id = ? AND slot_key = ? AND status = ?",
                (fact.namespace_id, fact.subject_entity_id, fact.slot_key, STATUS_ACTIVE),
            ).fetchone()
            if prior is not None:
                prior_fact = self._row_to_fact(prior)
                if prior_fact.value == fact.value and (
                    prior_fact.object_entity_id == fact.object_entity_id
                ):
                    return prior_fact
                self._conn.execute(
                    "UPDATE knowledge_facts SET status = ?, valid_to = ?, updated_at = ? "
                    "WHERE id = ?",
                    (STATUS_SUPERSEDED, now, now, prior_fact.id),
                )
                fact.supersedes_fact_id = prior_fact.id

            fact.id = fact.id or new_fact_id()
            fact.status = STATUS_ACTIVE
            fact.created_at = fact.created_at or now
            fact.updated_at = now
            fact.valid_from = fact.valid_from or now
            self._conn.execute(
                f"INSERT INTO knowledge_facts "
                f"({','.join(_FACT_COLUMNS)}) "
                f"VALUES ({','.join('?' for _ in _FACT_COLUMNS)})",
                self._fact_row(fact),
            )
            self._insert_change(
                KnowledgeChange(
                    id="",
                    target_type="fact",
                    target_id=fact.id,
                    operation="set",
                    key=fact.predicate,
                    before=self._fact_snapshot(prior_fact) if prior is not None else None,
                    after=self._fact_snapshot(fact),
                    source_turn_id=fact.source_turn_id,
                    source_item_id=fact.source_item_id,
                    actor_user_id=fact.owner_user_id,
                    created_at=now,
                )
            )
        return fact

    def get_fact(
        self,
        *,
        subject_entity_id: str,
        predicate: str,
        namespace_id: str = DEFAULT_NAMESPACE,
        owner_user_id: str | None = None,
    ) -> Fact | None:
        """The single active fact for a single-valued predicate (else the first)."""
        sql = [
            "SELECT * FROM knowledge_facts WHERE namespace_id = ? AND "
            "subject_entity_id = ? AND predicate = ? AND status = ?"
        ]
        params: list[Any] = [namespace_id, subject_entity_id, predicate, STATUS_ACTIVE]
        if owner_user_id is not None:
            sql.append("AND owner_user_id = ?")
            params.append(owner_user_id)
        sql.append("ORDER BY updated_at DESC LIMIT 1")
        row = self._conn.execute(
            " ".join(sql),
            params,
        ).fetchone()
        return self._row_to_fact(row) if row else None

    def search_facts(
        self,
        *,
        subject_entity_id: str | None = None,
        predicates: list[str] | None = None,
        namespace_ids: list[str] | None = None,
        include_sensitive: bool = False,
        owner_user_id: str | None = None,
        limit: int = 50,
    ) -> list[Fact]:
        sql = ["SELECT * FROM knowledge_facts WHERE status = ?"]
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
            sql.append(f"AND predicate IN ({','.join('?' for _ in predicates)})")
            params.extend(predicates)
        if not include_sensitive:
            sql.append(f"AND sensitivity NOT IN ({','.join('?' for _ in _PRIVATE)})")
            params.extend(_PRIVATE)
        sql.append("LIMIT ?")
        params.append(limit)
        rows = self._conn.execute(" ".join(sql), params).fetchall()
        return [self._row_to_fact(r) for r in rows]

    def delete_fact(self, fact_id: str) -> None:
        """Soft delete: mark the fact ``deleted`` (frees its active slot)."""
        now = utcnow()
        with self._conn:
            prior = self._conn.execute(
                "SELECT * FROM knowledge_facts WHERE id = ?",
                (fact_id,),
            ).fetchone()
            if prior is None:
                return
            prior_fact = self._row_to_fact(prior)
            self._conn.execute(
                "UPDATE knowledge_facts SET status = ?, valid_to = ?, updated_at = ? "
                "WHERE id = ?",
                (STATUS_DELETED, now, now, fact_id),
            )
            after_fact = self._row_to_fact(
                self._conn.execute(
                    "SELECT * FROM knowledge_facts WHERE id = ?",
                    (fact_id,),
                ).fetchone()
            )
            self._insert_change(
                KnowledgeChange(
                    id="",
                    target_type="fact",
                    target_id=fact_id,
                    operation="delete",
                    key=prior_fact.predicate,
                    before=self._fact_snapshot(prior_fact),
                    after=self._fact_snapshot(after_fact),
                    source_turn_id=after_fact.source_turn_id,
                    source_item_id=after_fact.source_item_id,
                    actor_user_id=after_fact.owner_user_id,
                    created_at=now,
                )
            )

    def hard_delete_fact(self, fact_id: str) -> bool:
        """Physically remove one fact row. Intended for local debug cleanup."""
        with self._conn:
            cursor = self._conn.execute(
                "DELETE FROM knowledge_facts WHERE id = ?",
                (fact_id,),
            )
        return cursor.rowcount > 0

    def hard_delete_entity(self, entity_id: str) -> dict[str, int]:
        """Physically remove an entity and every fact attached to it.

        Attached facts include both outgoing facts where the entity is the
        subject and edge facts where the entity is the object.
        """
        with self._conn:
            fact_cursor = self._conn.execute(
                "DELETE FROM knowledge_facts "
                "WHERE subject_entity_id = ? OR object_entity_id = ?",
                (entity_id, entity_id),
            )
            entity_cursor = self._conn.execute(
                "DELETE FROM knowledge_entities WHERE id = ?",
                (entity_id,),
            )
        return {
            "entities": max(entity_cursor.rowcount, 0),
            "facts": max(fact_cursor.rowcount, 0),
        }

    def history(
        self,
        *,
        subject_entity_id: str,
        predicate: str,
        namespace_id: str = DEFAULT_NAMESPACE,
    ) -> list[Fact]:
        """All facts (active + superseded + deleted) for a predicate, newest first."""
        rows = self._conn.execute(
            "SELECT * FROM knowledge_facts WHERE namespace_id = ? AND "
            "subject_entity_id = ? AND predicate = ? ORDER BY created_at DESC",
            (namespace_id, subject_entity_id, predicate),
        ).fetchall()
        return [self._row_to_fact(r) for r in rows]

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

    # --- row (de)serialization -------------------------------------------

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

    @staticmethod
    def _fact_snapshot(f: Fact) -> dict[str, Any]:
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
            "supersedes_fact_id": f.supersedes_fact_id,
            "valid_from": f.valid_from,
            "valid_to": f.valid_to,
            "created_at": f.created_at,
            "updated_at": f.updated_at,
        }

    @staticmethod
    def _entity_row(e: Entity) -> tuple:
        return (
            e.id, e.owner_user_id, e.namespace_id, e.entity_type, e.canonical_name,
            json.dumps(e.aliases, ensure_ascii=False), e.description,
            json.dumps(e.tags, ensure_ascii=False), e.status, e.source_turn_id,
            e.source_item_id, json.dumps(e.metadata, ensure_ascii=False),
            e.created_at, e.updated_at,
        )

    @staticmethod
    def _row_to_entity(r: sqlite3.Row) -> Entity:
        return Entity(
            id=r["id"], entity_type=r["entity_type"],
            canonical_name=r["canonical_name"] or "",
            aliases=json.loads(r["aliases"] or "[]"),
            description=r["description"] or "",
            tags=json.loads(r["tags"] or "[]"), status=r["status"],
            owner_user_id=r["owner_user_id"], namespace_id=r["namespace_id"],
            source_turn_id=r["source_turn_id"], source_item_id=r["source_item_id"],
            metadata=json.loads(r["metadata"] or "{}"),
            created_at=r["created_at"] or "", updated_at=r["updated_at"] or "",
        )

    @staticmethod
    def _fact_row(f: Fact) -> tuple:
        return (
            f.id, f.owner_user_id, f.namespace_id, f.subject_entity_id, f.predicate,
            f.slot_key, json.dumps(f.value, ensure_ascii=False), f.value_type,
            f.object_entity_id, f.confidence, f.sensitivity, f.status,
            f.source_turn_id, f.source_item_id, f.supersedes_fact_id, f.valid_from,
            f.valid_to, json.dumps(f.metadata, ensure_ascii=False), f.created_at,
            f.updated_at,
        )

    @staticmethod
    def _row_to_fact(r: sqlite3.Row) -> Fact:
        return Fact(
            id=r["id"], subject_entity_id=r["subject_entity_id"],
            predicate=r["predicate"], slot_key=r["slot_key"],
            value=json.loads(r["value"]) if r["value"] is not None else None,
            value_type=r["value_type"], object_entity_id=r["object_entity_id"],
            confidence=r["confidence"], sensitivity=r["sensitivity"], status=r["status"],
            owner_user_id=r["owner_user_id"], namespace_id=r["namespace_id"],
            source_turn_id=r["source_turn_id"], source_item_id=r["source_item_id"],
            supersedes_fact_id=r["supersedes_fact_id"], valid_from=r["valid_from"],
            valid_to=r["valid_to"], metadata=json.loads(r["metadata"] or "{}"),
            created_at=r["created_at"] or "", updated_at=r["updated_at"] or "",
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
            p.object_type,
            json.dumps(p.subject_types, ensure_ascii=False),
            json.dumps(p.values, ensure_ascii=False),
            json.dumps(p.aliases, ensure_ascii=False),
            p.description,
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
            cardinality=r["cardinality"] or SINGLE_PROPERTY,
            default_sensitivity=r["default_sensitivity"] or "normal",
            object_type=r["object_type"],
            subject_types=json.loads(r["subject_types"] or "[]"),
            values=json.loads(r["values_json"] or "[]"),
            aliases=json.loads(r["aliases"] or "[]"),
            description=r["description"] or "",
            inverse_predicate=r["inverse_predicate"],
            auto_inverse=bool(r["auto_inverse"]),
            created_at=r["created_at"] or "",
            source_turn_id=r["source_turn_id"],
        )

    @staticmethod
    def _change_row(c: KnowledgeChange) -> tuple:
        return (
            c.id,
            c.target_type,
            c.target_id,
            c.operation,
            c.key,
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
            before=json.loads(r["before_json"]) if r["before_json"] is not None else None,
            after=json.loads(r["after_json"]) if r["after_json"] is not None else None,
            source_turn_id=r["source_turn_id"],
            source_item_id=r["source_item_id"],
            actor_user_id=r["actor_user_id"],
            created_at=r["created_at"] or "",
        )
