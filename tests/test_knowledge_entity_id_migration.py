import json
import sqlite3
from collections.abc import Callable
from pathlib import Path

import pytest
from typer.testing import CliRunner

from nanobot.cli.commands import app
from nanobot.knowledge.backend import KnowledgeBackend
from nanobot.knowledge.models import Entity, KnowledgeItem
from nanobot.knowledge.store import KnowledgeStore
from nanobot.knowledge.temporal import TemporalOverride
from nanobot.knowledge.writer import KnowledgeWriter
from nanobot.maintenance.knowledge_entity_id_migration import (
    migrate_knowledge_entity_ids,
)


def _id_factory(*values: str) -> Callable[[], str]:
    ids = iter(values)
    return lambda: next(ids)


def _seed_legacy_store(db_path: Path) -> None:
    store = KnowledgeStore(db_path)
    try:
        parent = store.upsert_entity(
            Entity(
                id="person:parent",
                entity_type="person",
                canonical_name="Example Parent",
                metadata={"favorite_place_id": "place:home"},
            )
        )
        child = store.upsert_entity(
            Entity(
                id="person:child",
                entity_type="person",
                canonical_name="Example Child",
            )
        )
        home = store.upsert_entity(
            Entity(
                id="place:home",
                entity_type="place",
                canonical_name="Home",
            )
        )
        store.upsert_item(
            KnowledgeItem(
                subject_entity_id=home.id,
                predicate="address.city",
                value="Example City",
            )
        )
        store.upsert_item(
            KnowledgeItem(
                subject_entity_id=parent.id,
                predicate="family.child",
                object_entity_id=child.id,
                value_type="entity_ref",
            )
        )
        store.upsert_temporal_override(
            TemporalOverride(
                id="",
                owner_user_id="default",
                namespace_id="household:default",
                kind="relation",
                subject_entity_id=parent.id,
                predicate="presence.expected_daytime_location",
                slot_key="presence.expected_daytime_location",
                object_entity_id=home.id,
                effective_from="2026-07-12T00:00:00Z",
                effective_to="2026-07-13T00:00:00Z",
                sensitivity="private",
            )
        )
    finally:
        store.close()


def _entity_ids(db_path: Path) -> set[str]:
    with sqlite3.connect(db_path) as conn:
        return {str(row[0]) for row in conn.execute("SELECT id FROM knowledge_entities")}


def test_migration_dry_run_does_not_modify_database(tmp_path: Path) -> None:
    db_path = tmp_path / "knowledge.db"
    _seed_legacy_store(db_path)

    result = migrate_knowledge_entity_ids(
        db_path,
        id_factory=_id_factory(
            "100000000000000001",
            "100000000000000002",
            "100000000000000003",
        ),
    )

    assert result.dry_run is True
    assert result.scanned == 3
    assert result.planned_count == 3
    assert _entity_ids(db_path) == {"person:parent", "person:child", "place:home"}


