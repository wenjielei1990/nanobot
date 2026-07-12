"""Knowledge item write path: validate endpoints → normalize → policy → store.

This is the explicit-write upper entry (brief §7–9). Agent-facing callers resolve
graph declarations before reaching this layer. The writer accepts entity ids
(plus the reserved ``self`` ref), then derives canonical predicate, value
normalization, sensitivity, and namespace server-side.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from nanobot.knowledge.models import DEFAULT_USER, KnowledgeItem
from nanobot.knowledge.pending import PendingItem, PendingStore
from nanobot.knowledge.policy import decide
from nanobot.knowledge.predicates import (
    SINGLE_EDGE,
    SINGLE_PROPERTY,
    PredicateSpec,
    namespace_for,
)
from nanobot.knowledge.resolver import EntityResolver
from nanobot.knowledge.store import KnowledgeStore
from nanobot.knowledge.temporal import TemporalOverride

_SELF_REFS = {"self", "me", "myself", "我", "本人"}


@dataclass
class WriteResult:
    """Outcome of a write attempt."""

    status: str  # written | needs_confirmation | needs_clarification | noop
    item: KnowledgeItem | None = None
    pending_id: str | None = None
    predicate: str = ""
    value: Any = None
    message: str = ""


class KnowledgeWriter:
    """Turn a normalized property/relation write into a stored knowledge item."""

    def __init__(
        self, store: KnowledgeStore, *, pending: PendingStore | None = None
    ) -> None:
        self._store = store
        self._resolver = EntityResolver(store)
        self._pending = pending or PendingStore()

    @property
    def store(self) -> KnowledgeStore:
        """Underlying store used by this writer."""
        return self._store

    def _resolve_endpoint(self, value: object, *, request_user_id: str) -> str | None:
        """Resolve only explicit ids or the reserved self ref for a write."""
        text = str(value or "").strip()
        if text.lower() in _SELF_REFS:
            return self._resolver.resolve_self(request_user_id, create=True)
        entity = self._store.get_entity(text) if text else None
        return entity.id if entity is not None else None

    def _apply_profile_to_entity(
        self,
        *,
        subject_id: str,
        predicate: str,
        value: Any,
    ) -> None:
        """Keep profile name/nickname writes searchable through entity labels."""
        if predicate not in ("profile.name", "profile.nickname"):
            return
        if not isinstance(value, str) or not value.strip():
            return
        entity = self._store.get_entity(subject_id)
        if entity is None:
            return
        label = value.strip()
        aliases = list(entity.aliases)
        if not any(alias.lower() == label.lower() for alias in aliases):
            aliases.append(label)
        if predicate == "profile.name" and label:
            entity.canonical_name = label
        entity.aliases = aliases
        self._store.upsert_entity(entity)

    def _inverse_edge_exists(
        self,
        *,
        subject_id: str,
        predicate: str,
        object_id: str,
        namespace_id: str,
    ) -> bool:
        """Return whether the inverse edge already exists."""
        candidates = self._store.search_items(
            subject_entity_id=subject_id,
            predicates=[predicate],
            namespace_ids=[namespace_id],
            include_sensitive=True,
            limit=200,
        )
        return any(fact.object_entity_id == object_id for fact in candidates)

    def _maybe_write_inverse_edge(
        self,
        fact: KnowledgeItem,
        spec: PredicateSpec | None,
        *,
        request_user_id: str,
        source_turn_id: str | None,
        source_item_id: str | None,
    ) -> None:
        """Repair missing inverse edges for curated mutual relationships."""
        if (
            spec is None
            or not spec.auto_inverse
            or not spec.inverse_predicate
            or fact.object_entity_id is None
        ):
            return
        inverse_predicate, inverse_spec = self._store.resolve_predicate(
            spec.inverse_predicate,
            namespace_id=fact.namespace_id,
        )
        if inverse_spec is None or inverse_spec.value_type != "entity_ref":
            return
        if self._inverse_edge_exists(
            subject_id=fact.object_entity_id,
            predicate=inverse_predicate,
            object_id=fact.subject_entity_id,
            namespace_id=fact.namespace_id,
        ):
            return
        self._store.upsert_item(
            KnowledgeItem(
                subject_entity_id=fact.object_entity_id,
                predicate=inverse_predicate,
                value=None,
                value_type="entity_ref",
                object_entity_id=fact.subject_entity_id,
                sensitivity=inverse_spec.sensitivity,
                namespace_id=fact.namespace_id,
                owner_user_id=request_user_id,
                source_turn_id=source_turn_id,
                source_item_id=source_item_id,
                metadata={"auto_inverse_of": fact.id},
            )
        )

    def write_item(
        self,
        *,
        subject: str,
        key: str,
        value: Any,
        request_user_id: str = DEFAULT_USER,
        source_turn_id: str | None = None,
        source_item_id: str | None = None,
    ) -> WriteResult:
        prepared = self._prepare_item(
            subject=subject,
            key=key,
            value=value,
            request_user_id=request_user_id,
            source_turn_id=source_turn_id,
            source_item_id=source_item_id,
        )
        if isinstance(prepared, WriteResult):
            return prepared
        item, spec = prepared

        prior = self._store.get_item(
            subject_entity_id=item.subject_entity_id,
            predicate=item.predicate,
            namespace_id=item.namespace_id,
        )
        if decide(item.sensitivity, prior) == "needs_confirmation":
            pending_id = self._put_pending(item, request_user_id=request_user_id)
            return WriteResult(
                status="needs_confirmation",
                item=item,
                pending_id=pending_id,
                predicate=item.predicate,
                value=item.value,
            )

        stored = self._store.upsert_item(item)
        self._apply_profile_to_entity(
            subject_id=stored.subject_entity_id,
            predicate=stored.predicate,
            value=stored.value,
        )
        self._maybe_write_inverse_edge(
            stored,
            spec,
            request_user_id=request_user_id,
            source_turn_id=source_turn_id,
            source_item_id=source_item_id,
        )
        return WriteResult(
            status="written",
            item=stored,
            predicate=stored.predicate,
            value=stored.value,
        )

    def write_temporal_item(
        self,
        *,
        subject: str,
        key: str,
        value: Any,
        effective_from: str | None,
        effective_to: str | None,
        override_id: str | None = None,
        replaces_override_id: str | None = None,
        replacement_effective_at: str | None = None,
        request_user_id: str = DEFAULT_USER,
        source_turn_id: str | None = None,
        source_item_id: str | None = None,
    ) -> WriteResult:
        """Write one bounded temporal property/relation using shared validation."""
        prepared = self._prepare_item(
            subject=subject,
            key=key,
            value=value,
            request_user_id=request_user_id,
            source_turn_id=source_turn_id,
            source_item_id=source_item_id,
        )
        if isinstance(prepared, WriteResult):
            return prepared
        item, _ = prepared
        record = self._store.get_predicate_record(item.predicate)
        if record is None or record.cardinality not in {SINGLE_PROPERTY, SINGLE_EDGE}:
            return WriteResult(
                status="needs_clarification",
                predicate=item.predicate,
                value=value,
                message="unsupported_temporal_cardinality",
            )

        prior_override = (
            self._store.get_temporal_override(override_id) if override_id else None
        )
        if override_id and prior_override is None:
            return WriteResult(
                status="needs_clarification",
                predicate=item.predicate,
                value=value,
                message=f"temporal override {override_id!r} does not exist",
            )
        if prior_override is not None:
            effective_from = effective_from or prior_override.effective_from
            effective_to = effective_to or prior_override.effective_to
        if not effective_to:
            return WriteResult(
                status="needs_clarification",
                predicate=item.predicate,
                value=value,
                message="temporary knowledge requires effective_to",
            )

        prior = self._store.get_item(
            subject_entity_id=item.subject_entity_id,
            predicate=item.predicate,
            namespace_id=item.namespace_id,
        )
        if decide(item.sensitivity, prior) == "needs_confirmation":
            pending_id = self._put_pending(
                item,
                request_user_id=request_user_id,
                effective_from=effective_from,
                effective_to=effective_to,
                override_id=override_id,
                replaces_override_id=replaces_override_id,
                replacement_effective_at=replacement_effective_at,
            )
            return WriteResult(
                status="needs_confirmation",
                item=item,
                pending_id=pending_id,
                predicate=item.predicate,
                value=item.value,
            )

        try:
            candidate = TemporalOverride(
                id=override_id or "",
                subject_entity_id=item.subject_entity_id,
                predicate=item.predicate,
                kind="relation" if item.object_entity_id else "property",
                value=item.value,
                object_entity_id=item.object_entity_id,
                effective_from=effective_from or "",
                effective_to=effective_to,
                sensitivity=item.sensitivity,
                namespace_id=item.namespace_id,
                owner_user_id=item.owner_user_id,
                source_turn_id=item.source_turn_id,
                source_item_id=item.source_item_id,
            )
            if replaces_override_id:
                override, mutation = self._store.replace_temporal_override(
                    replaces_override_id,
                    candidate,
                    effective_at=replacement_effective_at,
                    actor_user_id=request_user_id,
                )
            else:
                override = self._store.upsert_temporal_override(candidate)
                mutation = None
        except ValueError as exc:
            return WriteResult(
                status="needs_clarification",
                predicate=item.predicate,
                value=value,
                message=str(exc),
            )
        projected = self._store.temporal_override_to_item(override)
        if mutation is not None:
            projected.metadata["replaces_override_id"] = replaces_override_id
            projected.metadata["replacement_status"] = mutation.status
        return WriteResult(
            status="written",
            item=projected,
            predicate=item.predicate,
            value=item.value,
        )

    def cancel_temporal_item(
        self,
        *,
        override_id: str,
        effective_at: str | None,
        request_user_id: str = DEFAULT_USER,
    ) -> WriteResult:
        """Cancel or end one temporal override selected by stable id."""
        try:
            result = self._store.cancel_temporal_override(
                override_id,
                effective_at=effective_at,
                actor_user_id=request_user_id,
            )
        except ValueError as exc:
            return WriteResult(status="needs_clarification", message=str(exc))
        if result.override is None:
            return WriteResult(status="noop", message=result.message or result.status)
        item = self._store.temporal_override_to_item(result.override)
        if result.status in {"cancelled", "ended_early"}:
            return WriteResult(
                status="deleted" if result.status == "cancelled" else "written",
                item=item,
                predicate=result.override.predicate,
                value={"temporal_status": result.status},
                message=result.status,
            )
        return WriteResult(
            status="noop",
            item=item,
            predicate=result.override.predicate,
            message=result.status,
        )

    def _prepare_item(
        self,
        *,
        subject: str,
        key: str,
        value: Any,
        request_user_id: str,
        source_turn_id: str | None,
        source_item_id: str | None,
    ) -> tuple[KnowledgeItem, PredicateSpec | None] | WriteResult:
        """Resolve and normalize a candidate without choosing its storage layer."""
        predicate, spec = self._store.resolve_predicate(key)
        namespace = namespace_for(predicate, request_user_id)
        subject_id = self._resolve_endpoint(subject, request_user_id=request_user_id)
        if subject_id is None:
            return WriteResult(
                status="needs_clarification",
                predicate=predicate,
                message=(
                    f"write subject {subject!r} must be an entity_id, a resolved graph ref, "
                    "or the reserved self ref"
                ),
            )

        object_id: str | None = None
        if spec is not None and spec.value_type == "entity_ref":
            object_id = self._resolve_endpoint(value, request_user_id=request_user_id)
            if object_id is None:
                return WriteResult(
                    status="needs_clarification",
                    predicate=predicate,
                    message=(
                        f"write object {value!r} must be an entity_id, a resolved graph ref, "
                        "or the reserved self ref"
                    ),
                )
            store_value, value_type, sensitivity = None, "entity_ref", spec.sensitivity
        elif spec is not None:
            # Curated property: normalize + validate against the spec.
            canonical = spec.normalize(str(value))
            if canonical is None or (spec.values and canonical not in spec.values):
                return WriteResult(
                    status="needs_clarification",
                    predicate=predicate,
                    value=value,
                    message=f"could not interpret {value!r} for {predicate}",
                )
            store_value, value_type, sensitivity = (
                canonical,
                spec.value_type,
                spec.sensitivity,
            )
        else:
            return WriteResult(
                status="needs_clarification",
                predicate=predicate,
                value=value,
                message=(
                    f"predicate {predicate!r} is not registered; declare it "
                    "with a description in graph predicates[] before using it"
                ),
            )

        return (
            KnowledgeItem(
                subject_entity_id=subject_id,
                predicate=predicate,
                value=store_value,
                value_type=value_type,
                object_entity_id=object_id,
                sensitivity=sensitivity,
                namespace_id=namespace,
                owner_user_id=request_user_id,
                source_turn_id=source_turn_id,
                source_item_id=source_item_id,
            ),
            spec,
        )

    def _put_pending(
        self,
        item: KnowledgeItem,
        *,
        request_user_id: str,
        effective_from: str | None = None,
        effective_to: str | None = None,
        override_id: str | None = None,
        replaces_override_id: str | None = None,
        replacement_effective_at: str | None = None,
    ) -> str:
        return self._pending.put(
            PendingItem(
                subject_entity_id=item.subject_entity_id,
                predicate=item.predicate,
                value=item.value,
                value_type=item.value_type,
                sensitivity=item.sensitivity,
                object_entity_id=item.object_entity_id,
                namespace_id=item.namespace_id,
                owner_user_id=item.owner_user_id,
                source_turn_id=item.source_turn_id,
                source_item_id=item.source_item_id,
                effective_from=effective_from,
                effective_to=effective_to,
                override_id=override_id,
                replaces_override_id=replaces_override_id,
                replacement_effective_at=replacement_effective_at,
            ),
            actor_user_id=request_user_id,
        )

    def confirm_pending_item(
        self, pending_id: str, *, request_user_id: str = DEFAULT_USER
    ) -> WriteResult:
        candidate = self._pending.pop(pending_id, actor_user_id=request_user_id)
        if candidate is None:
            return WriteResult(status="noop", message="pending not found or not yours")
        if candidate.effective_to:
            try:
                pending_override = TemporalOverride(
                    id=candidate.override_id or "",
                    subject_entity_id=candidate.subject_entity_id,
                    predicate=candidate.predicate,
                    kind="relation" if candidate.object_entity_id else "property",
                    value=candidate.value,
                    object_entity_id=candidate.object_entity_id,
                    effective_from=candidate.effective_from or "",
                    effective_to=candidate.effective_to,
                    sensitivity=candidate.sensitivity,
                    namespace_id=candidate.namespace_id,
                    owner_user_id=candidate.owner_user_id,
                    source_turn_id=candidate.source_turn_id,
                    source_item_id=candidate.source_item_id,
                )
                if candidate.replaces_override_id:
                    override, _ = self._store.replace_temporal_override(
                        candidate.replaces_override_id,
                        pending_override,
                        effective_at=candidate.replacement_effective_at,
                        actor_user_id=request_user_id,
                    )
                else:
                    override = self._store.upsert_temporal_override(pending_override)
            except ValueError as exc:
                return WriteResult(
                    status="needs_clarification",
                    predicate=candidate.predicate,
                    value=candidate.value,
                    message=str(exc),
                )
            item = self._store.temporal_override_to_item(override)
            return WriteResult(
                status="written",
                item=item,
                predicate=candidate.predicate,
                value=candidate.value,
            )
        item = self._store.upsert_item(
            KnowledgeItem(
                subject_entity_id=candidate.subject_entity_id,
                predicate=candidate.predicate,
                value=candidate.value,
                value_type=candidate.value_type,
                object_entity_id=candidate.object_entity_id,
                sensitivity=candidate.sensitivity,
                namespace_id=candidate.namespace_id,
                owner_user_id=candidate.owner_user_id,
                source_turn_id=candidate.source_turn_id,
                source_item_id=candidate.source_item_id,
            )
        )
        _, spec = self._store.resolve_predicate(
            candidate.predicate,
            namespace_id=candidate.namespace_id,
        )
        self._maybe_write_inverse_edge(
            item,
            spec,
            request_user_id=candidate.owner_user_id,
            source_turn_id=candidate.source_turn_id,
            source_item_id=candidate.source_item_id,
        )
        return WriteResult(
            status="written",
            item=item,
            predicate=candidate.predicate,
            value=candidate.value,
        )
