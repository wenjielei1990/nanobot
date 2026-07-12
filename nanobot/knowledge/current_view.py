"""Unified effective current-view projection for baseline and temporal items."""

from __future__ import annotations

from nanobot.knowledge.models import KnowledgeItem
from nanobot.knowledge.store import KnowledgeStore
from nanobot.knowledge.temporal import canonical_utc


class KnowledgeCurrentViewResolver:
    """Merge effective temporal overrides into baseline items by full slot identity."""

    def __init__(self, store: KnowledgeStore) -> None:
        self._store = store

    def list_items(
        self,
        *,
        subject_entity_id: str | None = None,
        predicates: list[str] | None = None,
        namespace_ids: list[str] | None = None,
        include_sensitive: bool = False,
        owner_user_id: str | None = None,
        as_of: str | None = None,
        limit: int = 50,
    ) -> list[KnowledgeItem]:
        """Return the effective view at ``as_of`` with one batched override read."""
        scan_limit = max(limit * 10, 200)
        baseline = self._store.search_items(
            subject_entity_id=subject_entity_id,
            predicates=predicates,
            namespace_ids=namespace_ids,
            include_sensitive=include_sensitive,
            owner_user_id=owner_user_id,
            limit=scan_limit,
        )
        explicit_as_of = as_of is not None
        overrides = self._store.search_temporal_overrides(
            subject_entity_id=subject_entity_id,
            predicates=predicates,
            namespace_ids=namespace_ids,
            include_sensitive=include_sensitive,
            owner_user_id=owner_user_id,
            as_of=canonical_utc(as_of),
            mode="effective",
            include_history=explicit_as_of,
            limit=scan_limit,
        )

        merged: dict[tuple[str, str, str], KnowledgeItem] = {
            self._slot_identity(item): item for item in baseline
        }
        for override in overrides:
            item = self._store.temporal_override_to_item(override)
            merged[self._slot_identity(item)] = item
        return sorted(
            merged.values(),
            key=lambda item: (item.updated_at, item.id),
            reverse=True,
        )[: max(limit, 1)]

    @staticmethod
    def _slot_identity(item: KnowledgeItem) -> tuple[str, str, str]:
        return (item.namespace_id, item.subject_entity_id, item.slot_key)
