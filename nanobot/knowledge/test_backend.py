"""Tests for the runtime-facing KnowledgeBackend facade."""

from __future__ import annotations

from nanobot.knowledge.backend import KnowledgeBackend
from nanobot.knowledge.store import KnowledgeStore


def test_backend_searches_entities_and_lists_facts(tmp_path):
    store = KnowledgeStore(tmp_path / "knowledge.db")
    try:
        backend = KnowledgeBackend(store)
        backend.remember_fact(subject="home", key="address.city", value="Santa Clara")
        backend.remember_fact(subject="home", key="address.state", value="CA")

        entities = backend.search_entities(query="home", entity_types=["place"])
        assert len(entities) == 1
        assert entities[0].canonical_name == "Home"

        facts = backend.list_facts(
            subject_entity_id=entities[0].entity_id,
            predicates=["city", "address.state"],
        )
        assert {(f.predicate, f.value) for f in facts} == {
            ("address.city", "Santa Clara"),
            ("address.state", "CA"),
        }
        assert all(f.subject and f.subject.entity_id == entities[0].entity_id for f in facts)
    finally:
        store.close()


def test_backend_reads_personal_namespace_for_request_user(tmp_path):
    store = KnowledgeStore(tmp_path / "knowledge.db")
    try:
        backend = KnowledgeBackend(store)
        backend.remember_fact(
            subject="self",
            key="temperature unit",
            value="华氏",
            request_user_id="voice:user",
        )

        facts = backend.list_facts(
            subject="self",
            predicates=["preferences.temperature_unit"],
            request_user_id="voice:user",
        )
        assert len(facts) == 1
        assert facts[0].value == "fahrenheit"
        assert facts[0].namespace_id == "personal:voice:user"

        other_user = backend.list_facts(
            subject="self",
            predicates=["preferences.temperature_unit"],
            request_user_id="telegram:user",
        )
        assert other_user == []
    finally:
        store.close()


def test_backend_remembers_multiple_facts(tmp_path):
    store = KnowledgeStore(tmp_path / "knowledge.db")
    try:
        backend = KnowledgeBackend(store)
        results = backend.remember_facts(
            facts=[
                {"subject": "self", "key": "family.child", "value": "Huddy"},
                {"subject": "Huddy", "key": "profile.name", "value": "Huddy"},
                {"subject": "Huddy", "key": "profile.gender", "value": "男宝宝"},
            ],
        )

        assert [result.status for result in results] == ["written", "written", "written"]
        assert [result.predicate for result in results] == [
            "family.child",
            "profile.name",
            "profile.gender",
        ]
        assert results[2].value == "male"
    finally:
        store.close()
