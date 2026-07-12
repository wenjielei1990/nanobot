"""Tests for the runtime-facing KnowledgeBackend facade."""

from __future__ import annotations

from nanobot.knowledge.backend import KnowledgeBackend
from nanobot.knowledge.models import Entity, KnowledgeItem
from nanobot.knowledge.store import KnowledgeStore


def _remember_graph(
    backend: KnowledgeBackend,
    *,
    entity_types: list[dict] | None = None,
    entities: list[dict] | None = None,
    properties: list[dict] | None = None,
    relations: list[dict] | None = None,
    request_user_id: str = "default",
):
    return backend.remember_graph(
        entity_types=entity_types or [],
        entities=entities or [],
        properties=properties or [],
        relations=relations or [],
        request_user_id=request_user_id,
    )


def test_backend_searches_entities_and_lists_facts(tmp_path):
    store = KnowledgeStore(tmp_path / "knowledge.db")
    try:
        backend = KnowledgeBackend(store)
        _remember_graph(
            backend,
            entities=[{"ref": "home", "type": "place", "name": "Home"}],
            properties=[
                {"entity_ref": "home", "key": "address.city", "value": "Example City"},
                {"entity_ref": "home", "key": "address.state", "value": "EX"},
            ],
        )

        entities = backend.search_entities(query="home", entity_types=["place"])
        assert len(entities) == 1
        assert entities[0].canonical_name == "Home"

        facts = backend.list_items(
            subject_entity_id=entities[0].entity_id,
            predicates=["city", "address.state"],
        )
        assert {(f.predicate, f.value) for f in facts} == {
            ("address.city", "Example City"),
            ("address.state", "EX"),
        }
        assert all(
            f.subject and f.subject.entity_id == entities[0].entity_id for f in facts
        )
    finally:
        store.close()


def test_backend_keeps_legacy_typed_entity_ids_readable(tmp_path):
    store = KnowledgeStore(tmp_path / "knowledge.db")
    try:
        backend = KnowledgeBackend(store)
        legacy = store.upsert_entity(
            Entity(
                id="person:legacy",
                entity_type="person",
                canonical_name="Legacy Person",
            )
        )
        store.upsert_item(
            KnowledgeItem(
                subject_entity_id=legacy.id,
                predicate="profile.nickname",
                value="Legacy",
            )
        )

        items = backend.list_items(
            subject="person:legacy",
            predicates=["profile.nickname"],
        )

        assert len(items) == 1
        assert items[0].subject_entity_id == "person:legacy"
        assert items[0].value == "Legacy"
    finally:
        store.close()


def test_backend_reads_personal_namespace_for_request_user(tmp_path):
    store = KnowledgeStore(tmp_path / "knowledge.db")
    try:
        backend = KnowledgeBackend(store)
        _remember_graph(
            backend,
            properties=[
                {
                    "entity_ref": "self",
                    "key": "temperature unit",
                    "value": "华氏",
                }
            ],
            request_user_id="voice:user",
        )

        facts = backend.list_items(
            subject="self",
            predicates=["preferences.temperature_unit"],
            request_user_id="voice:user",
        )
        assert len(facts) == 1
        assert facts[0].value == "fahrenheit"
        assert facts[0].namespace_id == "personal:voice:user"

        other_user = backend.list_items(
            subject="self",
            predicates=["preferences.temperature_unit"],
            request_user_id="telegram:user",
        )
        assert other_user == []
    finally:
        store.close()


def test_backend_writes_multiple_graph_items(tmp_path):
    store = KnowledgeStore(tmp_path / "knowledge.db")
    try:
        backend = KnowledgeBackend(store)
        result = _remember_graph(
            backend,
            entities=[{"ref": "child", "type": "person", "name": "Baby Example"}],
            properties=[
                {"entity_ref": "child", "key": "profile.name", "value": "Baby Example"},
                {"entity_ref": "child", "key": "profile.gender", "value": "男宝宝"},
            ],
            relations=[
                {
                    "subject_ref": "self",
                    "relation_type": "family.child",
                    "object_ref": "child",
                }
            ],
        )

        assert [write.status for write in result.writes] == [
            "written",
            "written",
            "written",
        ]
        assert [write.predicate for write in result.writes] == [
            "profile.name",
            "profile.gender",
            "family.child",
        ]
        assert result.writes[1].value == "male"
    finally:
        store.close()


