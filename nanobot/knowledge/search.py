"""Lightweight ranked search over current-view knowledge entities.

V1 keeps the implementation deterministic and dependency-free. The important
boundary is the shape of the pipeline: normalize query, collect lightweight
candidates, score candidates, and let the backend hydrate only the top cards.
That lets us replace candidate generation with FTS/vector search later without
rewiring agent tools.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from nanobot.knowledge.current_view import KnowledgeCurrentViewResolver
from nanobot.knowledge.models import (
    DEFAULT_NAMESPACE,
    Entity,
    KnowledgeItem,
    PredicateRecord,
)
from nanobot.knowledge.store import KnowledgeStore

_SPLIT_RE = re.compile(r"[\s,.;:!?，。！？、；：\"'“”‘’（）()\[\]{}<>]+")


@dataclass
class KnowledgeSearchCandidate:
    """One lightweight entity search candidate before full card hydration."""

    entity_id: str
    score: float = 0.0
    matched_fields: set[str] = field(default_factory=set)
    matched_predicates: set[str] = field(default_factory=set)
    match_reasons: list[str] = field(default_factory=list)

    def add(
        self,
        score: float,
        *,
        field: str,
        reason: str,
        predicate: str | None = None,
    ) -> None:
        if score <= 0:
            return
        self.score += score
        self.matched_fields.add(field)
        if predicate:
            self.matched_predicates.add(predicate)
        if reason not in self.match_reasons:
            self.match_reasons.append(reason)


@dataclass(frozen=True)
class _NormalizedQuery:
    raw: str
    text: str
    tokens: tuple[str, ...]


class KnowledgeSearchEngine:
    """Rank entity candidates using names, summaries, predicates, and edges."""

    def __init__(
        self,
        store: KnowledgeStore,
        *,
        predicate_records: list[PredicateRecord],
        current_view: KnowledgeCurrentViewResolver | None = None,
    ) -> None:
        self._store = store
        self._predicate_records = {
            record.predicate: record for record in predicate_records
        }
        self._current_view = current_view or KnowledgeCurrentViewResolver(store)

    def search(
        self,
        *,
        query: str,
        entity_types: list[str] | None = None,
        namespace_ids: list[str] | None = None,
        predicates: list[str] | None = None,
        include_sensitive: bool = False,
        as_of: str | None = None,
        limit: int = 10,
        candidate_limit: int = 50,
        entity_scan_limit: int = 1000,
        item_scan_limit: int = 3000,
    ) -> list[KnowledgeSearchCandidate]:
        """Return ranked candidate entity ids for a natural-language query."""
        normalized = _normalize_query(query)
        requested_predicates = set(predicates or [])
        if not normalized.text and not requested_predicates:
            return []

        namespace_ids = namespace_ids or [DEFAULT_NAMESPACE]
        candidates: dict[str, KnowledgeSearchCandidate] = {}
        entities_by_id: dict[str, Entity] = {}

        for entity in self._iter_entities(
            entity_types=entity_types,
            namespace_ids=namespace_ids,
            limit=entity_scan_limit,
        ):
            entities_by_id[entity.id] = entity
            score_entity(entity, normalized, candidates)

        visible_items = self._current_view.list_items(
            namespace_ids=namespace_ids,
            include_sensitive=include_sensitive,
            as_of=as_of,
            limit=max(item_scan_limit, 1),
        )
        for item in visible_items:
            if item.subject_entity_id not in entities_by_id:
                subject = self._store.get_entity(item.subject_entity_id)
                if subject is not None:
                    entities_by_id[subject.id] = subject
            if item.object_entity_id and item.object_entity_id not in entities_by_id:
                obj = self._store.get_entity(item.object_entity_id)
                if obj is not None:
                    entities_by_id[obj.id] = obj
            self._score_item(
                item,
                normalized,
                requested_predicates=requested_predicates,
                candidates=candidates,
                entities_by_id=entities_by_id,
            )

        filtered = [
            candidate
            for candidate in candidates.values()
            if candidate.score > 0 and candidate.entity_id in entities_by_id
        ]
        if entity_types:
            allowed_types = set(entity_types)
            filtered = [
                candidate for candidate in filtered
                if entities_by_id[candidate.entity_id].entity_type in allowed_types
            ]

        filtered.sort(key=lambda candidate: (-candidate.score, candidate.entity_id))
        return filtered[: max(candidate_limit, 1)]

    def _iter_entities(
        self,
        *,
        entity_types: list[str] | None,
        namespace_ids: list[str],
        limit: int,
    ) -> list[Entity]:
        entities: list[Entity] = []
        seen: set[str] = set()
        types = entity_types or [None]
        for namespace_id in namespace_ids:
            for entity_type in types:
                for entity in self._store.search_entities(
                    entity_type=entity_type,
                    namespace_id=namespace_id,
                    limit=max(limit, 1),
                ):
                    if entity.id in seen:
                        continue
                    seen.add(entity.id)
                    entities.append(entity)
                    if len(entities) >= limit:
                        return entities
        return entities

    def _score_item(
        self,
        item: KnowledgeItem,
        normalized: _NormalizedQuery,
        *,
        requested_predicates: set[str],
        candidates: dict[str, KnowledgeSearchCandidate],
        entities_by_id: dict[str, Entity],
    ) -> None:
        record = self._predicate_records.get(item.predicate)
        predicate_terms = _predicate_terms(item.predicate, record)
        subject = entities_by_id.get(item.subject_entity_id)
        obj = entities_by_id.get(item.object_entity_id or "")

        predicate_score = _best_text_score(normalized, predicate_terms)
        requested = item.predicate in requested_predicates
        if requested:
            _candidate(candidates, item.subject_entity_id).add(
                55,
                field="predicate",
                predicate=item.predicate,
                reason=f"requested predicate {item.predicate}",
            )
            if item.object_entity_id:
                _candidate(candidates, item.object_entity_id).add(
                    24,
                    field="incoming_predicate",
                    predicate=item.predicate,
                    reason=f"incoming requested predicate {item.predicate}",
                )

        if predicate_score:
            _candidate(candidates, item.subject_entity_id).add(
                predicate_score * 0.7,
                field="predicate",
                predicate=item.predicate,
                reason=f"matched predicate {item.predicate}",
            )
            if item.object_entity_id:
                _candidate(candidates, item.object_entity_id).add(
                    predicate_score * 0.35,
                    field="incoming_predicate",
                    predicate=item.predicate,
                    reason=f"matched incoming predicate {item.predicate}",
                )

        if item.object_entity_id:
            if obj is not None:
                peer_score = _entity_text_score(obj, normalized)
                if peer_score:
                    _candidate(candidates, item.subject_entity_id).add(
                        peer_score * 0.45,
                        field="related_entity",
                        predicate=item.predicate,
                        reason=f"matched related entity {obj.canonical_name or obj.id}",
                    )
            if subject is not None:
                subject_score = _entity_text_score(subject, normalized)
                if subject_score and item.object_entity_id:
                    _candidate(candidates, item.object_entity_id).add(
                        subject_score * 0.35,
                        field="incoming_related_entity",
                        predicate=item.predicate,
                        reason=(
                            f"matched incoming related entity "
                            f"{subject.canonical_name or subject.id}"
                        ),
                    )
            return

        value_score = _best_text_score(normalized, _value_terms(item.value))
        if value_score:
            _candidate(candidates, item.subject_entity_id).add(
                value_score * 0.45,
                field="property_value",
                predicate=item.predicate,
                reason=f"matched value for {item.predicate}",
            )


def score_entity(
    entity: Entity,
    query: _NormalizedQuery,
    candidates: dict[str, KnowledgeSearchCandidate],
) -> None:
    """Score one entity's lightweight text fields."""
    name_terms = [entity.canonical_name, *entity.aliases]
    name_score = _best_text_score(query, name_terms)
    if name_score:
        _candidate(candidates, entity.id).add(
            name_score,
            field="entity_name",
            reason="matched entity name or alias",
        )

    tag_score = _best_text_score(query, entity.tags)
    if tag_score:
        _candidate(candidates, entity.id).add(
            tag_score * 0.45,
            field="entity_tags",
            reason="matched entity tag",
        )

    summary_score = _best_text_score(query, [entity.description, entity.summary])
    if summary_score:
        _candidate(candidates, entity.id).add(
            summary_score * 0.35,
            field="entity_summary",
            reason="matched entity description or summary",
        )


