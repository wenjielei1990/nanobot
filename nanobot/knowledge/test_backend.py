"""Tests for the runtime-facing KnowledgeBackend facade."""

from __future__ import annotations

from nanobot.knowledge.backend import KnowledgeBackend
from nanobot.knowledge.models import Entity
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

        assert counts == {"entities": 1, "facts": 4}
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


def test_backend_records_pediatrician_edge_and_clinic_place(tmp_path):
    store = KnowledgeStore(tmp_path / "knowledge.db")
    try:
        backend = KnowledgeBackend(store)
        results = backend.remember_facts(
            facts=[
                {"subject": "Baby Example", "key": "profile.name", "value": "Baby Example"},
                {
                    "subject": "Baby Example",
                    "key": "healthcare.pediatrician",
                    "value": "Dr. Jordan Example",
                },
                {
                    "subject": "Dr. Jordan Example",
                    "key": "profile.name",
                    "value": "Dr. Jordan Example",
                },
                {
                    "subject": "Dr. Jordan Example",
                    "key": "work.place",
                    "value": "Example Medical Plaza",
                },
                {
                    "subject": "Example Medical Plaza",
                    "key": "address.street",
                    "value": "123 Example Medical Plaza Suite 200",
                },
                {
                    "subject": "Example Medical Plaza",
                    "key": "address.city",
                    "value": "Example City",
                },
                {
                    "subject": "Example Medical Plaza",
                    "key": "address.zip",
                    "value": "99999",
                },
            ],
        )

        assert [result.predicate for result in results] == [
            "profile.name",
            "healthcare.pediatrician",
            "profile.name",
            "work.place",
            "address.street",
            "address.city",
            "address.zip",
        ]
        assert [result.status for result in results] == [
            "written",
            "needs_confirmation",
            "written",
            "written",
            "needs_confirmation",
            "written",
            "needs_confirmation",
        ]
        confirmed_provider = backend.confirm_fact(confirmation_id=results[1].pending_id or "")
        assert confirmed_provider.status == "written"

        child = backend.search_entities(query="Baby Example", entity_types=["person"])[0]
        doctor = backend.search_entities(query="Dr. Jordan Example", entity_types=["person"])[0]
        clinic = backend.search_entities(query="Example Medical Plaza", entity_types=["place"])[0]
        child_facts = backend.list_facts(
            subject_entity_id=child.entity_id,
            predicates=["healthcare.pediatrician"],
            include_sensitive=True,
        )
        doctor_facts = backend.list_facts(
            subject_entity_id=doctor.entity_id,
            predicates=["work.place"],
        )
        clinic_facts = backend.list_facts(
            subject_entity_id=clinic.entity_id,
            predicates=["address.city"],
        )

        assert child_facts[0].object_entity_id == doctor.entity_id
        assert doctor_facts[0].object_entity_id == clinic.entity_id
        assert clinic_facts[0].value == "Example City"
    finally:
        store.close()