def test_backend_hard_delete_entity_cascades_attached_items(tmp_path):
    store = KnowledgeStore(tmp_path / "knowledge.db")
    try:
        backend = KnowledgeBackend(store)
        _remember_graph(
            backend,
            entities=[{"ref": "child", "type": "person", "name": "Baby Example"}],
            properties=[
                {"entity_ref": "child", "key": "profile.name", "value": "Baby Example"},
                {"entity_ref": "child", "key": "profile.gender", "value": "male"},
            ],
            relations=[
                {
                    "subject_ref": "self",
                    "relation_type": "family.child",
                    "object_ref": "child",
                }
            ],
        )
        child = backend.search_entities(query="Baby Example", entity_types=["person"])[
            0
        ]

        counts = backend.hard_delete_entity(entity_id=child.entity_id)

        assert counts == {"entities": 1, "properties": 2, "relations": 2}
        assert (
            backend.search_entities(query="Baby Example", entity_types=["person"]) == []
        )
        facts = backend.list_items(include_sensitive=True)
        assert {fact.predicate for fact in facts} == {"account.user_id"}
    finally:
        store.close()


def test_backend_writes_child_graph_profile(tmp_path):
    store = KnowledgeStore(tmp_path / "knowledge.db")
    try:
        backend = KnowledgeBackend(store)
        result = _remember_graph(
            backend,
            entities=[
                {
                    "ref": "child",
                    "type": "person",
                    "name": "Example Child Fullname",
                    "aliases": ["Baby Example", "Baby Ex"],
                }
            ],
            properties=[
                {
                    "entity_ref": "child",
                    "key": "profile.name",
                    "value": "Example Child Fullname",
                },
                {
                    "entity_ref": "child",
                    "key": "profile.nickname",
                    "value": "Baby Example",
                },
                {"entity_ref": "child", "key": "profile.nickname", "value": "Baby Ex"},
                {
                    "entity_ref": "child",
                    "key": "profile.birth_date",
                    "value": "--07-14",
                },
                {"entity_ref": "child", "key": "profile.gender", "value": "男宝宝"},
            ],
            relations=[
                {
                    "subject_ref": "self",
                    "relation_type": "family.child",
                    "object_ref": "child",
                }
            ],
        )

        assert [write.predicate for write in result.writes] == [
            "profile.name",
            "profile.nickname",
            "profile.nickname",
            "profile.birth_date",
            "profile.gender",
            "family.child",
        ]
        assert [write.status for write in result.writes] == [
            "written",
            "written",
            "written",
            "needs_clarification",
            "written",
            "written",
        ]

        child = backend.search_entities(query="Baby Example", entity_types=["person"])[
            0
        ]
        assert child.canonical_name == "Example Child Fullname"
        assert {"Baby Example", "Baby Ex"}.issubset(set(child.aliases))

        facts = backend.list_items(
            subject_entity_id=child.entity_id,
            predicates=[
                "profile.name",
                "profile.nickname",
                "profile.birth_date",
                "profile.gender",
            ],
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


def test_backend_writes_spouse_graph_profile(tmp_path):
    store = KnowledgeStore(tmp_path / "knowledge.db")
    try:
        backend = KnowledgeBackend(store)
        result = _remember_graph(
            backend,
            entities=[
                {
                    "ref": "spouse",
                    "type": "person",
                    "name": "Example Friend",
                    "aliases": ["Ali"],
                }
            ],
            properties=[
                {
                    "entity_ref": "spouse",
                    "key": "profile.name",
                    "value": "Example Friend",
                },
                {"entity_ref": "spouse", "key": "profile.nickname", "value": "Ali"},
            ],
            relations=[
                {
                    "subject_ref": "self",
                    "relation_type": "family.spouse",
                    "object_ref": "spouse",
                }
            ],
        )

        assert [write.predicate for write in result.writes] == [
            "profile.name",
            "profile.nickname",
            "family.spouse",
        ]
        assert [write.status for write in result.writes] == [
            "written",
            "written",
            "written",
        ]

        spouse = backend.search_entities(query="Ali", entity_types=["person"])[0]
        assert spouse.canonical_name == "Example Friend"
        assert "Ali" in spouse.aliases
    finally:
        store.close()


def test_backend_records_pediatrician_edge_and_clinic_place(tmp_path):
    store = KnowledgeStore(tmp_path / "knowledge.db")
    try:
        backend = KnowledgeBackend(store)
        result = _remember_graph(
            backend,
            entities=[
                {"ref": "child", "type": "person", "name": "Baby Example"},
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
            properties=[
                {"entity_ref": "child", "key": "profile.name", "value": "Baby Example"},
                {
                    "entity_ref": "doctor",
                    "key": "profile.name",
                    "value": "Dr. Jordan Example",
                },
                {
                    "entity_ref": "clinic",
                    "key": "address.street",
                    "value": "123 Example Medical Plaza Suite 200",
                },
                {
                    "entity_ref": "clinic",
                    "key": "address.city",
                    "value": "Example City",
                },
                {
                    "entity_ref": "clinic",
                    "key": "address.zip",
                    "value": "99999",
                },
            ],
            relations=[
                {
                    "subject_ref": "child",
                    "relation_type": "healthcare.pediatrician",
                    "object_ref": "doctor",
                },
                {
                    "subject_ref": "doctor",
                    "relation_type": "work.place",
                    "object_ref": "clinic",
                },
            ],
        )

        assert [write.predicate for write in result.writes] == [
            "profile.name",
            "profile.name",
            "address.street",
            "address.city",
            "address.zip",
            "healthcare.pediatrician",
            "work.place",
        ]
        assert [write.status for write in result.writes] == [
            "written",
            "written",
            "written",
            "written",
            "written",
            "written",
            "written",
        ]

        child = backend.search_entities(query="Baby Example", entity_types=["person"])[
            0
        ]
        doctor = backend.search_entities(
            query="Dr. Jordan Example", entity_types=["person"]
        )[0]
        clinic = backend.search_entities(
            query="Example Medical Plaza", entity_types=["place"]
        )[0]
        child_facts = backend.list_items(
            subject_entity_id=child.entity_id,
            predicates=["healthcare.pediatrician"],
            include_sensitive=True,
        )
        doctor_facts = backend.list_items(
            subject_entity_id=doctor.entity_id,
            predicates=["work.place"],
        )
        clinic_facts = backend.list_items(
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
            properties=[
                {
                    "entity_ref": "child",
                    "key": "profile.name",
                    "predicate_source": "existing",
                    "value": "Baby Example",
                },
                {
                    "entity_ref": "clinic",
                    "key": "address.city",
                    "predicate_source": "existing",
                    "value": "Example City",
                },
            ],
            relations=[
                {
                    "subject_ref": "self",
                    "relation_type": "family.child",
                    "predicate_source": "existing",
                    "object_ref": "child",
                },
                {
                    "subject_ref": "child",
                    "relation_type": "healthcare.pediatrician",
                    "predicate_source": "existing",
                    "object_ref": "doctor",
                },
                {
                    "subject_ref": "doctor",
                    "relation_type": "work.place",
                    "predicate_source": "existing",
                    "object_ref": "clinic",
                },
            ],
        )

        assert [entity.status for entity in result.entities] == [
            "resolved",
            "resolved",
            "resolved",
        ]
        assert [fact.status for fact in result.writes] == [
            "written",
            "written",
            "written",
            "written",
            "written",
        ]

        child = backend.search_entities(query="Baby", entity_types=["person"])[0]
        doctor = backend.search_entities(
            query="Dr. Jordan Example", entity_types=["person"]
        )[0]
        clinic = backend.search_entities(
            query="Example Medical Plaza", entity_types=["place"]
        )[0]
        child_provider = backend.list_items(
            subject_entity_id=child.entity_id,
            predicates=["healthcare.pediatrician"],
            include_sensitive=True,
        )
        doctor_work = backend.list_items(
            subject_entity_id=doctor.entity_id,
            predicates=["work.place"],
        )
        clinic_city = backend.list_items(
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
            properties=[
                {
                    "entity_ref": "clinic",
                    "key": "address.city",
                    "predicate_source": "existing",
                    "value": "Example City",
                },
            ],
        )

        assert result.entities[0].status == "needs_clarification"
        assert result.writes[0].status == "needs_clarification"
        assert "did not resolve" in result.writes[0].message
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
            properties=[
                {
                    "entity_ref": "alex",
                    "key": "profile.nickname",
                    "predicate_source": "existing",
                    "value": "Al",
                },
            ],
        )

        assert result.entities[0].status == "resolved"
        assert result.entities[0].entity.entity_id == second.id
        facts = backend.list_items(
            subject_entity_id=second.id,
            predicates=["profile.nickname"],
        )
        assert [fact.value for fact in facts] == ["Al"]
        assert (
            backend.list_items(
                subject_entity_id=first.id,
                predicates=["profile.nickname"],
            )
            == []
        )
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
            properties=[
                {
                    "entity_ref": "alex",
                    "key": "profile.nickname",
                    "predicate_source": "existing",
                    "value": "Al",
                },
            ],
        )

        assert result.entities[0].status == "ambiguous"
        assert len(result.entities[0].candidates or []) == 2
        assert result.writes[0].status == "needs_clarification"
        assert backend.list_items(predicates=["profile.nickname"]) == []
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
            relations=[
                {
                    "subject_ref": "person",
                    "relation_type": "service.cleaner",
                    "predicate_source": "declared",
                    "object_ref": "cleaner",
                },
            ],
        )

        assert result.writes[0].status == "needs_clarification"
        assert "missing from graph predicates" in result.writes[0].message
        assert store.get_predicate_record("service.cleaner") is None
    finally:
        store.close()


