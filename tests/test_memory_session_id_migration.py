import sqlite3
from pathlib import Path

from memstore.store import MemStore
from memstore.types import MemoryItem, Session, SourceItem, SourceType

from nanobot.maintenance.memory_session_id_migration import (
    migrate_memory_session_ids,
)


def _close_store(store: MemStore) -> None:
    conn = getattr(store, "_conn", None)
    if conn is not None:
        conn.close()


def _memory_session_ids(db_path: Path) -> dict[str, str | None]:
    with sqlite3.connect(db_path) as conn:
        rows = conn.execute("SELECT text, session_id FROM memory_items").fetchall()
    return {str(text): session_id for text, session_id in rows}


def test_migration_rewrites_legacy_session_key_from_source_item(tmp_path: Path) -> None:
    db_path = tmp_path / "memory.db"
    store = MemStore(db_path)
    session = store.create_session(Session(user_id="local", name="session-a"))
    source = store.append_source_item(
        SourceItem(
            user_id="local",
            session_id=session.session_id,
            source_type=SourceType.CHAT_TURN,
            content=[{"role": "user", "content": "hello"}],
        )
    )
    store.add_memory_items(
        items=[
            MemoryItem(
                user_id="local",
                session_id="session-a",
                source_item_id=source.id,
                memory_level="L2",
                memory_kind="conversation",
                text="legacy memory",
            )
        ]
    )
    _close_store(store)

    dry_run = migrate_memory_session_ids(db_path)
    assert dry_run.dry_run is True
    assert dry_run.planned_count == 1
    assert dry_run.planned_updates[0].reason == "source_item_session_id"
    assert _memory_session_ids(db_path)["legacy memory"] == "session-a"

    result = migrate_memory_session_ids(db_path, apply=True)

    assert result.dry_run is False
    assert result.migrated == 1
    assert result.backup_path is not None
    assert result.backup_path.exists()
    assert _memory_session_ids(db_path)["legacy memory"] == session.session_id


def test_migration_uses_session_name_when_source_item_missing(tmp_path: Path) -> None:
    db_path = tmp_path / "memory.db"
    store = MemStore(db_path)
    session = store.create_session(Session(user_id="local", name="session-a"))
    source = store.append_source_item(
        SourceItem(
            user_id="local",
            session_id=None,
            source_type=SourceType.CHAT_TURN,
            content=[{"role": "user", "content": "hello"}],
        )
    )
    store.add_memory_items(
        items=[
            MemoryItem(
                user_id="local",
                session_id="session-a",
                source_item_id=source.id,
                memory_level="L2",
                memory_kind="conversation",
                text="orphan legacy memory",
            )
        ]
    )
    _close_store(store)

    result = migrate_memory_session_ids(db_path, apply=True, backup=False)

    assert result.migrated == 1
    assert result.planned_updates[0].reason == "session_name_match"
    assert _memory_session_ids(db_path)["orphan legacy memory"] == session.session_id


def test_migration_skips_ambiguous_session_names(tmp_path: Path) -> None:
    db_path = tmp_path / "memory.db"
    store = MemStore(db_path)
    store.create_session(Session(user_id="local", name="session-a"))
    store.create_session(Session(user_id="local", name="session-a"))
    source = store.append_source_item(
        SourceItem(
            user_id="local",
            session_id=None,
            source_type=SourceType.CHAT_TURN,
            content=[{"role": "user", "content": "hello"}],
        )
    )
    store.add_memory_items(
        items=[
            MemoryItem(
                user_id="local",
                session_id="session-a",
                source_item_id=source.id,
                memory_level="L2",
                memory_kind="conversation",
                text="ambiguous memory",
            )
        ]
    )
    _close_store(store)

    result = migrate_memory_session_ids(db_path, apply=True, backup=False)

    assert result.migrated == 0
    assert result.skipped_ambiguous_name == 1
    assert _memory_session_ids(db_path)["ambiguous memory"] == "session-a"


def test_migration_keeps_canonical_uuid_rows(tmp_path: Path) -> None:
    db_path = tmp_path / "memory.db"
    store = MemStore(db_path)
    session = store.create_session(Session(user_id="local", name="session-a"))
    source = store.append_source_item(
        SourceItem(
            user_id="local",
            session_id=session.session_id,
            source_type=SourceType.CHAT_TURN,
            content=[{"role": "user", "content": "hello"}],
        )
    )
    store.add_memory_items(
        items=[
            MemoryItem(
                user_id="local",
                session_id=session.session_id,
                source_item_id=source.id,
                memory_level="L2",
                memory_kind="conversation",
                text="canonical memory",
            )
        ]
    )
    _close_store(store)

    result = migrate_memory_session_ids(db_path, apply=True, backup=False)

    assert result.migrated == 0
    assert result.already_canonical == 1
    assert _memory_session_ids(db_path)["canonical memory"] == session.session_id