def test_backend_remembers_explicit_graph_entities_and_edges(tmp_path):
    store = KnowledgeStore(tmp_path / "knowledge.db")
    try:
        backend = KnowledgeBackend(store)
        result = backend.remember_graph(
            entities=[
                {
                    "ref": "child",
                    "type": "person",
                    "name": "Baby Example",
                    "aliases": ["Baby"],
                },
                {
                    "ref": "doctor",
                    "type": "person",
                    "name": "Dr. Jordan Example",
                },
                {
                    "ref": "clinic",
                    "type": "place",
                    "name": "Example Medical Plaza",
                },
            ],
            facts=[
                {
                    "subject": "self",
                    "predicate": "family.child",
                    "predicate_source": "existing",
                    "object": "child",
                },
                {
                    "subject": "child",
                    "predicate": "profile.name",
                    "predicate_source": "existing",
                    "value": "Baby Example",
                },
                {
                    "subject": "child",
                    "predicate": "healthcare.pediatrician",
                    "predicate_source": "existing",
                    "object": "doctor",
                },
                {
                    "subject": "doctor",
                    "predicate": "work.place",
                    "predicate_source": "existing",
                    "object": "clinic",
                },
                {
                    "subject": "clinic",
                    "predicate": "address.city",
                    "predicate_source": "existing",
                    "value": "Example City",
                },
            ],
        )

        assert [entity.status for entity in result.entities] == [
            "resolved",
            "resolved",
            "resolved",
        ]
        assert [fact.status for fact in result.facts] == [
            "written",
            "written",
            "needs_confirmation",
            "written",
            "written",
        ]
        confirmed = backend.confirm_fact(confirmation_id=result.facts[2].pending_id or "")
        assert confirmed.status == "written"

        child = backend.search_entities(query="Baby", entity_types=["person"])[0]
        doctor = backend.search_entities(query="Dr. Jordan Example", entity_types=["person"])[0]
        clinic = backend.search_entities(query="Example Medical Plaza", entity_types=["place"])[0]
        child_provider = backend.list_facts(
            subject_entity_id=child.entity_id,
            predicates=["healthcare.pediatrician"],
            include_sensitive=True,
        )
        doctor_work = backend.list_facts(
            subject_entity_id=doctor.entity_id,
            predicates=["work.place"],
        )
        clinic_city = backend.list_facts(
            subject_entity_id=clinic.entity_id,
            predicates=["address.city"],
        )

        assert child_provider[0].object_entity_id == doctor.entity_id
        assert doctor_work[0].object_entity_id == clinic.entity_id
        assert clinic_city[0].value == "Example City"
    finally:
        store.close()


def test_backend_graph_does_not_write_facts_for_failed_entity_refs(tmp_path):
    store = KnowledgeStore(tmp_path / "knowledge.db")
    try:
        backend = KnowledgeBackend(store)
        result = backend.remember_graph(
            entities=[
                {"ref": "clinic", "type": "unknown_type", "name": "Example Clinic"},
            ],
            facts=[
                {
                    "subject": "clinic",
                    "predicate": "address.city",
                    "predicate_source": "existing",
                    "value": "Example City",
                },
            ],
        )

        assert result.entities[0].status == "needs_clarification"
        assert result.facts[0].status == "needs_clarification"
        assert "did not resolve" in result.facts[0].message
        assert backend.search_entities(query="Example Clinic") == []
    finally:
        store.close()


def test_backend_graph_uses_entity_id_when_provided(tmp_path):
    store = KnowledgeStore(tmp_path / "knowledge.db")
    try:
        first = store.upsert_entity(
            Entity(id="", entity_type="person", canonical_name="Alex", aliases=["Alex"])
        )
        second = store.upsert_entity(
            Entity(id="", entity_type="person", canonical_name="Alex", aliases=["Alex"])
        )
        backend = KnowledgeBackend(store)

        result = backend.remember_graph(
            entities=[
                {
                    "ref": "alex",
                    "type": "person",
                    "entity_id": second.id,
                    "name": "Alex",
                }
            ],
            facts=[
                {
                    "subject": "alex",
                    "predicate": "profile.nickname",
                    "predicate_source": "existing",
                    "value": "Al",
                },
            ],
        )

        assert result.entities[0].status == "resolved"
        assert result.entities[0].entity.entity_id == second.id
        facts = backend.list_facts(
            subject_entity_id=second.id,
            predicates=["profile.nickname"],
        )
        assert [fact.value for fact in facts] == ["Al"]
        assert backend.list_facts(
            subject_entity_id=first.id,
            predicates=["profile.nickname"],
        ) == []
    finally:
        store.close()