def test_backend_graph_defaults_existing_predicate_source(tmp_path):
    store = KnowledgeStore(tmp_path / "knowledge.db")
    try:
        backend = KnowledgeBackend(store)

        result = backend.remember_graph(
            entities=[],
            properties=[
                {"entity_ref": "self", "key": "profile.nickname", "value": "Example"},
            ],
        )

        assert result.writes[0].status == "written"
        assert backend.list_items(predicates=["profile.nickname"])[0].value == "Example"
    finally:
        store.close()


def test_backend_graph_rejects_relation_predicate_in_properties(tmp_path):
    store = KnowledgeStore(tmp_path / "knowledge.db")
    try:
        backend = KnowledgeBackend(store)

        result = backend.remember_graph(
            entities=[
                {"ref": "child", "type": "person", "name": "Baby Example"},
                {"ref": "doctor", "type": "person", "name": "Dr. Jordan Example"},
            ],
            properties=[
                {
                    "entity_ref": "child",
                    "key": "healthcare.pediatrician",
                    "predicate_source": "existing",
                    "value": "doctor",
                },
            ],
        )

        assert result.writes[0].status == "needs_clarification"
        assert "set.relations/delete.relations" in result.writes[0].message
        assert (
            backend.list_items(
                predicates=["healthcare.pediatrician"],
                include_sensitive=True,
            )
            == []
        )
    finally:
        store.close()


