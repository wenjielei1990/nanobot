"""Runtime-facing knowledge backend.

This facade sits between agent tools/runtime code and the lower-level
``KnowledgeStore`` / ``KnowledgeWriter`` pieces. The backend owns the stable
read/write API; tools are only adapters for LLM interaction.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

from nanobot.knowledge.fact_normalizer import normalize_facts
from nanobot.knowledge.models import DEFAULT_NAMESPACE, DEFAULT_USER, Entity, Fact
from nanobot.knowledge.predicates import resolve_predicate
from nanobot.knowledge.resolver import EntityResolver
from nanobot.knowledge.store import KnowledgeStore
from nanobot.knowledge.writer import KnowledgeWriter, WriteResult


@dataclass
class EntityResult:
    """Compact entity view returned by the runtime backend."""

    entity_id: str
    entity_type: str
    canonical_name: str
    aliases: list[str]
    description: str
    tags: list[str]
    namespace_id: str
    owner_user_id: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class FactResult:
    """Compact fact view returned by the runtime backend."""

    fact_id: str
    subject_entity_id: str
    predicate: str
    value: Any
    value_type: str
    object_entity_id: str | None
    sensitivity: str
    namespace_id: str
    owner_user_id: str
    updated_at: str
    subject: EntityResult | None = None
    object_entity: EntityResult | None = None

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        if self.subject is not None:
            data["subject"] = self.subject.to_dict()
        if self.object_entity is not None:
            data["object_entity"] = self.object_entity.to_dict()
        return data


class KnowledgeBackend:
    """Agent/runtime API for structured personal knowledge."""

    def __init__(
        self,
        store: KnowledgeStore,
        *,
        writer: KnowledgeWriter | None = None,
    ) -> None:
        self._store = store
        self._writer = writer or KnowledgeWriter(store)
        self._resolver = EntityResolver(store)

    @classmethod
    def from_writer(cls, writer: KnowledgeWriter) -> "KnowledgeBackend":
        """Compatibility constructor for older wiring that already has a writer."""
        return cls(writer.store, writer=writer)

    def remember_fact(
        self,
        *,
        subject: str,
        key: str,
        value: Any,
        request_user_id: str = DEFAULT_USER,
        source_turn_id: str | None = None,
        source_item_id: str | None = None,
    ) -> WriteResult:
        """Write a durable fact through the server-side normalization pipeline."""
        return self._writer.remember_fact(
            subject=subject,
            key=key,
            value=value,
            request_user_id=request_user_id,
            source_turn_id=source_turn_id,
            source_item_id=source_item_id,
        )

    def remember_facts(
        self,
        *,
        facts: list[dict[str, Any]],
        request_user_id: str = DEFAULT_USER,
        source_turn_id: str | None = None,
        source_item_id: str | None = None,
        limit: int = 20,
    ) -> list[WriteResult]:
        """Write several durable facts through the same normalization pipeline."""
        results: list[WriteResult] = []
        for fact in normalize_facts(facts)[: max(limit, 1)]:
            results.append(
                self.remember_fact(
                    subject=str(fact.get("subject", "")),
                    key=str(fact.get("key", "")),
                    value=fact.get("value"),
                    request_user_id=request_user_id,
                    source_turn_id=source_turn_id,
                    source_item_id=source_item_id,
                )
            )
        return results

    @staticmethod
    def normalize_facts(facts: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Compatibility wrapper around the knowledge fact normalizer."""
        return normalize_facts(facts)

    def confirm_fact(
        self,
        *,
        confirmation_id: str,
        request_user_id: str = DEFAULT_USER,
    ) -> WriteResult:
        """Confirm and save a previously pending sensitive fact."""
        return self._writer.confirm_pending_fact(
            confirmation_id,
            request_user_id=request_user_id,
        )

    def hard_delete_fact(self, *, fact_id: str) -> bool:
        """Physically delete a fact row for local debug cleanup."""
        return self._store.hard_delete_fact(fact_id)

    def hard_delete_entity(self, *, entity_id: str) -> dict[str, int]:
        """Physically delete an entity and all facts attached to it."""
        return self._store.hard_delete_entity(entity_id)

    def search_entities(
        self,
        *,
        query: str,
        entity_types: list[str] | None = None,
        request_user_id: str = DEFAULT_USER,
        namespace_ids: list[str] | None = None,
        limit: int = 10,
    ) -> list[EntityResult]:
        """Search entities by name/alias within the request user's visible namespaces."""
        del request_user_id  # Entity visibility is namespace-scoped in V1.
        namespaces = namespace_ids or [DEFAULT_NAMESPACE]
        types = entity_types or [None]
        results: list[EntityResult] = []
        seen: set[str] = set()

        for namespace_id in namespaces:
            for entity_type in types:
                for entity in self._store.search_entities(
                    entity_type=entity_type,
                    text=query,
                    namespace_id=namespace_id,
                    limit=max(limit, 1),
                ):
                    if entity.id in seen:
                        continue
                    seen.add(entity.id)
                    results.append(self._entity_result(entity))
                    if len(results) >= limit:
                        return results
        return results

    def list_facts(
        self,
        *,
        subject: str | None = None,
        subject_entity_id: str | None = None,
        predicates: list[str] | None = None,
        request_user_id: str = DEFAULT_USER,
        namespace_ids: list[str] | None = None,
        include_sensitive: bool = False,
        limit: int = 20,
    ) -> list[FactResult]:
        """List active facts, optionally scoped to a subject and/or predicates."""
        resolved_subject_id = subject_entity_id
        if resolved_subject_id is None and subject:
            resolved_subject_id = self._resolver.resolve(
                subject,
                request_user_id=request_user_id,
                create=False,
            )
            if resolved_subject_id is None:
                return []

        canonical_predicates = None
        if predicates:
            canonical_predicates = [
                resolve_predicate(predicate)[0] for predicate in predicates if predicate
            ]

        facts = self._store.search_facts(
            subject_entity_id=resolved_subject_id,
            predicates=canonical_predicates,
            namespace_ids=namespace_ids or self._visible_fact_namespaces(request_user_id),
            include_sensitive=include_sensitive,
            limit=max(limit, 1),
        )
        return [self._fact_result(fact) for fact in facts]

    @staticmethod
    def _visible_fact_namespaces(request_user_id: str) -> list[str]:
        return [DEFAULT_NAMESPACE, f"personal:{request_user_id}"]

    @staticmethod
    def _entity_result(entity: Entity) -> EntityResult:
        return EntityResult(
            entity_id=entity.id,
            entity_type=entity.entity_type,
            canonical_name=entity.canonical_name,
            aliases=list(entity.aliases),
            description=entity.description,
            tags=list(entity.tags),
            namespace_id=entity.namespace_id,
            owner_user_id=entity.owner_user_id,
        )

    def _fact_result(self, fact: Fact) -> FactResult:
        subject = self._store.get_entity(fact.subject_entity_id)
        object_entity = (
            self._store.get_entity(fact.object_entity_id)
            if fact.object_entity_id
            else None
        )
        return FactResult(
            fact_id=fact.id,
            subject_entity_id=fact.subject_entity_id,
            predicate=fact.predicate,
            value=fact.value,
            value_type=fact.value_type,
            object_entity_id=fact.object_entity_id,
            sensitivity=fact.sensitivity,
            namespace_id=fact.namespace_id,
            owner_user_id=fact.owner_user_id,
            updated_at=fact.updated_at,
            subject=self._entity_result(subject) if subject else None,
            object_entity=self._entity_result(object_entity) if object_entity else None,
        )