def test_backend_graph_returns_ambiguous_entity_candidates(tmp_path):
    store = KnowledgeStore(tmp_path / "knowledge.db")
    try:
        store.upsert_entity(
            Entity(id="", entity_type="person", canonical_name="Alex", aliases=["Alex"])
        )
        store.upsert_entity(
            Entity(id="", entity_type="person", canonical_name="Alex", aliases=["Alex"])
        )
        backend = KnowledgeBackend(store)

        result = backend.remember_graph(
            entities=[
                {"ref": "alex", "type": "person", "name": "Alex"},
            ],
            facts=[
                {
                    "subject": "alex",
                    "predicate": "profile.nickname",
                    "predicate_source": "existing",
                    "value": "Al",
                },
            ],
        )

        assert result.entities[0].status == "ambiguous"
        assert len(result.entities[0].candidates or []) == 2
        assert result.facts[0].status == "needs_clarification"
        assert backend.list_facts(predicates=["profile.nickname"]) == []
    finally:
        store.close()


def test_backend_graph_requires_unknown_predicate_declaration(tmp_path):
    store = KnowledgeStore(tmp_path / "knowledge.db")
    try:
        backend = KnowledgeBackend(store)

        result = backend.remember_graph(
            entities=[
                {"ref": "person", "type": "person", "name": "Example Person"},
                {"ref": "cleaner", "type": "person", "name": "Jordan Cleaner"},
            ],
            facts=[
                {
                    "subject": "person",
                    "predicate": "service.cleaner",
                    "predicate_source": "declared",
                    "object": "cleaner",
                },
            ],
        )

        assert result.facts[0].status == "needs_clarification"
        assert "missing from graph predicates" in result.facts[0].message
        assert store.get_predicate_record("service.cleaner") is None
    finally:
        store.close()


def test_backend_graph_requires_fact_predicate_source(tmp_path):
    store = KnowledgeStore(tmp_path / "knowledge.db")
    try:
        backend = KnowledgeBackend(store)

        result = backend.remember_graph(
            entities=[],
            facts=[
                {"subject": "self", "predicate": "profile.nickname", "value": "Example"},
            ],
        )

        assert result.facts[0].status == "needs_clarification"
        assert "predicate_source" in result.facts[0].message
        assert backend.list_facts(predicates=["profile.nickname"]) == []
    finally:
        store.close()


def test_backend_graph_rejects_existing_predicate_marked_declared(tmp_path):
    store = KnowledgeStore(tmp_path / "knowledge.db")
    try:
        backend = KnowledgeBackend(store)

        result = backend.remember_graph(
            entities=[],
            facts=[
                {
                    "subject": "self",
                    "predicate": "profile.nickname",
                    "predicate_source": "declared",
                    "value": "Example",
                },
            ],
        )

        assert result.facts[0].status == "needs_clarification"
        assert "already exists" in result.facts[0].message
        assert backend.list_facts(predicates=["profile.nickname"]) == []
    finally:
        store.close()


def test_backend_graph_rejects_declared_predicate_marked_existing(tmp_path):
    store = KnowledgeStore(tmp_path / "knowledge.db")
    try:
        backend = KnowledgeBackend(store)

        result = backend.remember_graph(
            predicates=[
                {
                    "predicate": "service.cleaner",
                    "value_type": "entity_ref",
                    "cardinality": "single_edge",
                    "sensitivity": "private",
                    "subject_types": ["person"],
                    "object_type": "person",
                    "description": "A person's house cleaner or cleaning service contact.",
                }
            ],
            entities=[
                {"ref": "person", "type": "person", "name": "Example Person"},
                {"ref": "cleaner", "type": "person", "name": "Jordan Cleaner"},
            ],
            facts=[
                {
                    "subject": "person",
                    "predicate": "service.cleaner",
                    "predicate_source": "existing",
                    "object": "cleaner",
                },
            ],
        )

        assert result.predicates[0].status == "unused"
        assert result.facts[0].status == "needs_clarification"
        assert "was declared in this graph" in result.facts[0].message
        assert store.get_predicate_record("service.cleaner") is None
        assert backend.list_facts(predicates=["service.cleaner"], include_sensitive=True) == []
    finally:
        store.close()