def test_backend_graph_rejects_property_predicate_in_relations(tmp_path):
    store = KnowledgeStore(tmp_path / "knowledge.db")
    try:
        backend = KnowledgeBackend(store)

        result = backend.remember_graph(
            entities=[
                {"ref": "child", "type": "person", "name": "Baby Example"},
                {"ref": "doctor", "type": "person", "name": "Dr. Jordan Example"},
            ],
            relations=[
                {
                    "subject_ref": "child",
                    "relation_type": "profile.name",
                    "predicate_source": "existing",
                    "object_ref": "doctor",
                },
            ],
        )

        assert result.writes[0].status == "needs_clarification"
        assert "set.properties/delete.properties" in result.writes[0].message
        assert backend.list_items(predicates=["profile.name"]) == []
    finally:
        store.close()


def test_backend_graph_rejects_existing_predicate_marked_declared(tmp_path):
    store = KnowledgeStore(tmp_path / "knowledge.db")
    try:
        backend = KnowledgeBackend(store)

        result = backend.remember_graph(
            entities=[],
            properties=[
                {
                    "entity_ref": "self",
                    "key": "profile.nickname",
                    "predicate_source": "declared",
                    "value": "Example",
                },
            ],
        )

        assert result.writes[0].status == "needs_clarification"
        assert "already exists" in result.writes[0].message
        assert backend.list_items(predicates=["profile.nickname"]) == []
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
                    "description": "A person's house cleaner or cleaning service contact.",
                }
            ],
            entities=[
                {"ref": "person", "type": "person", "name": "Example Person"},
                {"ref": "cleaner", "type": "person", "name": "Jordan Cleaner"},
            ],
            relations=[
                {
                    "subject_ref": "person",
                    "relation_type": "service.cleaner",
                    "predicate_source": "existing",
                    "object_ref": "cleaner",
                },
            ],
        )

        assert result.predicates[0].status == "unused"
        assert result.writes[0].status == "needs_clarification"
        assert "was declared in this graph" in result.writes[0].message
        assert store.get_predicate_record("service.cleaner") is None
        assert (
            backend.list_items(predicates=["service.cleaner"], include_sensitive=True)
            == []
        )
    finally:
        store.close()


