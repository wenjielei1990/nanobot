"""Deterministic health checks for the local knowledge store.

The doctor is intentionally read-only in V1. It inspects the current-view
knowledge graph, emits issues with evidence, and leaves repair decisions to the
user or a future confirmed repair flow.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import asdict, dataclass, field
from typing import Any, Literal

from nanobot.knowledge.current_view import KnowledgeCurrentViewResolver
from nanobot.knowledge.models import (
    DEFAULT_NAMESPACE,
    Entity,
    EntityTypeRecord,
    KnowledgeItem,
    PredicateRecord,
)
from nanobot.knowledge.store import KnowledgeStore

Severity = Literal["info", "warning", "error"]

_SENSITIVITY_RANK = {"public": 0, "normal": 1, "private": 2, "secret": 3}
_NOISY_LABELS = {"", "i", "me", "my", "myself", "self", "我", "我的", "本人"}


@dataclass(frozen=True)
class DoctorSuggestion:
    """A possible repair action for a doctor issue."""

    action: str
    confidence: float
    summary: str
    payload: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class DoctorIssue:
    """One deterministic knowledge health issue."""

    issue_id: str
    kind: str
    severity: Severity
    title: str
    summary: str
    entity_ids: list[str] = field(default_factory=list)
    fact_ids: list[str] = field(default_factory=list)
    evidence: dict[str, Any] = field(default_factory=dict)
    suggestions: list[DoctorSuggestion] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["suggestions"] = [suggestion.to_dict() for suggestion in self.suggestions]
        return data


@dataclass(frozen=True)
class DoctorReport:
    """Knowledge doctor run result."""

    issues: list[DoctorIssue]

    @property
    def summary(self) -> dict[str, int]:
        counts = {"total": len(self.issues), "error": 0, "warning": 0, "info": 0}
        for issue in self.issues:
            counts[issue.severity] += 1
        return counts

    def to_dict(self) -> dict[str, Any]:
        return {
            "summary": self.summary,
            "issues": [issue.to_dict() for issue in self.issues],
        }


class KnowledgeDoctor:
    """Run read-only consistency checks over a ``KnowledgeStore``."""

    def __init__(
        self,
        store: KnowledgeStore,
        *,
        entity_limit: int = 5000,
        item_limit: int = 10000,
        predicate_limit: int = 5000,
    ) -> None:
        self._store = store
        self._entity_limit = max(entity_limit, 1)
        self._item_limit = max(item_limit, 1)
        self._predicate_limit = max(predicate_limit, 1)
        self._current_view = KnowledgeCurrentViewResolver(store)

    def run(
        self,
        *,
        include_info: bool = False,
        kinds: set[str] | None = None,
    ) -> DoctorReport:
        """Run all V1 checks and return a filtered report."""
        entities = self._store.search_entities(limit=self._entity_limit)
        items = self._current_view.list_items(
            include_sensitive=True,
            limit=self._item_limit,
        )
        predicates = self._store.list_predicates(
            include_learned=True,
            limit=self._predicate_limit,
        )
        entity_types = self._store.list_entity_types(
            include_learned=True,
            include_deprecated=True,
            limit=self._predicate_limit,
        )

        entity_by_id = {entity.id: entity for entity in entities}
        predicate_by_key = {predicate.predicate: predicate for predicate in predicates}

        issues: list[DoctorIssue] = []
        issues.extend(self._duplicate_entity_issues(entities))
        issues.extend(self._missing_card_text_issues(entities))
        issues.extend(self._entity_type_registry_issues(entities, entity_types))
        issues.extend(self._orphan_relation_issues(items, entity_by_id))
        issues.extend(self._predicate_registry_issues(items, predicate_by_key))
        issues.extend(self._sensitivity_issues(items, entity_by_id, predicate_by_key))
        issues.extend(
            self._missing_inverse_issues(items, entity_by_id, predicate_by_key)
        )

        filtered = [
            issue
            for issue in issues
            if (include_info or issue.severity != "info")
            and (not kinds or issue.kind in kinds)
        ]
        filtered.sort(
            key=lambda issue: (
                {"error": 0, "warning": 1, "info": 2}[issue.severity],
                issue.kind,
                issue.issue_id,
            )
        )
        return DoctorReport(filtered)

    def cleanup_expired_temporal_overrides(self, *, as_of: str | None = None) -> int:
        """Remove expired retained rows after recording their terminal changelog."""
        return self._store.delete_expired_temporal_overrides(as_of=as_of)

    def _duplicate_entity_issues(self, entities: list[Entity]) -> list[DoctorIssue]:
        by_label: dict[tuple[str, str, str], list[Entity]] = {}
        for entity in entities:
            for label in [entity.canonical_name, *entity.aliases]:
                normalized = _normalize_label(label)
                if normalized in _NOISY_LABELS or len(normalized) < 2:
                    continue
                by_label.setdefault(
                    (entity.namespace_id, entity.entity_type, normalized),
                    [],
                ).append(entity)

        issues: list[DoctorIssue] = []
        for (namespace_id, entity_type, label), matches in by_label.items():
            unique = _unique_entities(matches)
            if len(unique) < 2:
                continue
            entity_ids = [entity.id for entity in unique]
            names = [entity.canonical_name or entity.id for entity in unique]
            issues.append(
                _issue(
                    kind="duplicate_entity_candidate",
                    severity="warning",
                    title="Possible duplicate entities",
                    summary=(
                        f"{len(unique)} {entity_type} entities share label {label!r}."
                    ),
                    entity_ids=entity_ids,
                    evidence={
                        "namespace_id": namespace_id,
                        "entity_type": entity_type,
                        "label": label,
                        "names": names,
                    },
                    suggestions=[
                        DoctorSuggestion(
                            action="review_duplicate_entities",
                            confidence=0.72,
                            summary="Review these entities and merge/delete if they are the same real-world entity.",
                            payload={"entity_ids": entity_ids},
                        )
                    ],
                )
            )
        return issues

    def _missing_card_text_issues(self, entities: list[Entity]) -> list[DoctorIssue]:
        issues: list[DoctorIssue] = []
        for entity in entities:
            missing = [
                field
                for field in ("description", "summary")
                if not str(getattr(entity, field) or "").strip()
            ]
            if not missing:
                continue
            issues.append(
                _issue(
                    kind="missing_entity_card_text",
                    severity="info",
                    title="Entity card text is missing",
                    summary=(
                        f"{entity.canonical_name or entity.id} is missing "
                        f"{', '.join(missing)}."
                    ),
                    entity_ids=[entity.id],
                    evidence={
                        "entity_name": entity.canonical_name,
                        "missing_fields": missing,
                    },
                    suggestions=[
                        DoctorSuggestion(
                            action="refresh_entity_card",
                            confidence=0.9,
                            summary="Regenerate generated entity description/summary.",
                            payload={"entity_id": entity.id},
                        )
                    ],
                )
            )
        return issues

    def _orphan_relation_issues(
        self,
        items: list[KnowledgeItem],
        entity_by_id: dict[str, Entity],
    ) -> list[DoctorIssue]:
        issues: list[DoctorIssue] = []
        for item in _relation_items(items):
            missing = [
                entity_id
                for entity_id in (item.subject_entity_id, item.object_entity_id)
                if entity_id and entity_id not in entity_by_id
            ]
            if not missing:
                continue
            issues.append(
                _issue(
                    kind="orphan_relation",
                    severity="error",
                    title="Relation points to a missing entity",
                    summary=f"{item.predicate} references missing entity ids.",
                    entity_ids=[
                        entity_id
                        for entity_id in (item.subject_entity_id, item.object_entity_id)
                        if entity_id
                    ],
                    fact_ids=[item.id],
                    evidence={
                        "predicate": item.predicate,
                        "subject_entity_id": item.subject_entity_id,
                        "object_entity_id": item.object_entity_id,
                        "missing_entity_ids": missing,
                    },
                    suggestions=[
                        DoctorSuggestion(
                            action="delete_or_reconnect_relation",
                            confidence=0.85,
                            summary="Delete this relation or reconnect it to an existing entity.",
                            payload={"item_id": item.id},
                        )
                    ],
                )
            )
        return issues

    def _predicate_registry_issues(
        self,
        items: list[KnowledgeItem],
        predicate_by_key: dict[str, PredicateRecord],
    ) -> list[DoctorIssue]:
        issues: list[DoctorIssue] = []
        for item in items:
            if item.predicate in predicate_by_key:
                continue
            issues.append(
                _issue(
                    kind="predicate_not_registered",
                    severity="warning",
                    title="Knowledge item uses an unregistered predicate",
                    summary=f"{item.predicate} is not present in knowledge_predicates.",
                    entity_ids=[item.subject_entity_id],
                    fact_ids=[item.id],
                    evidence={
                        "predicate": item.predicate,
                        "value_type": item.value_type,
                        "is_relation": bool(item.object_entity_id),
                    },
                    suggestions=[
                        DoctorSuggestion(
                            action="register_or_migrate_predicate",
                            confidence=0.75,
                            summary="Register this predicate or migrate the item to an existing predicate.",
                            payload={"predicate": item.predicate, "item_id": item.id},
                        )
                    ],
                )
            )
        return issues

    def _entity_type_registry_issues(
        self,
        entities: list[Entity],
        entity_types: list[EntityTypeRecord],
    ) -> list[DoctorIssue]:
        by_key = {
            (record.namespace_id, record.entity_type): record for record in entity_types
        }
        issues: list[DoctorIssue] = []
        for entity in entities:
            record = by_key.get(
                (entity.namespace_id, entity.entity_type)
            ) or by_key.get((DEFAULT_NAMESPACE, entity.entity_type))
            if record is not None and record.status == "active":
                continue
            legacy_custom = entity.entity_type == "custom"
            issues.append(
                _issue(
                    kind=(
                        "legacy_custom_entity_type"
                        if legacy_custom
                        else "entity_type_not_registered"
                    ),
                    severity="warning",
                    title=(
                        "Entity uses deprecated custom type"
                        if legacy_custom
                        else "Entity type is not registered"
                    ),
                    summary=(
                        f"{entity.canonical_name or entity.id} uses "
                        f"{entity.entity_type!r}, which is not an active entity type."
                    ),
                    entity_ids=[entity.id],
                    evidence={
                        "entity_id": entity.id,
                        "entity_type": entity.entity_type,
                        "registry_status": record.status if record else "missing",
                    },
                    suggestions=[
                        DoctorSuggestion(
                            action="review_entity_type_migration",
                            confidence=0.8 if legacy_custom else 0.7,
                            summary=(
                                "Choose a meaningful registered type and migrate this "
                                "entity through a future confirmed retype flow."
                            ),
                            payload={"entity_id": entity.id},
                        )
                    ],
                )
            )
        return issues

    def _sensitivity_issues(
        self,
        items: list[KnowledgeItem],
        entity_by_id: dict[str, Entity],
        predicate_by_key: dict[str, PredicateRecord],
    ) -> list[DoctorIssue]:
        del entity_by_id
        issues: list[DoctorIssue] = []
        for item in items:
            predicate = predicate_by_key.get(item.predicate)
            if predicate is None:
                continue
            actual = _SENSITIVITY_RANK.get(item.sensitivity, 1)
            expected = _SENSITIVITY_RANK.get(predicate.default_sensitivity, 1)
            if actual >= expected:
                continue
            issues.append(
                _issue(
                    kind="sensitivity_weaker_than_predicate",
                    severity="warning",
                    title="Knowledge item sensitivity is weaker than predicate default",
                    summary=(
                        f"{item.predicate} is {item.sensitivity}, expected at least "
                        f"{predicate.default_sensitivity}."
                    ),
                    entity_ids=[item.subject_entity_id],
                    fact_ids=[item.id],
                    evidence={
                        "predicate": item.predicate,
                        "actual_sensitivity": item.sensitivity,
                        "expected_sensitivity": predicate.default_sensitivity,
                    },
                    suggestions=[
                        DoctorSuggestion(
                            action="raise_sensitivity",
                            confidence=0.88,
                            summary="Raise this item's sensitivity to the predicate default.",
                            payload={
                                "item_id": item.id,
                                "sensitivity": predicate.default_sensitivity,
                            },
                        )
                    ],
                )
            )
        return issues

    def _missing_inverse_issues(
        self,
        items: list[KnowledgeItem],
        entity_by_id: dict[str, Entity],
        predicate_by_key: dict[str, PredicateRecord],
    ) -> list[DoctorIssue]:
        relation_keys = {
            (
                item.subject_entity_id,
                item.predicate,
                item.object_entity_id,
                item.namespace_id,
            )
            for item in _relation_items(items)
        }
        issues: list[DoctorIssue] = []
        for item in _relation_items(items):
            predicate = predicate_by_key.get(item.predicate)
            if (
                predicate is None
                or not predicate.auto_inverse
                or not predicate.inverse_predicate
                or not item.object_entity_id
            ):
                continue
            expected_key = (
                item.object_entity_id,
                predicate.inverse_predicate,
                item.subject_entity_id,
                item.namespace_id,
            )
            if expected_key in relation_keys:
                continue
            subject = entity_by_id.get(item.subject_entity_id)
            obj = entity_by_id.get(item.object_entity_id)
            issues.append(
                _issue(
                    kind="missing_inverse_relation",
                    severity="warning",
                    title="Relation is missing its inverse edge",
                    summary=(
                        f"{item.predicate} is missing inverse "
                        f"{predicate.inverse_predicate}."
                    ),
                    entity_ids=[item.subject_entity_id, item.object_entity_id],
                    fact_ids=[item.id],
                    evidence={
                        "relation_type": item.predicate,
                        "inverse_relation_type": predicate.inverse_predicate,
                        "subject_entity_id": item.subject_entity_id,
                        "subject_name": subject.canonical_name if subject else "",
                        "object_entity_id": item.object_entity_id,
                        "object_name": obj.canonical_name if obj else "",
                    },
                    suggestions=[
                        DoctorSuggestion(
                            action="create_inverse_relation",
                            confidence=0.93,
                            summary="Create the missing inverse relation if both directions are intended.",
                            payload={
                                "subject_entity_id": item.object_entity_id,
                                "relation_type": predicate.inverse_predicate,
                                "object_entity_id": item.subject_entity_id,
                                "namespace_id": item.namespace_id,
                            },
                        )
                    ],
                )
            )
        return issues


def _relation_items(items: list[KnowledgeItem]) -> list[KnowledgeItem]:
    return [item for item in items if item.object_entity_id]


def _normalize_label(label: str) -> str:
    return re.sub(r"\s+", " ", str(label or "").strip().lower())


def _unique_entities(entities: list[Entity]) -> list[Entity]:
    seen: set[str] = set()
    unique: list[Entity] = []
    for entity in entities:
        if entity.id in seen:
            continue
        seen.add(entity.id)
        unique.append(entity)
    return unique


def _issue(
    *,
    kind: str,
    severity: Severity,
    title: str,
    summary: str,
    entity_ids: list[str] | None = None,
    fact_ids: list[str] | None = None,
    evidence: dict[str, Any] | None = None,
    suggestions: list[DoctorSuggestion] | None = None,
) -> DoctorIssue:
    entity_ids = entity_ids or []
    fact_ids = fact_ids or []
    evidence = evidence or {}
    raw = "|".join(
        [
            kind,
            ",".join(sorted(entity_ids)),
            ",".join(sorted(fact_ids)),
            str(sorted(evidence.items())),
        ]
    )
    digest = hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]
    return DoctorIssue(
        issue_id=f"kd_{digest}",
        kind=kind,
        severity=severity,
        title=title,
        summary=summary,
        entity_ids=entity_ids,
        fact_ids=fact_ids,
        evidence=evidence,
        suggestions=suggestions or [],
    )
