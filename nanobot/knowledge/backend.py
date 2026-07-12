"""Runtime-facing knowledge backend.

This facade sits between agent tools/runtime code and the lower-level
``KnowledgeStore`` / ``KnowledgeWriter`` pieces. The backend owns the stable
read/write API; tools are only adapters for LLM interaction.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Any

from nanobot.knowledge.current_view import KnowledgeCurrentViewResolver
from nanobot.knowledge.models import (
    DEFAULT_NAMESPACE,
    DEFAULT_USER,
    ENTITY_TYPES,
    SENSITIVITY_LEVELS,
    STATUS_ACTIVE,
    Entity,
    KnowledgeItem,
    PredicateRecord,
)
from nanobot.knowledge.predicates import (
    MULTI_EDGE,
    MULTI_LITERAL,
    SINGLE_EDGE,
    SINGLE_PROPERTY,
    PredicateSpec,
    canonicalize_learned_predicate_key,
    namespace_for,
    predicate_spec_from_record,
)
from nanobot.knowledge.resolver import EntityResolver
from nanobot.knowledge.search import KnowledgeSearchEngine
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
    summary: str
    tags: list[str]
    namespace_id: str
    owner_user_id: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class KnowledgeItemResult:
    """Compact current property/relation view returned by the runtime backend."""

    item_id: str
    subject_entity_id: str
    predicate: str
    value: Any
    value_type: str
    object_entity_id: str | None
    sensitivity: str
    namespace_id: str
    owner_user_id: str
    updated_at: str
    source: str = "baseline"
    override_id: str | None = None
    effective_from: str | None = None
    effective_to: str | None = None
    subject: EntityResult | None = None
    object_entity: EntityResult | None = None

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        if self.subject is not None:
            data["subject"] = self.subject.to_dict()
        if self.object_entity is not None:
            data["object_entity"] = self.object_entity.to_dict()
        return data


@dataclass
class EntityPropertyResult:
    """One current literal property on an entity card."""

    item_id: str
    key: str
    value: Any
    value_type: str
    sensitivity: str
    namespace_id: str
    owner_user_id: str
    updated_at: str
    source: str = "baseline"
    override_id: str | None = None
    effective_from: str | None = None
    effective_to: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class EntityRelationResult:
    """One current relation edge projected onto an entity card."""

    item_id: str
    relation_type: str
    subject_entity_id: str
    object_entity_id: str
    sensitivity: str
    namespace_id: str
    owner_user_id: str
    updated_at: str
    source: str = "baseline"
    override_id: str | None = None
    effective_from: str | None = None
    effective_to: str | None = None
    subject: EntityResult | None = None
    object_entity: EntityResult | None = None

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        if self.subject is not None:
            data["subject"] = self.subject.to_dict()
        if self.object_entity is not None:
            data["object_entity"] = self.object_entity.to_dict()
        return data


@dataclass
class EntityCardResult:
    """Current-view knowledge card assembled from one entity and active items."""

    entity: EntityResult
    properties: list[EntityPropertyResult]
    outgoing_relations: list[EntityRelationResult]
    incoming_relations: list[EntityRelationResult]

    def to_dict(self) -> dict[str, Any]:
        return {
            "entity": self.entity.to_dict(),
            "properties": [item.to_dict() for item in self.properties],
            "outgoing_relations": [
                item.to_dict() for item in self.outgoing_relations
            ],
            "incoming_relations": [
                item.to_dict() for item in self.incoming_relations
            ],
            "counts": {
                "properties": len(self.properties),
                "outgoing_relations": len(self.outgoing_relations),
                "incoming_relations": len(self.incoming_relations),
            },
        }


@dataclass
class EntityCardSearchResult:
    """Ranked entity-card search hit with lightweight match metadata."""

    card: EntityCardResult
    score: float
    matched_fields: list[str]
    matched_predicates: list[str]
    match_reasons: list[str]

    def to_dict(self) -> dict[str, Any]:
        return {
            "entity": self.card.entity.to_dict(),
            "score": round(self.score, 3),
            "matched_fields": list(self.matched_fields),
            "matched_predicates": list(self.matched_predicates),
            "match_reasons": list(self.match_reasons),
            "counts": self.card.to_dict()["counts"],
        }


@dataclass
class GraphEntityResult:
    """One entity declaration resolved/created by a graph write."""

    ref: str
    status: str
    entity: EntityResult | None = None
    candidates: list[EntityResult] | None = None
    message: str = ""

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        if self.entity is not None:
            data["entity"] = self.entity.to_dict()
        if self.candidates is not None:
            data["candidates"] = [candidate.to_dict() for candidate in self.candidates]
        return data


@dataclass
class GraphPredicateResult:
    """One predicate declaration resolved/created by a graph write."""

    predicate: str
    status: str
    record: PredicateRecord | None = None
    message: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class GraphWriteResult:
    """Result of one explicit graph batch write."""

    predicates: list[GraphPredicateResult]
    entities: list[GraphEntityResult]
    writes: list[WriteResult]
    deletes: list[WriteResult] = field(default_factory=list)


class KnowledgeBackend:
    """Agent/runtime API for structured personal knowledge."""

    _PREDICATE_SOURCES = {"existing", "declared"}

    def __init__(
        self,
        store: KnowledgeStore,
        *,
        writer: KnowledgeWriter | None = None,
    ) -> None:
        self._store = store
        self._writer = writer or KnowledgeWriter(store)
        self._resolver = EntityResolver(store)
        self._current_view = KnowledgeCurrentViewResolver(store)

    def _write_property_or_relation(
        self,
        *,
        subject: str,
        key: str,
        value: Any,
        request_user_id: str = DEFAULT_USER,
        source_turn_id: str | None = None,
        source_item_id: str | None = None,
        allow_learned_predicate: bool = True,
    ) -> WriteResult:
        """Write one normalized property/relation through the writer pipeline."""
        return self._writer.write_item(
            subject=subject,
            key=key,
            value=value,
            request_user_id=request_user_id,
            source_turn_id=source_turn_id,
            source_item_id=source_item_id,
            allow_learned_predicate=allow_learned_predicate,
        )

    def remember_graph(
        self,
        *,
        predicates: list[dict[str, Any]] | None = None,
        entities: list[dict[str, Any]],
        properties: list[dict[str, Any]] | None = None,
        relations: list[dict[str, Any]] | None = None,
        deletes: list[dict[str, Any]] | None = None,
        request_user_id: str = DEFAULT_USER,
        source_turn_id: str | None = None,
        source_item_id: str | None = None,
        entity_limit: int = 20,
        write_limit: int = 40,
    ) -> GraphWriteResult:
        """Write an explicit entity property/relation graph chosen by the model.

        The model owns semantic decomposition. The backend only resolves local
        refs to entity ids, creates/updates declared entities, then routes each
        property/relation write through the validation/confirmation writer path.
        """
        preexisting_predicates = {
            record.predicate
            for record in self._store.list_predicates(include_learned=True, limit=1000)
        }
        predicate_results: list[GraphPredicateResult] = []
        staged_predicate_records: dict[str, PredicateRecord] = {}
        staged_predicate_results: dict[str, GraphPredicateResult] = {}
        for item in (predicates or []):
            result = self._stage_graph_predicate(
                item,
                request_user_id=request_user_id,
                source_turn_id=source_turn_id,
            )
            predicate_results.append(result)
            if result.status == "unused" and result.record is not None:
                staged_predicate_records[result.predicate] = result.record
                staged_predicate_results[result.predicate] = result
        declared_predicates = set(staged_predicate_records)

        ref_map: dict[str, str] = {}
        declared_refs = {
            str(item.get("ref") or item.get("name") or "").strip()
            for item in entities
            if str(item.get("ref") or item.get("name") or "").strip()
        }
        entity_results: list[GraphEntityResult] = []
        for item in entities[: max(entity_limit, 1)]:
            result = self._resolve_graph_entity(
                item,
                request_user_id=request_user_id,
            )
            entity_results.append(result)
            if result.entity is not None and result.ref:
                ref_map[result.ref] = result.entity.entity_id

        writes = self._graph_write_items(
            properties=properties or [],
            relations=relations or [],
            declared_predicates=declared_predicates,
        )
        temporal_deletes = {
            str(item.get("override_id") or ""): item
            for item in (deletes or [])
            if item.get("kind") == "temporal_override" and item.get("override_id")
        }
        consumed_temporal_deletes: dict[str, WriteResult] = {}
        write_results: list[WriteResult] = []
        for item in writes[: max(write_limit, 1)]:
            key = str(item.get("predicate") or item.get("key") or "").strip()
            predicate, spec = self._resolve_graph_predicate(
                key,
                staged_predicate_records,
            )
            predicate_source = str(
                item.get("predicate_source") or item.get("predicateSource") or ""
            ).strip().lower()
            source_error = self._validate_graph_predicate_source(
                predicate=predicate,
                predicate_source=predicate_source,
                preexisting_predicates=preexisting_predicates,
                declared_predicates=declared_predicates,
            )
            if source_error is not None:
                write_results.append(source_error)
                continue
            if spec is None:
                write_results.append(
                    WriteResult(
                        status="needs_clarification",
                        predicate=predicate,
                        value=item.get("value") if "value" in item else item.get("object"),
                        message=(
                            f"predicate {predicate!r} is not registered; declare it "
                            "in graph predicates[] before using it"
                        ),
                    )
                )
                continue
            kind_error = self._validate_graph_item_kind(
                kind=str(item.get("kind") or "").strip(),
                predicate=predicate,
                spec=spec,
            )
            if kind_error is not None:
                write_results.append(kind_error)
                continue
            subject_raw = str(item.get("subject") or "").strip()
            if subject_raw in declared_refs and subject_raw not in ref_map:
                write_results.append(
                    WriteResult(
                        status="needs_clarification",
                        predicate=key,
                        message=f"entity ref {subject_raw!r} did not resolve",
                    )
                )
                continue
            subject = self._graph_ref_value(subject_raw, ref_map)
            if "object" in item and item.get("object") is not None:
                object_raw = str(item.get("object") or "").strip()
                if object_raw in declared_refs and object_raw not in ref_map:
                    write_results.append(
                        WriteResult(
                            status="needs_clarification",
                            predicate=key,
                            message=f"entity ref {object_raw!r} did not resolve",
                        )
                    )
                    continue
                value = self._graph_ref_value(object_raw, ref_map)
            else:
                value = item.get("value")
            if predicate in staged_predicate_records:
                record = staged_predicate_records[predicate]
                declared_error = self._validate_write_against_declared_predicate(
                    predicate=predicate,
                    spec=spec,
                    subject=subject,
                    value=value,
                    request_user_id=request_user_id,
                )
                if declared_error is not None:
                    write_results.append(declared_error)
                    continue
                staged_result = staged_predicate_results[predicate]
                if staged_result.status == "unused":
                    persisted = self._store.upsert_predicate(record)
                    staged_result.status = "created"
                    staged_result.record = persisted
                    staged_result.message = ""
            if any(
                item.get(field) not in (None, "")
                for field in ("effective_from", "effective_to", "override_id")
            ):
                replacement_id = None
                replacement_effective_at = None
                if not item.get("override_id") and temporal_deletes:
                    expected_subject = (
                        spec.subject_types[0] if len(spec.subject_types) == 1 else None
                    )
                    resolved_subject = self._resolver.resolve(
                        subject,
                        request_user_id=request_user_id,
                        expected_type=expected_subject,
                        create=False,
                    )
                    for candidate_id, delete_item in temporal_deletes.items():
                        if candidate_id in consumed_temporal_deletes:
                            continue
                        previous = self._store.get_temporal_override(candidate_id)
                        if previous is None:
                            continue
                        if (
                            previous.subject_entity_id == resolved_subject
                            and previous.predicate == predicate
                        ):
                            replacement_id = candidate_id
                            replacement_effective_at = delete_item.get("effective_at")
                            break
                write_result = self._writer.write_temporal_item(
                    subject=subject,
                    key=key,
                    value=value,
                    effective_from=item.get("effective_from"),
                    effective_to=item.get("effective_to"),
                    override_id=str(item.get("override_id") or "") or None,
                    replaces_override_id=replacement_id,
                    replacement_effective_at=(
                        str(replacement_effective_at)
                        if replacement_effective_at not in (None, "")
                        else None
                    ),
                    request_user_id=request_user_id,
                    source_turn_id=source_turn_id,
                    source_item_id=source_item_id,
                    allow_learned_predicate=False,
                )
                if replacement_id:
                    if write_result.status == "written":
                        consumed_temporal_deletes[replacement_id] = WriteResult(
                            status="deleted",
                            predicate=predicate,
                            value={"temporal_status": "replaced"},
                            message="replaced atomically",
                        )
                    else:
                        consumed_temporal_deletes[replacement_id] = WriteResult(
                            status="noop",
                            predicate=predicate,
                            message="replacement failed; original override was preserved",
                        )
            else:
                write_result = self._write_property_or_relation(
                    subject=subject,
                    key=key,
                    value=value,
                    request_user_id=request_user_id,
                    source_turn_id=source_turn_id,
                    source_item_id=source_item_id,
                    allow_learned_predicate=False,
                )
            write_results.append(write_result)
        delete_results: list[WriteResult] = []
        for item in (deletes or [])[: max(write_limit, 1)]:
            if item.get("kind") == "temporal_override":
                override_id = str(item.get("override_id") or "")
                consumed = consumed_temporal_deletes.get(override_id)
                if consumed is not None:
                    delete_results.append(consumed)
                else:
                    delete_results.append(
                        self._writer.cancel_temporal_item(
                        override_id=str(item.get("override_id") or ""),
                        effective_at=str(item.get("effective_at") or "") or None,
                        request_user_id=request_user_id,
                        )
                    )
            else:
                delete_results.append(
                    self._delete_graph_item(
                    item,
                    ref_map=ref_map,
                    declared_refs=declared_refs,
                    request_user_id=request_user_id,
                    )
                )
        return GraphWriteResult(
            predicates=predicate_results,
            entities=entity_results,
            writes=write_results,
            deletes=delete_results,
        )

    @staticmethod
    def _graph_write_items(
        *,
        properties: list[dict[str, Any]],
        relations: list[dict[str, Any]],
        declared_predicates: set[str],
    ) -> list[dict[str, Any]]:
        """Normalize graph patch property/relation items into write items."""
        writes: list[dict[str, Any]] = []
        for item in properties:
            predicate = str(item.get("key") or item.get("predicate") or "").strip()
            write = {
                "kind": "property",
                "subject": str(
                    item.get("entity_ref")
                    or item.get("subject_ref")
                    or item.get("subject")
                    or ""
                ),
                "predicate": predicate,
                "predicate_source": KnowledgeBackend._graph_predicate_source(
                    item,
                    predicate=predicate,
                    declared_predicates=declared_predicates,
                ),
                "value": item.get("value"),
            }
            for temporal_field in ("effective_from", "effective_to", "override_id"):
                if item.get(temporal_field) not in (None, ""):
                    write[temporal_field] = item.get(temporal_field)
            writes.append(write)
        for item in relations:
            predicate = str(
                item.get("relation_type") or item.get("predicate") or ""
            ).strip()
            write = {
                "kind": "relation",
                "subject": str(item.get("subject_ref") or item.get("subject") or ""),
                "predicate": predicate,
                "predicate_source": KnowledgeBackend._graph_predicate_source(
                    item,
                    predicate=predicate,
                    declared_predicates=declared_predicates,
                ),
                "object": str(item.get("object_ref") or item.get("object") or ""),
            }
            for temporal_field in ("effective_from", "effective_to", "override_id"):
                if item.get(temporal_field) not in (None, ""):
                    write[temporal_field] = item.get(temporal_field)
            writes.append(write)
        return writes

    @staticmethod
    def _graph_predicate_source(
        item: dict[str, Any],
        *,
        predicate: str,
        declared_predicates: set[str],
    ) -> str:
        explicit = item.get("predicate_source") or item.get("predicateSource")
        if explicit:
            return str(explicit)
        return "declared" if predicate in declared_predicates else "existing"

    def confirm_write(
        self,
        *,
        confirmation_id: str,
        request_user_id: str = DEFAULT_USER,
    ) -> WriteResult:
        """Confirm and save a previously pending sensitive knowledge write."""
        return self._writer.confirm_pending_item(
            confirmation_id,
            request_user_id=request_user_id,
        )

    def list_predicates(
        self,
        *,
        include_learned: bool = True,
        limit: int = 100,
    ) -> list[PredicateRecord]:
        """List known predicate keys and metadata for tools/debug UI."""
        return self._store.list_predicates(
            include_learned=include_learned,
            limit=limit,
        )

    def resolve_predicate(self, key: str) -> tuple[str, PredicateSpec | None]:
        """Resolve an agent-supplied predicate key through the backend registry."""
        return self._store.resolve_predicate(key)

    def hard_delete_item(self, *, item_id: str) -> bool:
        """Physically delete a current property/relation for local debug cleanup."""
        return self._store.hard_delete_item(item_id)

    def hard_delete_entity(self, *, entity_id: str) -> dict[str, int]:
        """Physically delete an entity and all properties/relations attached to it."""
        return self._store.hard_delete_entity(entity_id)

    def _stage_graph_predicate(
        self,
        item: dict[str, Any],
        *,
        request_user_id: str,
        source_turn_id: str | None,
    ) -> GraphPredicateResult:
        raw = str(item.get("predicate") or item.get("key") or "").strip()
        if not raw:
            return GraphPredicateResult(
                predicate="",
                status="needs_clarification",
                message="predicate is required",
            )
        predicate = canonicalize_learned_predicate_key(raw)
        if not re.fullmatch(r"[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+", predicate):
            return GraphPredicateResult(
                predicate=predicate,
                status="needs_clarification",
                message="predicate must be a dotted lowercase key like service.cleaner",
            )

        existing = self._store.get_predicate_record(predicate)
        if existing is not None:
            return GraphPredicateResult(
                predicate=predicate,
                status="existing",
                record=existing,
            )

        value_type = str(item.get("value_type") or "string").strip()
        cardinality = str(item.get("cardinality") or SINGLE_PROPERTY).strip()
        sensitivity = str(
            item.get("default_sensitivity") or item.get("sensitivity") or "normal"
        ).strip()
        object_type = str(item.get("object_type") or "").strip() or None
        subject_types = self._graph_string_list(item.get("subject_types"))
        values = self._graph_string_list(item.get("values"))
        aliases = self._graph_string_list(item.get("aliases"))
        description = str(item.get("description") or "").strip()

        allowed_cardinalities = {SINGLE_PROPERTY, MULTI_LITERAL, SINGLE_EDGE, MULTI_EDGE}
        if cardinality not in allowed_cardinalities:
            return GraphPredicateResult(
                predicate=predicate,
                status="needs_clarification",
                message=f"cardinality must be one of {sorted(allowed_cardinalities)}",
            )
        if sensitivity not in SENSITIVITY_LEVELS:
            return GraphPredicateResult(
                predicate=predicate,
                status="needs_clarification",
                message=f"sensitivity must be one of {SENSITIVITY_LEVELS}",
            )
        if any(entity_type not in ENTITY_TYPES for entity_type in subject_types):
            return GraphPredicateResult(
                predicate=predicate,
                status="needs_clarification",
                message=f"subject_types must use entity types {ENTITY_TYPES}",
            )
        if value_type == "entity_ref":
            if cardinality not in {SINGLE_EDGE, MULTI_EDGE}:
                return GraphPredicateResult(
                    predicate=predicate,
                    status="needs_clarification",
                    message="entity_ref predicates must use single_edge or multi_edge",
                )
            if object_type not in ENTITY_TYPES:
                return GraphPredicateResult(
                    predicate=predicate,
                    status="needs_clarification",
                    message=f"object_type must be one of {ENTITY_TYPES}",
                )
        elif cardinality not in {SINGLE_PROPERTY, MULTI_LITERAL}:
            return GraphPredicateResult(
                predicate=predicate,
                status="needs_clarification",
                message="literal predicates must use single_property or multi_literal",
            )

        record = PredicateRecord(
            predicate=predicate,
            namespace_id=DEFAULT_NAMESPACE,
            tier="learned",
            owner_user_id=request_user_id,
            value_type=value_type,
            cardinality=cardinality,
            default_sensitivity=sensitivity,
            object_type=object_type,
            subject_types=subject_types,
            values=values,
            aliases=aliases,
            description=description,
            source_turn_id=source_turn_id,
        )
        return GraphPredicateResult(
            predicate=predicate,
            status="unused",
            record=record,
            message="valid declaration; not persisted until a graph write uses it",
        )

    def _resolve_graph_predicate(
        self,
        key: str,
        staged_predicate_records: dict[str, PredicateRecord],
    ) -> tuple[str, PredicateSpec | None]:
        predicate, spec = self.resolve_predicate(key)
        if spec is None:
            record = staged_predicate_records.get(predicate)
            if record is not None:
                return predicate, predicate_spec_from_record(record)
        return predicate, spec

    @staticmethod
    def _validate_graph_item_kind(
        *,
        kind: str,
        predicate: str,
        spec: PredicateSpec,
    ) -> WriteResult | None:
        expected = "relation" if spec.value_type == "entity_ref" else "property"
        if kind == expected:
            return None
        if kind not in {"property", "relation"}:
            return WriteResult(
                status="needs_clarification",
                predicate=predicate,
                message=(
                    f"{predicate} write is missing kind; expected {expected} "
                    "based on predicate value_type"
                ),
            )
        target = "set.relations/delete.relations" if expected == "relation" else (
            "set.properties/delete.properties"
        )
        return WriteResult(
            status="needs_clarification",
            predicate=predicate,
            message=(
                f"{predicate} is a {spec.value_type} predicate and must be placed "
                f"in {target}, not {kind}s"
            ),
        )

    def _validate_write_against_declared_predicate(
        self,
        *,
        predicate: str,
        spec: PredicateSpec | None,
        subject: str,
        value: Any,
        request_user_id: str,
    ) -> WriteResult | None:
        if spec is None:
            return WriteResult(
                status="needs_clarification",
                predicate=predicate,
                value=value,
                message=f"declared predicate {predicate!r} has no usable spec",
            )
        expected_subject = spec.subject_types[0] if len(spec.subject_types) == 1 else None
        subject_id = self._resolver.resolve(
            subject,
            request_user_id=request_user_id,
            expected_type=expected_subject,
        )
        if subject_id is None:
            return WriteResult(
                status="needs_clarification",
                predicate=predicate,
                value=value,
                message=f"could not resolve subject {subject!r} for {predicate}",
            )
        subject_entity = self._store.get_entity(subject_id)
        if spec.subject_types and (
            subject_entity is None or subject_entity.entity_type not in spec.subject_types
        ):
            got = subject_entity.entity_type if subject_entity is not None else "missing"
            return WriteResult(
                status="needs_clarification",
                predicate=predicate,
                value=value,
                message=f"{predicate} expects subject type {spec.subject_types}, got {got}",
            )
        if spec.value_type == "entity_ref":
            object_id = self._resolver.resolve(
                str(value),
                request_user_id=request_user_id,
                expected_type=spec.object_type,
            )
            if object_id is None:
                return WriteResult(
                    status="needs_clarification",
                    predicate=predicate,
                    value=value,
                    message=f"could not resolve object {value!r} for {predicate}",
                )
            object_entity = self._store.get_entity(object_id)
            if spec.object_type is not None and (
                object_entity is None or object_entity.entity_type != spec.object_type
            ):
                got = object_entity.entity_type if object_entity is not None else "missing"
                return WriteResult(
                    status="needs_clarification",
                    predicate=predicate,
                    value=value,
                    message=f"{predicate} expects object type {spec.object_type}, got {got}",
                )
        else:
            canonical = spec.normalize(str(value))
            if canonical is None or (spec.values and canonical not in spec.values):
                return WriteResult(
                    status="needs_clarification",
                    predicate=predicate,
                    value=value,
                    message=f"could not interpret {value!r} for {predicate}",
                )
        return None

    def _delete_graph_item(
        self,
        item: dict[str, Any],
        *,
        ref_map: dict[str, str],
        declared_refs: set[str],
        request_user_id: str,
    ) -> WriteResult:
        key = str(
            item.get("predicate") or item.get("key") or item.get("relation_type") or ""
        ).strip()
        predicate, spec = self.resolve_predicate(key)
        if spec is None:
            return WriteResult(
                status="needs_clarification",
                predicate=predicate,
                message=f"predicate {predicate!r} is not registered",
            )
        kind = str(item.get("kind") or "").strip()
        if not kind:
            kind = "relation" if item.get("object") else "property"
        kind_error = self._validate_graph_item_kind(
            kind=kind,
            predicate=predicate,
            spec=spec,
        )
        if kind_error is not None:
            return kind_error
        subject_raw = str(
            item.get("subject")
            or item.get("subject_ref")
            or item.get("entity_ref")
            or ""
        ).strip()
        if subject_raw in declared_refs and subject_raw not in ref_map:
            return WriteResult(
                status="needs_clarification",
                predicate=predicate,
                message=f"entity ref {subject_raw!r} did not resolve",
            )
        subject = self._graph_ref_value(subject_raw, ref_map)
        expected_subject = spec.subject_types[0] if len(spec.subject_types) == 1 else None
        subject_id = self._resolver.resolve(
            subject,
            request_user_id=request_user_id,
            expected_type=expected_subject,
            create=False,
        )
        if subject_id is None:
            return WriteResult(
                status="needs_clarification",
                predicate=predicate,
                message=f"could not resolve subject {subject_raw!r} for {predicate}",
            )

        namespace = namespace_for(predicate, request_user_id)
        candidates = self._store.search_items(
            subject_entity_id=subject_id,
            predicates=[predicate],
            namespace_ids=[namespace],
            include_sensitive=True,
            limit=200,
        )
        if spec.value_type == "entity_ref":
            candidates = self._filter_delete_edge_candidates(
                candidates,
                item,
                ref_map=ref_map,
                declared_refs=declared_refs,
                predicate=predicate,
                spec=spec,
                request_user_id=request_user_id,
            )
            if len(candidates) > 1 and not item.get("object_ref") and not item.get("object"):
                return WriteResult(
                    status="needs_clarification",
                    predicate=predicate,
                    message=(
                        f"multiple active {predicate} relations match; include "
                        "object_ref to delete one"
                    ),
                )
        elif "value" in item:
            value = item.get("value")
            if spec is not None:
                canonical = spec.normalize(str(value))
                if canonical is None or (spec.values and canonical not in spec.values):
                    return WriteResult(
                        status="needs_clarification",
                        predicate=predicate,
                        value=value,
                        message=f"could not interpret {value!r} for {predicate}",
                    )
                value = canonical
            candidates = [fact for fact in candidates if fact.value == value]

        if not candidates:
            return WriteResult(
                status="noop",
                predicate=predicate,
                message=f"no active fact matched {predicate}",
            )

        deleted_count = 0
        for fact in candidates:
            self._store.delete_item(fact.id)
            deleted_count += 1
            deleted_count += self._delete_inverse_edge(fact, spec)
        return WriteResult(
            status="deleted",
            item=candidates[0],
            predicate=predicate,
            value={"deleted": deleted_count},
            message=f"Deleted {deleted_count} active item(s).",
        )

    def _filter_delete_edge_candidates(
        self,
        candidates: list[KnowledgeItem],
        item: dict[str, Any],
        *,
        ref_map: dict[str, str],
        declared_refs: set[str],
        predicate: str,
        spec: PredicateSpec,
        request_user_id: str,
    ) -> list[KnowledgeItem]:
        object_raw = str(item.get("object_ref") or item.get("object") or "").strip()
        if not object_raw:
            return candidates
        if object_raw in declared_refs and object_raw not in ref_map:
            return []
        object_value = self._graph_ref_value(object_raw, ref_map)
        object_id = self._resolver.resolve(
            object_value,
            request_user_id=request_user_id,
            expected_type=spec.object_type,
            create=False,
        )
        if object_id is None:
            return []
        return [fact for fact in candidates if fact.object_entity_id == object_id]

    def _delete_inverse_edge(
        self,
        fact: KnowledgeItem,
        spec: PredicateSpec | None,
    ) -> int:
        if (
            spec is None
            or not spec.auto_inverse
            or not spec.inverse_predicate
            or fact.object_entity_id is None
        ):
            return 0
        inverse_predicate, inverse_spec = self.resolve_predicate(spec.inverse_predicate)
        if inverse_spec is None:
            return 0
        candidates = self._store.search_items(
            subject_entity_id=fact.object_entity_id,
            predicates=[inverse_predicate],
            namespace_ids=[fact.namespace_id],
            include_sensitive=True,
            limit=200,
        )
        deleted = 0
        for candidate in candidates:
            if candidate.object_entity_id != fact.subject_entity_id:
                continue
            self._store.delete_item(candidate.id)
            deleted += 1
        return deleted

    @staticmethod
    def _canonical_graph_predicate(item: dict[str, Any]) -> str:
        raw = str(item.get("predicate") or item.get("key") or "").strip()
        return canonicalize_learned_predicate_key(raw) if raw else ""

    def _validate_graph_predicate_source(
        self,
        *,
        predicate: str,
        predicate_source: str,
        preexisting_predicates: set[str],
        declared_predicates: set[str],
    ) -> WriteResult | None:
        """Check the model's declared predicate provenance before writing an item."""
        if predicate_source not in self._PREDICATE_SOURCES:
            return WriteResult(
                status="needs_clarification",
                predicate=predicate,
                message=(
                    "predicate_source must be 'existing' or 'declared' so "
                    "the backend can validate predicate intent"
                ),
            )
        if predicate in preexisting_predicates:
            if predicate_source != "existing":
                return WriteResult(
                    status="needs_clarification",
                    predicate=predicate,
                    message=(
                        f"predicate {predicate!r} already exists; mark the write "
                        "with predicate_source='existing'"
                    ),
                )
            return None
        if predicate in declared_predicates:
            if predicate_source != "declared":
                return WriteResult(
                    status="needs_clarification",
                    predicate=predicate,
                    message=(
                        f"predicate {predicate!r} was declared in this graph; "
                        "mark the write with predicate_source='declared'"
                    ),
                )
            return None
        if predicate_source == "existing":
            return WriteResult(
                status="needs_clarification",
                predicate=predicate,
                message=(
                    f"predicate {predicate!r} was marked existing but is not "
                    "registered"
                ),
            )
        return WriteResult(
            status="needs_clarification",
            predicate=predicate,
            message=(
                f"predicate {predicate!r} was marked declared but is missing "
                "from graph predicates[]"
            ),
        )

    def _resolve_graph_entity(
        self,
        item: dict[str, Any],
        *,
        request_user_id: str,
    ) -> GraphEntityResult:
        ref = str(item.get("ref") or item.get("name") or "").strip()
        entity_type = str(item.get("type") or item.get("entity_type") or "").strip()
        if not ref:
            return GraphEntityResult(
                ref="",
                status="needs_clarification",
                message="entity ref is required",
            )
        if entity_type not in ENTITY_TYPES:
            return GraphEntityResult(
                ref=ref,
                status="needs_clarification",
                message=f"entity type must be one of {ENTITY_TYPES}",
            )

        name = str(item.get("name") or "").strip()
        hint = name or ref
        declared_entity_id = str(item.get("entity_id") or "").strip()
        if declared_entity_id:
            entity = self._store.get_entity(declared_entity_id)
            if entity is None:
                return GraphEntityResult(
                    ref=ref,
                    status="needs_clarification",
                    message=f"entity_id {declared_entity_id!r} does not exist",
                )
            if entity.entity_type != entity_type:
                return GraphEntityResult(
                    ref=ref,
                    status="needs_clarification",
                    entity=self._entity_result(entity),
                    message=f"entity_id is {entity.entity_type}, not {entity_type}",
                )
        else:
            matches = self._exact_entity_matches(hint, entity_type=entity_type)
            if len(matches) > 1:
                return GraphEntityResult(
                    ref=ref,
                    status="ambiguous",
                    candidates=[self._entity_result(entity) for entity in matches],
                    message=f"multiple {entity_type} entities match {hint!r}",
                )
            if len(matches) == 1:
                entity = matches[0]
            else:
                wrong_type_matches = self._exact_entity_matches(hint, entity_type=None)
                if wrong_type_matches:
                    return GraphEntityResult(
                        ref=ref,
                        status="needs_clarification",
                        candidates=[
                            self._entity_result(entity) for entity in wrong_type_matches
                        ],
                        message=(
                            f"existing entities match {hint!r}, but none are "
                            f"type {entity_type}"
                        ),
                    )
                entity_id = self._resolver.resolve(
                    hint,
                    request_user_id=request_user_id,
                    expected_type=entity_type,
                    create=True,
                )
                if entity_id is None:
                    return GraphEntityResult(
                        ref=ref,
                        status="needs_clarification",
                        message=f"could not resolve entity {hint!r} as {entity_type}",
                    )
                entity = self._store.get_entity(entity_id)
        if entity is None:
            return GraphEntityResult(
                ref=ref,
                status="needs_clarification",
                message=f"entity disappeared after resolve: {declared_entity_id or hint}",
            )
        if entity.entity_type != entity_type:
            return GraphEntityResult(
                ref=ref,
                status="needs_clarification",
                entity=self._entity_result(entity),
                message=f"existing entity is {entity.entity_type}, not {entity_type}",
            )

        aliases = list(entity.aliases)
        alias_fallback = "" if declared_entity_id else hint
        for alias in self._graph_aliases(item, fallback=alias_fallback):
            if not any(existing.lower() == alias.lower() for existing in aliases):
                aliases.append(alias)
        if name:
            entity.canonical_name = name
        elif not entity.canonical_name and not declared_entity_id:
            entity.canonical_name = hint
        description = str(item.get("description") or "").strip()
        if description:
            entity.description = description
            entity.metadata["description_source"] = "provided"
        tags = list(entity.tags)
        for tag in self._graph_string_list(item.get("tags")):
            if not any(existing.lower() == tag.lower() for existing in tags):
                tags.append(tag)
        entity.aliases = aliases
        entity.tags = tags
        entity.owner_user_id = request_user_id
        entity = self._store.upsert_entity(entity)
        return GraphEntityResult(
            ref=ref,
            status="resolved",
            entity=self._entity_result(entity),
        )

    def _exact_entity_matches(
        self,
        hint: str,
        *,
        entity_type: str | None,
    ) -> list[Entity]:
        needle = hint.strip().lower()
        if not needle:
            return []
        matches = []
        for entity in self._store.search_entities(
            entity_type=entity_type,
            namespace_id=DEFAULT_NAMESPACE,
            limit=500,
        ):
            names = [entity.canonical_name.lower(), *(a.lower() for a in entity.aliases)]
            if needle in names:
                matches.append(entity)
        return matches

    @staticmethod
    def _graph_ref_value(value: Any, ref_map: dict[str, str]) -> str:
        text = str(value or "").strip()
        return ref_map.get(text, text)

    @staticmethod
    def _graph_string_list(value: Any) -> list[str]:
        if isinstance(value, list):
            return [str(item).strip() for item in value if str(item).strip()]
        if isinstance(value, str) and value.strip():
            return [value.strip()]
        return []

    def _graph_aliases(self, item: dict[str, Any], *, fallback: str) -> list[str]:
        aliases = self._graph_string_list(item.get("aliases"))
        name = str(item.get("name") or "").strip()
        if name:
            aliases.append(name)
        elif fallback:
            aliases.append(fallback)
        return aliases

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

    def list_items(
        self,
        *,
        subject: str | None = None,
        subject_entity_id: str | None = None,
        predicates: list[str] | None = None,
        request_user_id: str = DEFAULT_USER,
        namespace_ids: list[str] | None = None,
        include_sensitive: bool = False,
        as_of: str | None = None,
        limit: int = 20,
    ) -> list[KnowledgeItemResult]:
        """List active knowledge items, optionally scoped to a subject and/or predicates."""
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
                self.resolve_predicate(predicate)[0] for predicate in predicates if predicate
            ]

        items = self._current_view.list_items(
            subject_entity_id=resolved_subject_id,
            predicates=canonical_predicates,
            namespace_ids=namespace_ids or self._visible_item_namespaces(request_user_id),
            include_sensitive=include_sensitive,
            as_of=as_of,
            limit=max(limit, 1),
        )
        return [self._item_result(item) for item in items]

    def list_entity_cards(
        self,
        *,
        request_user_id: str = DEFAULT_USER,
        namespace_ids: list[str] | None = None,
        include_sensitive: bool = False,
        as_of: str | None = None,
        limit: int = 50,
        item_limit: int | None = None,
    ) -> list[EntityCardResult]:
        """Project active items into current-view entity cards.

        This is a read model over the current entity/item schema. It keeps the
        storage model unchanged while exposing the shape we want for debug UI
        and future prompt/context use: one entity plus its current properties,
        outgoing relations, and incoming relations.
        """
        namespaces = namespace_ids or [DEFAULT_NAMESPACE]
        entities: list[Entity] = []
        seen_entities: set[str] = set()
        for namespace_id in namespaces:
            for entity in self._store.search_entities(
                namespace_id=namespace_id,
                limit=max(limit, 1),
            ):
                if entity.id in seen_entities:
                    continue
                seen_entities.add(entity.id)
                entities.append(entity)
                if len(entities) >= limit:
                    break
            if len(entities) >= limit:
                break

        items = self._current_view.list_items(
            namespace_ids=namespace_ids or self._visible_item_namespaces(request_user_id),
            include_sensitive=include_sensitive,
            as_of=as_of,
            limit=max(item_limit or max(limit * 20, 200), 1),
        )
        return self._entity_cards_from_items(entities, items)

    def search_entity_cards(
        self,
        *,
        query: str,
        entity_types: list[str] | None = None,
        predicates: list[str] | None = None,
        request_user_id: str = DEFAULT_USER,
        namespace_ids: list[str] | None = None,
        include_sensitive: bool = False,
        as_of: str | None = None,
        limit: int = 10,
        candidate_limit: int | None = None,
        item_limit: int | None = None,
    ) -> list[EntityCardSearchResult]:
        """Rank lightweight candidates, then hydrate only the top entity cards."""
        namespaces = namespace_ids or self._visible_item_namespaces(request_user_id)
        candidate_limit = max(candidate_limit or max(limit * 5, 20), 1)
        engine = KnowledgeSearchEngine(
            self._store,
            predicate_records=self.list_predicates(include_learned=True, limit=500),
            current_view=self._current_view,
        )
        candidates = engine.search(
            query=query,
            entity_types=entity_types,
            namespace_ids=namespaces,
            predicates=predicates,
            include_sensitive=include_sensitive,
            as_of=as_of,
            limit=max(limit, 1),
            candidate_limit=candidate_limit,
        )
        if not candidates:
            return []

        entities = [
            entity for entity in (
                self._store.get_entity(candidate.entity_id)
                for candidate in candidates[:candidate_limit]
            )
            if entity is not None and entity.status == STATUS_ACTIVE
        ]
        if not entities:
            return []

        items = self._current_view.list_items(
            namespace_ids=namespace_ids or self._visible_item_namespaces(request_user_id),
            include_sensitive=include_sensitive,
            as_of=as_of,
            limit=max(item_limit or max(len(entities) * 20, 200), 1),
        )
        cards = self._entity_cards_from_items(entities, items)
        card_by_id = {card.entity.entity_id: card for card in cards}
        results: list[EntityCardSearchResult] = []
        for candidate in candidates:
            card = card_by_id.get(candidate.entity_id)
            if card is None:
                continue
            results.append(
                EntityCardSearchResult(
                    card=card,
                    score=candidate.score,
                    matched_fields=sorted(candidate.matched_fields),
                    matched_predicates=sorted(candidate.matched_predicates),
                    match_reasons=list(candidate.match_reasons[:8]),
                )
            )
            if len(results) >= limit:
                break
        return results

    def get_entity_card(
        self,
        *,
        entity_id: str,
        request_user_id: str = DEFAULT_USER,
        namespace_ids: list[str] | None = None,
        include_sensitive: bool = False,
        as_of: str | None = None,
        item_limit: int = 500,
    ) -> EntityCardResult | None:
        """Return one current-view entity card by stable entity id."""
        entity = self._store.get_entity(entity_id)
        if entity is None or entity.status != STATUS_ACTIVE:
            return None
        items = self._current_view.list_items(
            namespace_ids=namespace_ids or self._visible_item_namespaces(request_user_id),
            include_sensitive=include_sensitive,
            as_of=as_of,
            limit=max(item_limit, 1),
        )
        cards = self._entity_cards_from_items([entity], items)
        return cards[0] if cards else None

    def list_scheduled_temporal_items(
        self,
        *,
        subject_entity_id: str | None = None,
        predicates: list[str] | None = None,
        request_user_id: str = DEFAULT_USER,
        namespace_ids: list[str] | None = None,
        include_sensitive: bool = False,
        as_of: str | None = None,
        limit: int = 20,
    ) -> list[KnowledgeItemResult]:
        """Return future overrides separately from the effective current view."""
        overrides = self._store.search_temporal_overrides(
            subject_entity_id=subject_entity_id,
            predicates=predicates,
            namespace_ids=namespace_ids or self._visible_item_namespaces(request_user_id),
            include_sensitive=include_sensitive,
            as_of=as_of,
            mode="scheduled",
            limit=max(limit, 1),
        )
        return [
            self._item_result(self._store.temporal_override_to_item(override))
            for override in overrides
        ]

    def _entity_cards_from_items(
        self,
        entities: list[Entity],
        items: list[KnowledgeItem],
    ) -> list[EntityCardResult]:
        """Build entity-card read models from a known entity set and visible items."""
        entity_by_id: dict[str, Entity] = {entity.id: entity for entity in entities}
        for item in items:
            for entity_id in (item.subject_entity_id, item.object_entity_id):
                if entity_id and entity_id not in entity_by_id:
                    entity = self._store.get_entity(entity_id)
                    if entity is not None:
                        entity_by_id[entity_id] = entity

        properties_by_subject: dict[str, list[EntityPropertyResult]] = {}
        outgoing_by_subject: dict[str, list[EntityRelationResult]] = {}
        incoming_by_object: dict[str, list[EntityRelationResult]] = {}
        card_entity_ids = {entity.id for entity in entities}
        for item in items:
            if item.object_entity_id:
                relation = self._relation_result(item, entity_by_id)
                if item.subject_entity_id in card_entity_ids:
                    outgoing_by_subject.setdefault(item.subject_entity_id, []).append(
                        relation
                    )
                if item.object_entity_id in card_entity_ids:
                    incoming_by_object.setdefault(item.object_entity_id, []).append(
                        relation
                    )
                continue
            if item.subject_entity_id in card_entity_ids:
                properties_by_subject.setdefault(item.subject_entity_id, []).append(
                    self._property_result(item)
                )

        return [
            EntityCardResult(
                entity=self._entity_result(entity),
                properties=properties_by_subject.get(entity.id, []),
                outgoing_relations=outgoing_by_subject.get(entity.id, []),
                incoming_relations=incoming_by_object.get(entity.id, []),
            )
            for entity in entities
        ]

    @staticmethod
    def _visible_item_namespaces(request_user_id: str) -> list[str]:
        return [DEFAULT_NAMESPACE, f"personal:{request_user_id}"]

    @staticmethod
    def _entity_result(entity: Entity) -> EntityResult:
        return EntityResult(
            entity_id=entity.id,
            entity_type=entity.entity_type,
            canonical_name=entity.canonical_name,
            aliases=list(entity.aliases),
            description=entity.description,
            summary=entity.summary,
            tags=list(entity.tags),
            namespace_id=entity.namespace_id,
            owner_user_id=entity.owner_user_id,
        )

    def _item_result(self, item: KnowledgeItem) -> KnowledgeItemResult:
        subject = self._store.get_entity(item.subject_entity_id)
        object_entity = (
            self._store.get_entity(item.object_entity_id)
            if item.object_entity_id
            else None
        )
        return KnowledgeItemResult(
            item_id=item.id,
            subject_entity_id=item.subject_entity_id,
            predicate=item.predicate,
            value=item.value,
            value_type=item.value_type,
            object_entity_id=item.object_entity_id,
            sensitivity=item.sensitivity,
            namespace_id=item.namespace_id,
            owner_user_id=item.owner_user_id,
            updated_at=item.updated_at,
            **self._temporal_result_fields(item),
            subject=self._entity_result(subject) if subject else None,
            object_entity=self._entity_result(object_entity) if object_entity else None,
        )

    @classmethod
    def _property_result(cls, item: KnowledgeItem) -> EntityPropertyResult:
        return EntityPropertyResult(
            item_id=item.id,
            key=item.predicate,
            value=item.value,
            value_type=item.value_type,
            sensitivity=item.sensitivity,
            namespace_id=item.namespace_id,
            owner_user_id=item.owner_user_id,
            updated_at=item.updated_at,
            **cls._temporal_result_fields(item),
        )

    def _relation_result(
        self,
        item: KnowledgeItem,
        entity_by_id: dict[str, Entity],
    ) -> EntityRelationResult:
        subject = entity_by_id.get(item.subject_entity_id)
        object_entity = (
            entity_by_id.get(item.object_entity_id)
            if item.object_entity_id
            else None
        )
        return EntityRelationResult(
            item_id=item.id,
            relation_type=item.predicate,
            subject_entity_id=item.subject_entity_id,
            object_entity_id=item.object_entity_id or "",
            sensitivity=item.sensitivity,
            namespace_id=item.namespace_id,
            owner_user_id=item.owner_user_id,
            updated_at=item.updated_at,
            **self._temporal_result_fields(item),
            subject=self._entity_result(subject) if subject else None,
            object_entity=self._entity_result(object_entity) if object_entity else None,
        )

    @staticmethod
    def _temporal_result_fields(item: KnowledgeItem) -> dict[str, Any]:
        metadata = item.metadata or {}
        return {
            "source": str(metadata.get("source") or "baseline"),
            "override_id": metadata.get("override_id"),
            "effective_from": metadata.get("effective_from"),
            "effective_to": metadata.get("effective_to"),
        }