def test_backend_graph_does_not_persist_declared_predicate_when_entity_ref_fails(
    tmp_path,
):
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
                    "description": "A person's house cleaner or cleaning service contact.",
                }
            ],
            entities=[
                {"ref": "cleaner", "type": "unknown_type", "name": "Jordan Cleaner"},
            ],
            relations=[
                {
                    "subject_ref": "self",
                    "relation_type": "service.cleaner",
                    "predicate_source": "declared",
                    "object_ref": "cleaner",
                },
            ],
        )

        assert result.predicates[0].status == "unused"
        assert result.entities[0].status == "needs_clarification"
        assert result.writes[0].status == "needs_clarification"
        assert "did not resolve" in result.writes[0].message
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
                    "description": "A person's house cleaner or cleaning service contact.",
                }
            ],
            entities=[
                {"ref": "person", "type": "person", "name": "Example Person"},
                {"ref": "cleaner", "type": "person", "name": "Jordan Cleaner"},
            ],
            relations=[
                {
                    "subject_ref": "person",
                    "relation_type": "service.cleaner",
                    "predicate_source": "declared",
                    "object_ref": "cleaner",
                },
            ],
        )

        assert result.predicates[0].status == "created"
        assert result.writes[0].status == "written"

        person = backend.search_entities(
            query="Example Person", entity_types=["person"]
        )[0]
        cleaner = backend.search_entities(
            query="Jordan Cleaner", entity_types=["person"]
        )[0]
        facts = backend.list_items(
            subject_entity_id=person.entity_id,
            predicates=["service.cleaner"],
            include_sensitive=True,
        )
        assert facts[0].object_entity_id == cleaner.entity_id
    finally:
        store.close()


