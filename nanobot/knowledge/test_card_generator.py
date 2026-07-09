"""Tests for deterministic entity description/summary generation."""

from __future__ import annotations

from nanobot.knowledge.backend import KnowledgeBackend
from nanobot.knowledge.card_generator import EntityCardGenerator
from nanobot.knowledge.models import Entity
from nanobot.knowledge.store import KnowledgeStore


def test_generator_writes_public_summary_without_private_values(tmp_path):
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
                }
            ],
            properties=[
                {"entity_ref": "child", "key": "profile.name", "value": "Baby Example"},
                {"entity_ref": "child", "key": "profile.gender", "value": "male"},
                {
                    "entity_ref": "child",
                    "key": "profile.birth_date",
                    "value": "2024-11-20",
                },
            ],
            relations=[
                {
                    "subject_ref": "self",
                    "relation_type": "family.child",
                    "object_ref": "child",
                }
            ],
        )
        child_id = result.entities[0].entity.entity_id

        generated = EntityCardGenerator(store).refresh_all(write=True)
        child_result = next(item for item in generated if item.entity_id == child_id)
        child = store.get_entity(child_id)

        assert child_result.changed
        assert child_result.written
        assert child.description == "Baby Example, child of self."
        assert "Baby Example is a child of self." in child.summary
        assert "Also known as Baby." in child.summary
        assert "gender: male" in child.summary
        assert "name:" not in child.summary
        assert "nickname:" not in child.summary
        assert "2024-11-20" not in child.summary
        assert child.metadata["description_source"] == "generated"
        assert child.metadata["summary_source"] == "deterministic:v1"
        assert child.summary_updated_at
    finally:
        store.close()


def test_generator_dry_run_does_not_write(tmp_path):
    store = KnowledgeStore(tmp_path / "knowledge.db")
    try:
        entity = store.upsert_entity(
            Entity(id="", entity_type="place", canonical_name="Home")
        )
        result = EntityCardGenerator(store).refresh_all(
            entity_id=entity.id,
            write=False,
        )

        assert len(result) == 1
        assert result[0].summary_after == "Home is a place."
        assert store.get_entity(entity.id).summary == ""
    finally:
        store.close()


def test_generator_preserves_provided_description(tmp_path):
    store = KnowledgeStore(tmp_path / "knowledge.db")
    try:
        entity = store.upsert_entity(
            Entity(
                id="person:p1",
                entity_type="person",
                canonical_name="Example Person",
                description="Provided short label.",
            )
        )

        EntityCardGenerator(store).refresh_all(entity_id=entity.id, write=True)
        updated = store.get_entity(entity.id)
        assert updated.description == "Provided short label."
        assert updated.metadata["description_source"] == "provided"
        assert updated.summary == "Example Person is a person."
    finally:
        store.close()
