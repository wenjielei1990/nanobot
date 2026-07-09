"""Tests for the read-only knowledge doctor."""

from __future__ import annotations

from nanobot.knowledge.doctor import KnowledgeDoctor
from nanobot.knowledge.models import Entity, KnowledgeItem
from nanobot.knowledge.store import KnowledgeStore


def _entity(entity_id: str, *, name: str, entity_type: str = "person") -> Entity:
    return Entity(
        id=entity_id,
        entity_type=entity_type,
        canonical_name=name,
        aliases=[name],
    )


def test_doctor_detects_duplicate_entities_and_missing_summary(tmp_path):
    store = KnowledgeStore(tmp_path / "knowledge.db")
    try:
        first = store.upsert_entity(_entity("person:one", name="Example Person"))
        second = store.upsert_entity(_entity("person:two", name="Example Person"))
        first.summary = "Example Person is one test person."
        store.upsert_entity(first)
        store.upsert_entity(second)

        warning_report = KnowledgeDoctor(store).run()
        info_report = KnowledgeDoctor(store).run(include_info=True)

        assert {
            issue.kind for issue in warning_report.issues
        } == {"duplicate_entity_candidate"}
        duplicate = warning_report.issues[0]
        assert duplicate.severity == "warning"
        assert set(duplicate.entity_ids) == {"person:one", "person:two"}
        assert "Example Person" in duplicate.evidence["names"]
        assert "missing_entity_card_text" not in {
            issue.kind for issue in warning_report.issues
        }
        assert "missing_entity_card_text" in {
            issue.kind for issue in info_report.issues
        }
    finally:
        store.close()


def test_doctor_detects_missing_inverse_relation(tmp_path):
    store = KnowledgeStore(tmp_path / "knowledge.db")
    try:
        store.upsert_entity(_entity("person:parent", name="Example Parent"))
        store.upsert_entity(_entity("person:child", name="Example Child"))
        relation = store.upsert_item(
            KnowledgeItem(
                subject_entity_id="person:parent",
                predicate="family.child",
                object_entity_id="person:child",
                value_type="entity_ref",
            )
        )

        report = KnowledgeDoctor(store).run()

        issue = next(
            issue for issue in report.issues
            if issue.kind == "missing_inverse_relation"
        )
        assert issue.severity == "warning"
        assert issue.fact_ids == [relation.id]
        assert issue.evidence["inverse_relation_type"] == "family.parent"
        assert issue.suggestions[0].payload == {
            "subject_entity_id": "person:child",
            "relation_type": "family.parent",
            "object_entity_id": "person:parent",
            "namespace_id": "household:default",
        }
    finally:
        store.close()


def test_doctor_detects_predicate_type_and_sensitivity_issues(tmp_path):
    store = KnowledgeStore(tmp_path / "knowledge.db")
    try:
        store.upsert_entity(_entity("person:child", name="Example Child"))
        birth_date = store.upsert_item(
            KnowledgeItem(
                subject_entity_id="person:child",
                predicate="profile.birth_date",
                value="2024-11-20",
                value_type="date",
                sensitivity="normal",
            )
        )
        address_city = store.upsert_item(
            KnowledgeItem(
                subject_entity_id="person:child",
                predicate="address.city",
                value="Example City",
                value_type="string",
            )
        )
        custom = store.upsert_item(
            KnowledgeItem(
                subject_entity_id="person:child",
                predicate="unknown.favorite_snack",
                value="Example Snack",
                value_type="string",
            )
        )

        report = KnowledgeDoctor(store).run()
        issues_by_kind = {issue.kind: issue for issue in report.issues}

        assert (
            issues_by_kind["sensitivity_weaker_than_predicate"].fact_ids
            == [birth_date.id]
        )
        assert issues_by_kind["subject_type_mismatch"].fact_ids == [address_city.id]
        assert issues_by_kind["predicate_not_registered"].fact_ids == [custom.id]
    finally:
        store.close()


def test_doctor_kind_filter(tmp_path):
    store = KnowledgeStore(tmp_path / "knowledge.db")
    try:
        store.upsert_entity(_entity("person:one", name="Example Person"))
        store.upsert_entity(_entity("person:two", name="Example Person"))

        report = KnowledgeDoctor(store).run(
            include_info=True,
            kinds={"missing_entity_card_text"},
        )

        assert report.issues
        assert {issue.kind for issue in report.issues} == {"missing_entity_card_text"}
    finally:
        store.close()