def test_backend_graph_does_not_persist_declared_predicate_when_entity_ref_fails(tmp_path):
    store = KnowledgeStore(tmp_path / "knowledge.db")
    try:
        backend = KnowledgeBackend(store)

        result = backend.remember_graph(
            predicates=[
                {
                    "predicate": "service.cleaner",
                    "value_type": "entity_ref",
                    "cardinality": "single_edge",
                    "sensitivity": "private",
                    "subject_types": ["person"],
                    "object_type": "person",
                    "description": "A person's house cleaner or cleaning service contact.",
                }
            ],
            entities=[
                {"ref": "cleaner", "type": "unknown_type", "name": "Jordan Cleaner"},
            ],
            facts=[
                {
                    "subject": "self",
                    "predicate": "service.cleaner",
                    "predicate_source": "declared",
                    "object": "cleaner",
                },
            ],
        )

        assert result.predicates[0].status == "unused"
        assert result.entities[0].status == "needs_clarification"
        assert result.facts[0].status == "needs_clarification"
        assert "did not resolve" in result.facts[0].message
        assert store.get_predicate_record("service.cleaner") is None
    finally:
        store.close()


def test_backend_graph_declares_and_uses_new_edge_predicate(tmp_path):
    store = KnowledgeStore(tmp_path / "knowledge.db")
    try:
        backend = KnowledgeBackend(store)

        result = backend.remember_graph(
            predicates=[
                {
                    "predicate": "service.cleaner",
                    "value_type": "entity_ref",
                    "cardinality": "single_edge",
                    "sensitivity": "private",
                    "subject_types": ["person"],
                    "object_type": "person",
                    "description": "A person's house cleaner or cleaning service contact.",
                }
            ],
            entities=[
                {"ref": "person", "type": "person", "name": "Example Person"},
                {"ref": "cleaner", "type": "person", "name": "Jordan Cleaner"},
            ],
            facts=[
                {
                    "subject": "person",
                    "predicate": "service.cleaner",
                    "predicate_source": "declared",
                    "object": "cleaner",
                },
            ],
        )

        assert result.predicates[0].status == "created"
        assert result.facts[0].status == "needs_confirmation"
        confirmed = backend.confirm_fact(confirmation_id=result.facts[0].pending_id or "")
        assert confirmed.status == "written"

        person = backend.search_entities(query="Example Person", entity_types=["person"])[0]
        cleaner = backend.search_entities(query="Jordan Cleaner", entity_types=["person"])[0]
        facts = backend.list_facts(
            subject_entity_id=person.entity_id,
            predicates=["service.cleaner"],
            include_sensitive=True,
        )
        assert facts[0].object_entity_id == cleaner.entity_id
    finally:
        store.close()


def test_backend_projects_current_entity_cards_from_facts(tmp_path):
    store = KnowledgeStore(tmp_path / "knowledge.db")
    try:
        backend = KnowledgeBackend(store)

        result = backend.remember_graph(
            entities=[
                {"ref": "child", "type": "person", "name": "Baby Example"},
                {"ref": "doctor", "type": "person", "name": "Dr. Jordan Example"},
            ],
            facts=[
                {
                    "subject": "self",
                    "predicate": "family.child",
                    "predicate_source": "existing",
                    "object": "child",
                },
                {
                    "subject": "child",
                    "predicate": "profile.gender",
                    "predicate_source": "existing",
                    "value": "male",
                },
                {
                    "subject": "child",
                    "predicate": "healthcare.pediatrician",
                    "predicate_source": "existing",
                    "object": "doctor",
                },
            ],
        )
        assert [fact.status for fact in result.facts] == [
            "written",
            "written",
            "needs_confirmation",
        ]
        backend.confirm_fact(confirmation_id=result.facts[2].pending_id or "")

        public_cards = backend.list_entity_cards()
        child_public = next(
            card for card in public_cards if card.entity.canonical_name == "Baby Example"
        )
        assert [(item.key, item.value) for item in child_public.properties] == [
            ("profile.gender", "male")
        ]
        assert {
            relation.relation_type for relation in child_public.outgoing_relations
        } == {"family.parent"}

        sensitive_cards = backend.list_entity_cards(include_sensitive=True)
        child_sensitive = next(
            card for card in sensitive_cards if card.entity.canonical_name == "Baby Example"
        )
        assert {
            relation.relation_type for relation in child_sensitive.outgoing_relations
        } == {"family.parent", "healthcare.pediatrician"}
        pediatrician = next(
            relation
            for relation in child_sensitive.outgoing_relations
            if relation.relation_type == "healthcare.pediatrician"
        )
        assert pediatrician.object_entity
        assert pediatrician.object_entity.canonical_name == "Dr. Jordan Example"
    finally:
        store.close()