def test_backend_projects_current_entity_cards(tmp_path):
    store = KnowledgeStore(tmp_path / "knowledge.db")
    try:
        backend = KnowledgeBackend(store)

        result = backend.remember_graph(
            entities=[
                {"ref": "child", "type": "person", "name": "Baby Example"},
                {"ref": "doctor", "type": "person", "name": "Dr. Jordan Example"},
            ],
            properties=[
                {
                    "entity_ref": "child",
                    "key": "profile.gender",
                    "predicate_source": "existing",
                    "value": "male",
                },
            ],
            relations=[
                {
                    "subject_ref": "self",
                    "relation_type": "family.child",
                    "predicate_source": "existing",
                    "object_ref": "child",
                },
                {
                    "subject_ref": "child",
                    "relation_type": "healthcare.pediatrician",
                    "predicate_source": "existing",
                    "object_ref": "doctor",
                },
            ],
        )
        assert [fact.status for fact in result.writes] == [
            "written",
            "written",
            "written",
        ]

        public_cards = backend.list_entity_cards()
        child_public = next(
            card
            for card in public_cards
            if card.entity.canonical_name == "Baby Example"
        )
        assert [(item.key, item.value) for item in child_public.properties] == [
            ("profile.gender", "male")
        ]
        assert {
            relation.relation_type for relation in child_public.outgoing_relations
        } == {"family.parent"}

        sensitive_cards = backend.list_entity_cards(include_sensitive=True)
        child_sensitive = next(
            card
            for card in sensitive_cards
            if card.entity.canonical_name == "Baby Example"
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


def test_backend_search_entity_cards_matches_summary(tmp_path):
    store = KnowledgeStore(tmp_path / "knowledge.db")
    try:
        backend = KnowledgeBackend(store)
        _remember_graph(
            backend,
            entities=[
                {"ref": "child", "type": "person", "name": "Baby Example"},
            ],
            properties=[
                {
                    "entity_ref": "child",
                    "key": "profile.gender",
                    "predicate_source": "existing",
                    "value": "male",
                },
            ],
        )
        child = store.search_entities(text="Baby Example")[0]
        child.summary = "Baby Example has a favorite blue cup."
        store.upsert_entity(child)

        results = backend.search_entity_cards(query="blue cup")

        assert len(results) == 1
        assert results[0].card.entity.canonical_name == "Baby Example"
        assert "entity_summary" in results[0].matched_fields
        assert any("summary" in reason for reason in results[0].match_reasons)
    finally:
        store.close()


def test_backend_search_entity_cards_matches_private_relation_alias_when_allowed(
    tmp_path,
):
    store = KnowledgeStore(tmp_path / "knowledge.db")
    try:
        backend = KnowledgeBackend(store)
        _remember_graph(
            backend,
            entities=[
                {"ref": "child", "type": "person", "name": "Baby Example"},
                {"ref": "doctor", "type": "person", "name": "Dr. Jordan Example"},
            ],
            relations=[
                {
                    "subject_ref": "child",
                    "relation_type": "healthcare.pediatrician",
                    "predicate_source": "existing",
                    "object_ref": "doctor",
                }
            ],
        )

        hidden = backend.search_entity_cards(query="儿医")
        visible = backend.search_entity_cards(query="儿医", include_sensitive=True)

        assert hidden == []
        assert visible[0].card.entity.canonical_name == "Baby Example"
        assert visible[0].matched_predicates == ["healthcare.pediatrician"]
        assert "predicate" in visible[0].matched_fields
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
            properties=[
                {
                    "entity_ref": "child",
                    "key": "profile.gender",
                    "predicate_source": "existing",
                    "value": "male",
                },
            ],
            relations=[
                {
                    "subject_ref": "child",
                    "relation_type": "healthcare.pediatrician",
                    "predicate_source": "existing",
                    "object_ref": "doctor",
                },
            ],
        )
        backend.confirm_write(confirmation_id=result.writes[1].pending_id or "")
        child = backend.search_entities(query="Baby Example", entity_types=["person"])[
            0
        ]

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
            properties=[
                {
                    "entity_ref": "child",
                    "key": "profile.nickname",
                    "predicate_source": "existing",
                    "value": "Baby",
                },
            ],
            relations=[
                {
                    "subject_ref": "self",
                    "relation_type": "family.child",
                    "predicate_source": "existing",
                    "object_ref": "child",
                },
            ],
        )

        result = backend.remember_graph(
            entities=[
                {"ref": "child", "type": "person", "name": "Baby Example"},
            ],
            deletes=[
                {"subject": "child", "predicate": "profile.nickname"},
                {"subject": "self", "predicate": "family.child", "object": "child"},
            ],
        )

        assert [item.status for item in result.deletes] == ["deleted", "deleted"]
        assert result.deletes[1].value == {"deleted": 2}
        child = backend.search_entities(query="Baby Example", entity_types=["person"])[
            0
        ]
        assert (
            backend.list_items(
                subject_entity_id=child.entity_id,
                predicates=["profile.nickname", "family.parent"],
                include_sensitive=True,
            )
            == []
        )
        assert (
            backend.list_items(
                subject="self",
                predicates=["family.child"],
                include_sensitive=True,
            )
            == []
        )
    finally:
        store.close()