def _candidate(
    candidates: dict[str, KnowledgeSearchCandidate],
    entity_id: str,
) -> KnowledgeSearchCandidate:
    return candidates.setdefault(entity_id, KnowledgeSearchCandidate(entity_id=entity_id))


def _normalize_query(query: str) -> _NormalizedQuery:
    raw = str(query or "").strip()
    text = raw.lower()
    tokens = tuple(
        token for token in _SPLIT_RE.split(text)
        if len(token) >= 2
    )
    return _NormalizedQuery(raw=raw, text=text, tokens=tokens)


def _normalize_text(value: Any) -> str:
    return str(value or "").strip().lower()


def _best_text_score(query: _NormalizedQuery, values: list[Any] | tuple[Any, ...]) -> float:
    best = 0.0
    for value in values:
        text = _normalize_text(value)
        if not text or not query.text:
            continue
        if query.text == text:
            best = max(best, 100.0)
            continue
        if query.text in text:
            best = max(best, 74.0)
        elif text in query.text and len(text) >= 2:
            best = max(best, 58.0)
        token_hits = sum(1 for token in query.tokens if token in text)
        if token_hits:
            best = max(best, min(48.0, token_hits * 16.0))
    return best


def _entity_text_score(entity: Entity, query: _NormalizedQuery) -> float:
    return max(
        _best_text_score(query, [entity.canonical_name, *entity.aliases]),
        _best_text_score(query, [entity.description, entity.summary]) * 0.35,
    )


def _predicate_terms(
    predicate: str,
    record: PredicateRecord | None,
) -> list[str]:
    terms = [predicate, predicate.replace(".", " ")]
    if record is not None:
        terms.extend(record.aliases)
        terms.append(record.description)
    return terms


def _value_terms(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, list):
        return [str(item) for item in value]
    if isinstance(value, dict):
        terms: list[str] = []
        for key, val in value.items():
            terms.extend([str(key), str(val)])
        return terms
    return [str(value)]