def test_backend_get_entity_card_by_id_respects_sensitivity(tmp_path):
    store = KnowledgeStore(tmp_path / "knowledge.db")
    try:
        backend = KnowledgeBackend(store)
        result = backend.remember_graph(
            entities=[
                {"ref": "child", "type": "person", "name": "Baby Example"},
                {"ref": "doctor", "type": "person", "name": "Dr. Jordan Example"},
            ],
            facts=[
                {
                    "subject": "child",
                    "predicate": "profile.gender",
                    "predicate_source": "existing",
                    "value": "male",
                },
                {
                    "subject": "child",
                    "predicate": "healthcare.pediatrician",
                    "predicate_source": "existing",
                    "object": "doctor",
                },
            ],
        )
        backend.confirm_fact(confirmation_id=result.facts[1].pending_id or "")
        child = backend.search_entities(query="Baby Example", entity_types=["person"])[0]

        public_card = backend.get_entity_card(entity_id=child.entity_id)
        sensitive_card = backend.get_entity_card(
            entity_id=child.entity_id,
            include_sensitive=True,
        )

        assert public_card is not None
        assert [(item.key, item.value) for item in public_card.properties] == [
            ("profile.gender", "male")
        ]
        assert public_card.outgoing_relations == []
        assert sensitive_card is not None
        assert [
            relation.relation_type for relation in sensitive_card.outgoing_relations
        ] == ["healthcare.pediatrician"]
        assert backend.get_entity_card(entity_id="person:missing") is None
    finally:
        store.close()


def test_backend_graph_deletes_properties_and_inverse_relations(tmp_path):
    store = KnowledgeStore(tmp_path / "knowledge.db")
    try:
        backend = KnowledgeBackend(store)
        backend.remember_graph(
            entities=[
                {"ref": "child", "type": "person", "name": "Baby Example"},
            ],
            facts=[
                {
                    "subject": "self",
                    "predicate": "family.child",
                    "predicate_source": "existing",
                    "object": "child",
                },
                {
                    "subject": "child",
                    "predicate": "profile.nickname",
                    "predicate_source": "existing",
                    "value": "Baby",
                },
            ],
        )

        result = backend.remember_graph(
            entities=[
                {"ref": "child", "type": "person", "name": "Baby Example"},
            ],
            facts=[],
            deletes=[
                {"subject": "child", "predicate": "profile.nickname"},
                {"subject": "self", "predicate": "family.child", "object": "child"},
            ],
        )

        assert [item.status for item in result.deletes] == ["deleted", "deleted"]
        assert result.deletes[1].value == {"deleted": 2}
        child = backend.search_entities(query="Baby Example", entity_types=["person"])[0]
        assert backend.list_facts(
            subject_entity_id=child.entity_id,
            predicates=["profile.nickname", "family.parent"],
            include_sensitive=True,
        ) == []
        assert backend.list_facts(
            subject="self",
            predicates=["family.child"],
            include_sensitive=True,
        ) == []
    finally:
        store.close()