def test_backend_declares_learned_entity_type_before_first_entity(tmp_path):
    store = KnowledgeStore(tmp_path / "knowledge.db")
    try:
        backend = KnowledgeBackend(store)
        result = _remember_graph(
            backend,
            entity_types=[
                {
                    "type": "appliance",
                    "description": "A household appliance.",
                    "aliases": ["device"],
                }
            ],
            entities=[{"ref": "washer", "type": "device", "name": "Washer"}],
            properties=[
                {"entity_ref": "washer", "key": "profile.name", "value": "Washer"}
            ],
        )

        assert result.entity_types[0].status == "created"
        assert result.entities[0].entity.entity_type == "appliance"
        assert result.writes[0].status == "written"
        assert backend.resolve_entity_type("device").entity_type == "appliance"
    finally:
        store.close()


def test_backend_does_not_persist_unused_entity_type(tmp_path):
    store = KnowledgeStore(tmp_path / "knowledge.db")
    try:
        backend = KnowledgeBackend(store)
        result = _remember_graph(
            backend,
            entity_types=[
                {"type": "appliance", "description": "A household appliance."}
            ],
        )

        assert result.entity_types[0].status == "unused"
        assert backend.resolve_entity_type("appliance") is None
    finally:
        store.close()


def test_backend_rejects_custom_and_unknown_entity_types(tmp_path):
    store = KnowledgeStore(tmp_path / "knowledge.db")
    try:
        backend = KnowledgeBackend(store)
        result = _remember_graph(
            backend,
            entity_types=[{"type": "custom", "description": "Fallback."}],
            entities=[
                {"ref": "one", "type": "custom", "name": "One"},
                {"ref": "two", "type": "unregistered", "name": "Two"},
            ],
        )

        assert result.entity_types[0].status == "needs_clarification"
        assert [entity.status for entity in result.entities] == [
            "needs_clarification",
            "needs_clarification",
        ]
        assert backend.search_entities(query="One") == []
    finally:
        store.close()


def test_backend_write_endpoints_are_declaration_first(tmp_path):
    store = KnowledgeStore(tmp_path / "knowledge.db")
    try:
        backend = KnowledgeBackend(store)
        declared = _remember_graph(
            backend,
            entities=[{"ref": "car", "type": "vehicle", "name": "Family Car"}],
            properties=[
                {"entity_ref": "car", "key": "profile.name", "value": "Family Car"}
            ],
        )
        entity_id = declared.entities[0].entity.entity_id

        raw_name = _remember_graph(
            backend,
            properties=[
                {
                    "entity_ref": "Family Car",
                    "key": "profile.nickname",
                    "value": "Road Trip Car",
                }
            ],
        )
        by_id = _remember_graph(
            backend,
            properties=[
                {
                    "entity_ref": entity_id,
                    "key": "profile.nickname",
                    "value": "Road Trip Car",
                }
            ],
        )

        assert raw_name.writes[0].status == "needs_clarification"
        assert "entity ids or declared graph refs" in raw_name.writes[0].message
        assert by_id.writes[0].status == "written"
    finally:
        store.close()


