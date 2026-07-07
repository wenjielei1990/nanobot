"""SQLite-backed knowledge store: entities + property/edge facts.

Standalone SQLite file (separate from memstore). Enforces at-most-one-active
fact per ``(namespace, subject, slot_key)`` via a partial unique index; updates
supersede the prior active fact in a single transaction.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from nanobot.knowledge.models import (
    DEFAULT_NAMESPACE,
    STATUS_ACTIVE,
    STATUS_DELETED,
    STATUS_SUPERSEDED,
    Entity,
    Fact,
    new_entity_id,
    new_fact_id,
    utcnow,
)
from nanobot.knowledge.predicates import (
    CURATED_PREDICATES,
    LEGACY_STORED_PREDICATE_MIGRATIONS,
    derive_slot_key,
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
  aliases TEXT,
  created_at TEXT,
  source_turn_id TEXT,
  PRIMARY KEY (predicate, namespace_id)
);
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


class KnowledgeStore:
    """Entity + fact CRUD with supersede-on-update."""

    def __init__(self, db_path: str | Path) -> None:
        self._path = str(db_path)
        self._conn = sqlite3.connect(self._path)
        self._conn.row_factory = sqlite3.Row
        self._conn.executescript(_SCHEMA)
        self._conn.commit()
        self._migrate_legacy_predicates()

    def close(self) -> None:
        self._conn.close()

    def _migrate_legacy_predicates(self) -> None:
        """Move old experimental predicate names onto canonical curated keys."""
        if not LEGACY_STORED_PREDICATE_MIGRATIONS:
            return
        placeholders = ",".join("?" for _ in LEGACY_STORED_PREDICATE_MIGRATIONS)
        rows = self._conn.execute(
            f"SELECT * FROM knowledge_facts WHERE predicate IN ({placeholders})",
            tuple(LEGACY_STORED_PREDICATE_MIGRATIONS),
        ).fetchall()
        if not rows:
            return

        now = utcnow()
        with self._conn:
            for row in rows:
                canonical = LEGACY_STORED_PREDICATE_MIGRATIONS[row["predicate"]]
                spec = CURATED_PREDICATES.get(canonical)
                value = json.loads(row["value"]) if row["value"] is not None else None
                if spec is not None and value is not None and row["object_entity_id"] is None:
                    normalized = spec.normalize(str(value))
                    if normalized is None:
                        continue
                    value = normalized
                slot_key = derive_slot_key(canonical, row["object_entity_id"], value)

                if row["status"] == STATUS_ACTIVE:
                    conflict = self._conn.execute(
                        "SELECT id FROM knowledge_facts WHERE namespace_id = ? AND "
                        "subject_entity_id = ? AND slot_key = ? AND status = ? "
                        "AND id != ?",
                        (
                            row["namespace_id"],
                            row["subject_entity_id"],
                            slot_key,
                            STATUS_ACTIVE,
                            row["id"],
                        ),
                    ).fetchone()
                    if conflict is not None:
                        self._conn.execute(
                            "UPDATE knowledge_facts SET status = ?, valid_to = ?, "
                            "updated_at = ?, supersedes_fact_id = ? WHERE id = ?",
                            (
                                STATUS_SUPERSEDED,
                                now,
                                now,
                                conflict["id"],
                                row["id"],
                            ),
                        )
                        continue

                self._conn.execute(
                    "UPDATE knowledge_facts SET predicate = ?, slot_key = ?, value = ?, "
                    "value_type = ?, sensitivity = ?, updated_at = ? WHERE id = ?",
                    (
                        canonical,
                        slot_key,
                        json.dumps(value, ensure_ascii=False),
                        spec.value_type if spec else row["value_type"],
                        spec.sensitivity if spec else row["sensitivity"],
                        now,
                        row["id"],
                    ),
                )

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
        fact.slot_key = derive_slot_key(fact.predicate, fact.object_entity_id, fact.value)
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
        self._conn.execute(
            "UPDATE knowledge_facts SET status = ?, valid_to = ?, updated_at = ? "
            "WHERE id = ?",
            (STATUS_DELETED, now, now, fact_id),
        )
        self._conn.commit()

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

    # --- row (de)serialization -------------------------------------------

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
