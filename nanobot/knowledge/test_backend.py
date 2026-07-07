"""Tests for the runtime-facing KnowledgeBackend facade."""

from __future__ import annotations

from nanobot.knowledge.backend import KnowledgeBackend
from nanobot.knowledge.store import KnowledgeStore


def test_backend_searches_entities_and_lists_facts(tmp_path):
    store = KnowledgeStore(tmp_path / "knowledge.db")
    try:
        backend = KnowledgeBackend(store)
        backend.remember_fact(subject="home", key="address.city", value="Example City")
        backend.remember_fact(subject="home", key="address.state", value="EX")

        entities = backend.search_entities(query="home", entity_types=["place"])
        assert len(entities) == 1
        assert entities[0].canonical_name == "Home"

        facts = backend.list_facts(
            subject_entity_id=entities[0].entity_id,
            predicates=["city", "address.state"],
        )
        assert {(f.predicate, f.value) for f in facts} == {
            ("address.city", "Example City"),
            ("address.state", "EX"),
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
                {"subject": "self", "key": "family.child", "value": "Baby Example"},
                {"subject": "Baby Example", "key": "profile.name", "value": "Baby Example"},
                {"subject": "Baby Example", "key": "profile.gender", "value": "男宝宝"},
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


def test_backend_hard_delete_entity_cascades_attached_facts(tmp_path):
    store = KnowledgeStore(tmp_path / "knowledge.db")
    try:
        backend = KnowledgeBackend(store)
        backend.remember_facts(
            facts=[
                {"subject": "self", "key": "family.child.name", "value": "Baby Example"},
                {"subject": "Baby Example", "key": "profile.gender", "value": "male"},
            ]
        )
        child = backend.search_entities(query="Baby Example", entity_types=["person"])[0]

        counts = backend.hard_delete_entity(entity_id=child.entity_id)

        assert counts == {"entities": 1, "facts": 3}
        assert backend.search_entities(query="Baby Example", entity_types=["person"]) == []
        facts = backend.list_facts(include_sensitive=True)
        assert {fact.predicate for fact in facts} == {"account.user_id"}
    finally:
        store.close()


def test_backend_normalizes_child_compound_profile_facts(tmp_path):
    store = KnowledgeStore(tmp_path / "knowledge.db")
    try:
        backend = KnowledgeBackend(store)
        results = backend.remember_facts(
            facts=[
                {
                    "subject": "self",
                    "key": "family.child.name",
                    "value": "Example Child Fullname",
                },
                {"subject": "self", "key": "family.child.nickname", "value": "Baby Example"},
                {"subject": "self", "key": "family.child.nickname", "value": "Baby Ex"},
                {"subject": "self", "key": "family.child.birth_date", "value": "--06-03"},
                {"subject": "self", "key": "family.child.gender", "value": "男宝宝"},
            ],
        )

        assert [result.predicate for result in results] == [
            "family.child",
            "profile.name",
            "profile.nickname",
            "profile.nickname",
            "profile.birth_date",
            "profile.gender",
        ]
        assert [result.status for result in results] == [
            "written",
            "written",
            "written",
            "written",
            "needs_clarification",
            "written",
        ]

        child = backend.search_entities(query="Baby Example", entity_types=["person"])[0]
        assert child.canonical_name == "Example Child Fullname"
        assert {"Baby Example", "Baby Ex"}.issubset(set(child.aliases))

        facts = backend.list_facts(
            subject_entity_id=child.entity_id,
            predicates=["profile.name", "profile.nickname", "profile.birth_date", "profile.gender"],
            include_sensitive=True,
        )
        assert {(fact.predicate, fact.value) for fact in facts} == {
            ("profile.name", "Example Child Fullname"),
            ("profile.nickname", "Baby Example"),
            ("profile.nickname", "Baby Ex"),
            ("profile.gender", "male"),
        }
    finally:
        store.close()


def test_backend_normalizes_spouse_compound_profile_facts(tmp_path):
    store = KnowledgeStore(tmp_path / "knowledge.db")
    try:
        backend = KnowledgeBackend(store)
        results = backend.remember_facts(
            facts=[
                {"subject": "self", "key": "family.spouse.name", "value": "Example Friend"},
                {"subject": "self", "key": "family.spouse.nickname", "value": "Ali"},
            ],
        )

        assert [result.predicate for result in results] == [
            "family.spouse",
            "profile.name",
            "profile.nickname",
        ]
        assert [result.status for result in results] == ["written", "written", "written"]

        spouse = backend.search_entities(query="Ali", entity_types=["person"])[0]
        assert spouse.canonical_name == "Example Friend"
        assert "Ali" in spouse.aliases
    finally:
        store.close()