def test_backend_predicates_do_not_reject_nominal_entity_types(tmp_path):
    store = KnowledgeStore(tmp_path / "knowledge.db")
    try:
        backend = KnowledgeBackend(store)
        result = _remember_graph(
            backend,
            entities=[{"ref": "person", "type": "person", "name": "Example Person"}],
            properties=[
                {"entity_ref": "person", "key": "address.city", "value": "Example City"}
            ],
        )

        assert result.writes[0].status == "written"
        assert result.writes[0].item.subject_entity_id.isdigit()
        assert backend.list_items(
            subject=result.writes[0].item.subject_entity_id,
            predicates=["address.city"],
        )[0].value == "Example City"

        store._conn.execute(
            "UPDATE knowledge_predicates SET subject_types = ?, object_type = ? "
            "WHERE predicate = ?",
            ('["place"]', "place", "address.city"),
        )
        store._conn.commit()
        ignored_legacy_columns = _remember_graph(
            backend,
            entities=[{"ref": "other", "type": "person", "name": "Other Person"}],
            properties=[
                {"entity_ref": "other", "key": "address.city", "value": "Other City"}
            ],
        )
        assert ignored_legacy_columns.writes[0].status == "written"
    finally:
        store.close()


def test_backend_updates_legacy_custom_entity_by_id(tmp_path):
    store = KnowledgeStore(tmp_path / "knowledge.db")
    try:
        legacy = store.upsert_entity(
            Entity(id="custom:legacy", entity_type="custom", canonical_name="Legacy")
        )
        backend = KnowledgeBackend(store)

        result = _remember_graph(
            backend,
            properties=[
                {
                    "entity_ref": legacy.id,
                    "key": "profile.nickname",
                    "value": "Old Thing",
                }
            ],
        )

        assert result.writes[0].status == "written"
        assert result.writes[0].item.subject_entity_id == "custom:legacy"
    finally:
        store.close()


def test_backend_animal_can_use_residence_relation(tmp_path):
    store = KnowledgeStore(tmp_path / "knowledge.db")
    try:
        backend = KnowledgeBackend(store)
        result = _remember_graph(
            backend,
            entities=[
                {"ref": "pet", "type": "animal", "name": "Mochi"},
                {"ref": "home", "type": "place", "name": "Home"},
            ],
            relations=[
                {
                    "subject_ref": "pet",
                    "relation_type": "residence.place",
                    "object_ref": "home",
                }
            ],
        )

        assert result.writes[0].status == "written"
        assert result.writes[0].item.subject_entity_id.isdigit()
        assert result.writes[0].item.object_entity_id.isdigit()
        assert (
            store.get_entity(result.writes[0].item.subject_entity_id).entity_type
            == "animal"
        )
        assert (
            store.get_entity(result.writes[0].item.object_entity_id).entity_type
            == "place"
        )
    finally:
        store.close()


def test_backend_same_name_wrong_type_still_requires_clarification(tmp_path):
    store = KnowledgeStore(tmp_path / "knowledge.db")
    try:
        backend = KnowledgeBackend(store)
        _remember_graph(
            backend,
            entities=[{"ref": "child", "type": "person", "name": "Mochi"}],
        )
        result = _remember_graph(
            backend,
            entities=[{"ref": "pet", "type": "animal", "name": "Mochi"}],
        )

        assert result.entities[0].status == "needs_clarification"
        assert result.entities[0].candidates[0].entity_type == "person"
        assert backend.search_entities(query="Mochi", entity_types=["animal"]) == []
    finally:
        store.close()


def test_backend_rejects_same_batch_entity_type_alias_conflict(tmp_path):
    store = KnowledgeStore(tmp_path / "knowledge.db")
    try:
        backend = KnowledgeBackend(store)
        result = _remember_graph(
            backend,
            entity_types=[
                {
                    "type": "appliance",
                    "description": "A household appliance.",
                    "aliases": ["device"],
                },
                {"type": "device", "description": "A generic device."},
            ],
        )

        assert result.entity_types[0].status == "unused"
        assert result.entity_types[1].status == "needs_clarification"
        assert "conflicts" in result.entity_types[1].message
    finally:
        store.close()
