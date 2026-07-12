"""Temporal knowledge storage, projection, and lifecycle tests."""

from __future__ import annotations

import pytest

from nanobot.knowledge.backend import KnowledgeBackend
from nanobot.knowledge.current_view import KnowledgeCurrentViewResolver
from nanobot.knowledge.doctor import KnowledgeDoctor
from nanobot.knowledge.models import Entity, KnowledgeItem
from nanobot.knowledge.store import KnowledgeStore
from nanobot.knowledge.temporal import TemporalOverride, canonical_utc


@pytest.fixture
def store(tmp_path):
    value = KnowledgeStore(tmp_path / "knowledge.db")
    try:
        yield value
    finally:
        value.close()


def _person(store: KnowledgeStore, entity_id: str) -> None:
    store.upsert_entity(Entity(id=entity_id, entity_type="person"))


def _place(store: KnowledgeStore, entity_id: str) -> None:
    store.upsert_entity(Entity(id=entity_id, entity_type="place"))


def _work_override(
    subject: str,
    value: str,
    start: str,
    end: str,
    *,
    override_id: str = "",
) -> TemporalOverride:
    return TemporalOverride(
        id=override_id,
        subject_entity_id=subject,
        predicate="work.status",
        kind="property",
        value=value,
        effective_from=start,
        effective_to=end,
        sensitivity="private",
    )


def test_canonical_utc_normalizes_equivalent_offsets() -> None:
    assert canonical_utc("2026-08-11T00:00:00-07:00") == (
        "2026-08-11T07:00:00.000000Z"
    )
    assert canonical_utc("2026-08-11T07:00:00+00:00") == (
        "2026-08-11T07:00:00.000000Z"
    )
    with pytest.raises(ValueError, match="explicit UTC offset"):
        canonical_utc("2026-08-11T07:00:00")


def test_current_view_overrides_baseline_only_inside_interval(store: KnowledgeStore) -> None:
    _person(store, "person:self")
    store.upsert_item(
        KnowledgeItem(
            subject_entity_id="person:self",
            predicate="work.status",
            value="working",
            sensitivity="private",
        )
    )
    override = store.upsert_temporal_override(
        _work_override(
            "person:self",
            "parental_leave",
            "2026-07-10T00:00:00-07:00",
            "2026-08-11T00:00:00-07:00",
        )
    )
    resolver = KnowledgeCurrentViewResolver(store)

    before = resolver.list_items(
        subject_entity_id="person:self",
        predicates=["work.status"],
        include_sensitive=True,
        as_of="2026-07-09T12:00:00-07:00",
    )
    during = resolver.list_items(
        subject_entity_id="person:self",
        predicates=["work.status"],
        include_sensitive=True,
        as_of="2026-07-20T12:00:00-07:00",
    )
    after = resolver.list_items(
        subject_entity_id="person:self",
        predicates=["work.status"],
        include_sensitive=True,
        as_of="2026-08-11T00:00:00-07:00",
    )

    assert [item.value for item in before] == ["working"]
    assert [item.value for item in during] == ["parental_leave"]
    assert during[0].metadata["override_id"] == override.id
    assert [item.value for item in after] == ["working"]


def test_bounded_assertion_without_baseline_returns_to_absent(store: KnowledgeStore) -> None:
    _person(store, "person:self")
    _place(store, "place:office")
    store.upsert_temporal_override(
        TemporalOverride(
            subject_entity_id="person:self",
            predicate="presence.expected_daytime_location",
            kind="relation",
            object_entity_id="place:office",
            effective_from="2026-07-10T07:00:00Z",
            effective_to="2026-09-10T07:00:00Z",
            sensitivity="private",
        )
    )
    resolver = KnowledgeCurrentViewResolver(store)

    during = resolver.list_items(
        subject_entity_id="person:self",
        predicates=["presence.expected_daytime_location"],
        include_sensitive=True,
        as_of="2026-08-01T07:00:00Z",
    )
    after = resolver.list_items(
        subject_entity_id="person:self",
        predicates=["presence.expected_daytime_location"],
        include_sensitive=True,
        as_of="2026-10-01T07:00:00Z",
    )

    assert during[0].object_entity_id == "place:office"
    assert after == []


def test_current_view_slot_identity_includes_subject(store: KnowledgeStore) -> None:
    _person(store, "person:a")
    _person(store, "person:b")
    for subject, value in (("person:a", "vacation"), ("person:b", "working")):
        store.upsert_temporal_override(
            _work_override(
                subject,
                value,
                "2026-07-01T00:00:00Z",
                "2026-08-01T00:00:00Z",
            )
        )

    items = KnowledgeCurrentViewResolver(store).list_items(
        predicates=["work.status"],
        include_sensitive=True,
        as_of="2026-07-15T00:00:00Z",
    )
    assert {(item.subject_entity_id, item.value) for item in items} == {
        ("person:a", "vacation"),
        ("person:b", "working"),
    }


def test_overlap_rejected_but_adjacent_interval_allowed(store: KnowledgeStore) -> None:
    _person(store, "person:self")
    store.upsert_temporal_override(
        _work_override(
            "person:self",
            "vacation",
            "2026-07-01T00:00:00Z",
            "2026-07-10T00:00:00Z",
        )
    )
    with pytest.raises(ValueError, match="overlaps"):
        store.upsert_temporal_override(
            _work_override(
                "person:self",
                "parental_leave",
                "2026-07-09T23:00:00Z",
                "2026-07-20T00:00:00Z",
            )
        )
    adjacent = store.upsert_temporal_override(
        _work_override(
            "person:self",
            "parental_leave",
            "2026-07-10T00:00:00Z",
            "2026-07-20T00:00:00Z",
        )
    )
    assert adjacent.id.startswith("override:")