def test_migration_rewrites_graph_history_and_keeps_legacy_aliases(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "knowledge.db"
    _seed_legacy_store(db_path)

    result = migrate_knowledge_entity_ids(
        db_path,
        apply=True,
        id_factory=_id_factory(
            "100000000000000001",
            "100000000000000002",
            "100000000000000003",
        ),
    )
    mapping = {
        update.old_entity_id: update.new_entity_id
        for update in result.planned_updates
    }

    assert result.dry_run is False
    assert result.migrated == 3
    assert result.backup_path is not None and result.backup_path.exists()
    assert _entity_ids(result.backup_path) == {
        "person:parent",
        "person:child",
        "place:home",
    }
    assert _entity_ids(db_path) == set(mapping.values())

    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        relation = conn.execute(
            "SELECT subject_entity_id, object_entity_id, slot_key "
            "FROM knowledge_relations WHERE relation_type = 'family.child'"
        ).fetchone()
        assert relation["subject_entity_id"] == mapping["person:parent"]
        assert relation["object_entity_id"] == mapping["person:child"]
        assert relation["slot_key"] == f"family.child:{mapping['person:child']}"

        temporal = conn.execute(
            "SELECT subject_entity_id, object_entity_id "
            "FROM knowledge_temporal_overrides"
        ).fetchone()
        assert temporal["subject_entity_id"] == mapping["person:parent"]
        assert temporal["object_entity_id"] == mapping["place:home"]

        aliases = {
            str(row["old_entity_id"]): str(row["entity_id"])
            for row in conn.execute(
                "SELECT old_entity_id, entity_id FROM knowledge_entity_id_aliases"
            )
        }
        assert aliases == mapping

        changes_json = " ".join(
            str(value or "")
            for row in conn.execute(
                "SELECT target_id, before_json, after_json FROM knowledge_changes"
            )
            for value in row
        )
        assert "person:parent" not in changes_json
        assert "person:child" not in changes_json
        assert "place:home" not in changes_json

        metadata = json.loads(
            conn.execute(
                "SELECT metadata FROM knowledge_entities WHERE id = ?",
                (mapping["person:parent"],),
            ).fetchone()[0]
        )
        assert metadata["favorite_place_id"] == mapping["place:home"]

    store = KnowledgeStore(db_path)
    try:
        assert store.get_entity("person:parent").id == mapping["person:parent"]
        updated = store.upsert_entity(
            Entity(
                id="person:parent",
                entity_type="person",
                canonical_name="Example Parent Updated",
            )
        )
        assert updated.id == mapping["person:parent"]
        assert len(store.search_entities(limit=10)) == 3
        write = KnowledgeWriter(store).write_item(
            subject="person:parent",
            key="profile.nickname",
            value="Parent",
        )
        assert write.status == "written"
        assert write.item.subject_entity_id == mapping["person:parent"]
        items = KnowledgeBackend(store).list_items(
            subject_entity_id="person:parent",
            predicates=["profile.nickname"],
        )
        assert items[0].subject_entity_id == mapping["person:parent"]
        scheduled = store.search_temporal_overrides(
            subject_entity_id="person:parent",
            include_sensitive=True,
            mode="all",
        )
        assert scheduled[0].subject_entity_id == mapping["person:parent"]
    finally:
        store.close()

    second = migrate_knowledge_entity_ids(db_path, apply=True, backup=False)
    assert second.planned_count == 0
    assert second.migrated == 0
    assert second.already_canonical == 3


def test_migration_rolls_back_on_invalid_history_json(tmp_path: Path) -> None:
    db_path = tmp_path / "knowledge.db"
    _seed_legacy_store(db_path)
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            "UPDATE knowledge_changes SET after_json = ? WHERE id = "
            "(SELECT id FROM knowledge_changes LIMIT 1)",
            ("{not-json",),
        )

    with pytest.raises(RuntimeError, match="invalid JSON"):
        migrate_knowledge_entity_ids(
            db_path,
            apply=True,
            backup=False,
            id_factory=_id_factory(
                "100000000000000001",
                "100000000000000002",
                "100000000000000003",
            ),
        )

    assert _entity_ids(db_path) == {"person:parent", "person:child", "place:home"}


def test_migration_rejects_non_knowledge_database(tmp_path: Path) -> None:
    db_path = tmp_path / "other.db"
    with sqlite3.connect(db_path) as conn:
        conn.execute("CREATE TABLE unrelated (id TEXT PRIMARY KEY)")

    with pytest.raises(RuntimeError, match="missing required table"):
        migrate_knowledge_entity_ids(db_path)


def test_cli_migration_defaults_to_dry_run(tmp_path: Path) -> None:
    db_path = tmp_path / "knowledge.db"
    config_path = tmp_path / "config.json"
    _seed_legacy_store(db_path)
    config_path.write_text(
        json.dumps(
            {
                "knowledge": {"enabled": True, "dbPath": str(db_path)},
                "agents": {"defaults": {"workspace": str(tmp_path / "workspace")}},
            }
        ),
        encoding="utf-8",
    )

    result = CliRunner().invoke(
        app,
        [
            "knowledge",
            "migrate-entity-ids",
            "--config",
            str(config_path),
            "--json",
        ],
    )

    assert result.exit_code == 0
    assert '"dry_run": true' in result.stdout
    assert '"planned_count": 3' in result.stdout
    assert _entity_ids(db_path) == {"person:parent", "person:child", "place:home"}