def test_correction_excludes_self_from_overlap_check(store: KnowledgeStore) -> None:
    _person(store, "person:self")
    original = store.upsert_temporal_override(
        _work_override(
            "person:self",
            "vacation",
            "2026-07-01T00:00:00Z",
            "2026-07-10T00:00:00Z",
        )
    )
    corrected = store.upsert_temporal_override(
        _work_override(
            "person:self",
            "sick_leave",
            "2026-07-01T00:00:00Z",
            "2026-07-11T00:00:00Z",
            override_id=original.id,
        )
    )

    assert corrected.id == original.id
    assert corrected.value == "sick_leave"
    changes = store.list_changes(
        target_type="temporal_override",
        target_id=original.id,
        limit=10,
    )
    assert changes[0].reason == "correction"


def test_temporal_namespace_must_match_baseline_policy(store: KnowledgeStore) -> None:
    _person(store, "person:self")
    override = _work_override(
        "person:self",
        "vacation",
        "2026-07-01T00:00:00Z",
        "2026-07-10T00:00:00Z",
    )
    override.namespace_id = "personal:default"

    with pytest.raises(ValueError, match="namespace must be"):
        store.upsert_temporal_override(override)


def test_search_scores_effective_override_values(store: KnowledgeStore) -> None:
    store.upsert_entity(
        Entity(id="person:self", entity_type="person", canonical_name="Example User")
    )
    store.upsert_temporal_override(
        _work_override(
            "person:self",
            "parental_leave",
            "2026-07-01T00:00:00Z",
            "2026-08-01T00:00:00Z",
        )
    )

    results = KnowledgeBackend(store).search_entity_cards(
        query="parental leave",
        include_sensitive=True,
        as_of="2026-07-15T00:00:00Z",
    )

    assert results
    assert results[0].card.entity.entity_id == "person:self"
    assert results[0].card.properties[0].source == "temporal_override"


def test_cancel_and_early_end_write_canonical_reasons(store: KnowledgeStore) -> None:
    _person(store, "person:self")
    future = store.upsert_temporal_override(
        _work_override(
            "person:self",
            "vacation",
            "2026-09-01T00:00:00Z",
            "2026-09-10T00:00:00Z",
        )
    )
    active = store.upsert_temporal_override(
        _work_override(
            "person:self",
            "parental_leave",
            "2026-07-01T00:00:00Z",
            "2026-08-01T00:00:00Z",
        )
    )

    cancelled = store.cancel_temporal_override(
        future.id,
        effective_at="2026-08-15T00:00:00Z",
    )
    ended = store.cancel_temporal_override(
        active.id,
        effective_at="2026-07-15T00:00:00Z",
    )

    assert cancelled.status == "cancelled"
    assert store.get_temporal_override(future.id) is None
    assert ended.status == "ended_early"
    assert ended.override.effective_to == "2026-07-15T00:00:00.000000Z"
    reasons = [
        change.reason
        for change in store.list_changes(target_type="temporal_override", limit=20)
    ]
    assert "created" in reasons
    assert "cancelled" in reasons
    assert "ended_early" in reasons


def test_atomic_replacement_cancels_old_before_overlap_check(store: KnowledgeStore) -> None:
    _person(store, "person:self")
    old = store.upsert_temporal_override(
        _work_override(
            "person:self",
            "vacation",
            "2026-09-01T00:00:00Z",
            "2026-09-10T00:00:00Z",
        )
    )
    replacement, mutation = store.replace_temporal_override(
        old.id,
        _work_override(
            "person:self",
            "vacation",
            "2026-09-02T00:00:00Z",
            "2026-09-12T00:00:00Z",
        ),
        effective_at="2026-08-20T00:00:00Z",
    )

    assert mutation.status == "cancelled"
    assert store.get_temporal_override(old.id) is None
    assert store.get_temporal_override(replacement.id) is not None


def test_failed_atomic_replacement_preserves_original(store: KnowledgeStore) -> None:
    _person(store, "person:self")
    old = store.upsert_temporal_override(
        _work_override(
            "person:self",
            "vacation",
            "2026-09-01T00:00:00Z",
            "2026-09-10T00:00:00Z",
        )
    )
    store.upsert_temporal_override(
        _work_override(
            "person:self",
            "working",
            "2026-09-15T00:00:00Z",
            "2026-09-20T00:00:00Z",
        )
    )

    with pytest.raises(ValueError, match="replacement overlaps"):
        store.replace_temporal_override(
            old.id,
            _work_override(
                "person:self",
                "parental_leave",
                "2026-09-16T00:00:00Z",
                "2026-09-18T00:00:00Z",
            ),
            effective_at="2026-08-20T00:00:00Z",
        )

    assert store.get_temporal_override(old.id) is not None


def test_doctor_cleanup_preserves_expired_snapshot(store: KnowledgeStore) -> None:
    _person(store, "person:self")
    override = store.upsert_temporal_override(
        _work_override(
            "person:self",
            "vacation",
            "2026-06-01T00:00:00Z",
            "2026-06-10T00:00:00Z",
        )
    )

    removed = KnowledgeDoctor(store).cleanup_expired_temporal_overrides(
        as_of="2026-07-01T00:00:00Z"
    )

    assert removed == 1
    assert store.get_temporal_override(override.id) is None
    changes = store.list_changes(
        target_type="temporal_override",
        target_id=override.id,
        limit=10,
    )
    assert changes[0].reason == "expired"
    assert changes[0].before["value_json"] == "vacation"
    assert changes[0].after is None
    historical = KnowledgeCurrentViewResolver(store).list_items(
        subject_entity_id="person:self",
        predicates=["work.status"],
        include_sensitive=True,
        as_of="2026-06-05T00:00:00Z",
    )
    assert [item.value for item in historical] == ["vacation"]
