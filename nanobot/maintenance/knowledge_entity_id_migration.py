"""Migrate Knowledge Store entity IDs to opaque decimal strings."""

from __future__ import annotations

import argparse
import json
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from nanobot.config import get_config_path, load_config
from nanobot.knowledge.models import new_entity_id

_REQUIRED_TABLES = {
    "knowledge_entities",
    "knowledge_relations",
    "knowledge_temporal_overrides",
    "knowledge_changes",
}


@dataclass(frozen=True)
class EntityIdUpdate:
    """One planned entity ID rewrite."""

    old_entity_id: str
    new_entity_id: str
    entity_type: str
    canonical_name: str


@dataclass
class EntityIdMigrationResult:
    """Summary of a dry-run or applied migration."""

    db_path: Path
    dry_run: bool
    scanned: int = 0
    already_canonical: int = 0
    planned_updates: list[EntityIdUpdate] = field(default_factory=list)
    migrated: int = 0
    backup_path: Path | None = None

    @property
    def planned_count(self) -> int:
        return len(self.planned_updates)

    def to_dict(self) -> dict[str, Any]:
        return {
            "db_path": str(self.db_path),
            "dry_run": self.dry_run,
            "scanned": self.scanned,
            "already_canonical": self.already_canonical,
            "planned_count": self.planned_count,
            "migrated": self.migrated,
            "backup_path": str(self.backup_path) if self.backup_path else None,
            "planned_updates": [
                {
                    "old_entity_id": update.old_entity_id,
                    "new_entity_id": update.new_entity_id,
                    "entity_type": update.entity_type,
                    "canonical_name": update.canonical_name,
                }
                for update in self.planned_updates
            ],
        }


def _connect(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path, timeout=5.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 5000")
    return conn


def _validate_schema(conn: sqlite3.Connection) -> None:
    rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE type IN ('table', 'view')"
    ).fetchall()
    tables = {str(row["name"]) for row in rows}
    missing = _REQUIRED_TABLES - tables
    if missing:
        raise RuntimeError(
            "knowledge database is missing required table(s): "
            + ", ".join(sorted(missing))
        )


def _is_canonical_entity_id(entity_id: str) -> bool:
    return len(entity_id) == 18 and entity_id.isdigit()


def _plan_migration(
    conn: sqlite3.Connection,
    db_path: Path,
    *,
    id_factory: Callable[[], str],
) -> EntityIdMigrationResult:
    result = EntityIdMigrationResult(db_path=db_path, dry_run=True)
    rows = conn.execute(
        "SELECT id, entity_type, canonical_name FROM knowledge_entities "
        "ORDER BY created_at ASC, id ASC"
    ).fetchall()
    used_ids = {str(row["id"]) for row in rows}

    for row in rows:
        result.scanned += 1
        old_id = str(row["id"])
        if _is_canonical_entity_id(old_id):
            result.already_canonical += 1
            continue
        for _ in range(100):
            candidate = str(id_factory())
            if _is_canonical_entity_id(candidate) and candidate not in used_ids:
                used_ids.add(candidate)
                break
        else:
            raise RuntimeError(f"could not allocate a unique entity id for {old_id!r}")
        result.planned_updates.append(
            EntityIdUpdate(
                old_entity_id=old_id,
                new_entity_id=candidate,
                entity_type=str(row["entity_type"]),
                canonical_name=str(row["canonical_name"] or ""),
            )
        )
    return result


def _backup_db(conn: sqlite3.Connection, db_path: Path) -> Path:
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
    backup_path = db_path.with_name(f"{db_path.name}.bak-{timestamp}")
    with sqlite3.connect(backup_path) as backup_conn:
        conn.backup(backup_conn)
    return backup_path


def _rewrite_slot_key(slot_key: str, mapping: dict[str, str]) -> str:
    for old_id, new_id in mapping.items():
        suffix = f":{old_id}"
        if slot_key.endswith(suffix):
            return f"{slot_key[:-len(old_id)]}{new_id}"
    return slot_key


def _rewrite_json(value: Any, mapping: dict[str, str]) -> Any:
    if isinstance(value, str):
        if value in mapping:
            return mapping[value]
        return _rewrite_slot_key(value, mapping)
    if isinstance(value, list):
        return [_rewrite_json(item, mapping) for item in value]
    if isinstance(value, dict):
        return {key: _rewrite_json(item, mapping) for key, item in value.items()}
    return value


def _rewrite_json_column(
    conn: sqlite3.Connection,
    *,
    table: str,
    id_column: str,
    json_column: str,
    mapping: dict[str, str],
) -> None:
    rows = conn.execute(
        f"SELECT {id_column}, {json_column} FROM {table} "
        f"WHERE {json_column} IS NOT NULL"
    ).fetchall()
    for row in rows:
        raw = row[json_column]
        try:
            value = json.loads(raw)
        except (TypeError, json.JSONDecodeError) as exc:
            raise RuntimeError(
                f"invalid JSON in {table}.{json_column} for {row[id_column]!r}"
            ) from exc
        rewritten = _rewrite_json(value, mapping)
        if rewritten != value:
            conn.execute(
                f"UPDATE {table} SET {json_column} = ? WHERE {id_column} = ?",
                (json.dumps(rewritten, ensure_ascii=False), row[id_column]),
            )


def _rewrite_slot_keys(
    conn: sqlite3.Connection,
    *,
    table: str,
    mapping: dict[str, str],
) -> None:
    rows = conn.execute(f"SELECT id, slot_key FROM {table}").fetchall()
    for row in rows:
        old_slot = str(row["slot_key"])
        new_slot = _rewrite_slot_key(old_slot, mapping)
        if new_slot != old_slot:
            conn.execute(
                f"UPDATE {table} SET slot_key = ? WHERE id = ?",
                (new_slot, row["id"]),
            )


def _validate_references(conn: sqlite3.Connection) -> None:
    checks = (
        (
            "knowledge_relations.subject_entity_id",
            "SELECT COUNT(*) FROM knowledge_relations r LEFT JOIN knowledge_entities e "
            "ON e.id = r.subject_entity_id WHERE e.id IS NULL",
        ),
        (
            "knowledge_relations.object_entity_id",
            "SELECT COUNT(*) FROM knowledge_relations r LEFT JOIN knowledge_entities e "
            "ON e.id = r.object_entity_id WHERE e.id IS NULL",
        ),
        (
            "knowledge_temporal_overrides.subject_entity_id",
            "SELECT COUNT(*) FROM knowledge_temporal_overrides t "
            "LEFT JOIN knowledge_entities e ON e.id = t.subject_entity_id "
            "WHERE e.id IS NULL",
        ),
        (
            "knowledge_temporal_overrides.object_entity_id",
            "SELECT COUNT(*) FROM knowledge_temporal_overrides t "
            "LEFT JOIN knowledge_entities e ON e.id = t.object_entity_id "
            "WHERE t.object_entity_id IS NOT NULL AND e.id IS NULL",
        ),
        (
            "knowledge_entity_id_aliases.entity_id",
            "SELECT COUNT(*) FROM knowledge_entity_id_aliases a "
            "LEFT JOIN knowledge_entities e ON e.id = a.entity_id WHERE e.id IS NULL",
        ),
    )
    failures = []
    for label, sql in checks:
        count = int(conn.execute(sql).fetchone()[0])
        if count:
            failures.append(f"{label}: {count} orphaned reference(s)")
    if failures:
        raise RuntimeError("entity id migration validation failed: " + "; ".join(failures))


def _apply_migration(
    conn: sqlite3.Connection,
    updates: list[EntityIdUpdate],
) -> None:
    mapping = {
        update.old_entity_id: update.new_entity_id for update in updates
    }
    migrated_at = datetime.now(timezone.utc).isoformat()
    conn.execute(
        "CREATE TABLE IF NOT EXISTS knowledge_entity_id_aliases ("
        "old_entity_id TEXT PRIMARY KEY, entity_id TEXT NOT NULL, migrated_at TEXT NOT NULL)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS ix_entity_id_alias_target "
        "ON knowledge_entity_id_aliases(entity_id)"
    )

    for old_id, new_id in mapping.items():
        conn.execute(
            "UPDATE knowledge_entity_id_aliases SET entity_id = ? WHERE entity_id = ?",
            (new_id, old_id),
        )
        conn.execute(
            "UPDATE knowledge_entities SET id = ? WHERE id = ?",
            (new_id, old_id),
        )
        for table in ("knowledge_relations", "knowledge_temporal_overrides"):
            conn.execute(
                f"UPDATE {table} SET subject_entity_id = ? WHERE subject_entity_id = ?",
                (new_id, old_id),
            )
            conn.execute(
                f"UPDATE {table} SET object_entity_id = ? WHERE object_entity_id = ?",
                (new_id, old_id),
            )
        conn.execute(
            "UPDATE knowledge_changes SET target_id = ? WHERE target_id = ?",
            (new_id, old_id),
        )
        conn.execute(
            "INSERT OR REPLACE INTO knowledge_entity_id_aliases "
            "(old_entity_id, entity_id, migrated_at) VALUES (?, ?, ?)",
            (old_id, new_id, migrated_at),
        )

    _rewrite_slot_keys(conn, table="knowledge_relations", mapping=mapping)
    _rewrite_slot_keys(conn, table="knowledge_temporal_overrides", mapping=mapping)
    _rewrite_json_column(
        conn,
        table="knowledge_changes",
        id_column="id",
        json_column="before_json",
        mapping=mapping,
    )
    _rewrite_json_column(
        conn,
        table="knowledge_changes",
        id_column="id",
        json_column="after_json",
        mapping=mapping,
    )
    _rewrite_json_column(
        conn,
        table="knowledge_entities",
        id_column="id",
        json_column="metadata",
        mapping=mapping,
    )
    _rewrite_json_column(
        conn,
        table="knowledge_relations",
        id_column="id",
        json_column="metadata",
        mapping=mapping,
    )
    _validate_references(conn)


def migrate_knowledge_entity_ids(
    db_path: Path,
    *,
    apply: bool = False,
    backup: bool = True,
    id_factory: Callable[[], str] = new_entity_id,
) -> EntityIdMigrationResult:
    """Rewrite noncanonical entity IDs and every known local reference atomically."""
    resolved_db_path = db_path.expanduser().resolve()
    if not resolved_db_path.exists():
        raise FileNotFoundError(f"knowledge database not found: {resolved_db_path}")

    conn = _connect(resolved_db_path)
    try:
        _validate_schema(conn)
        result = _plan_migration(
            conn,
            resolved_db_path,
            id_factory=id_factory,
        )
        result.dry_run = not apply
        if not apply or not result.planned_updates:
            return result

        if backup:
            result.backup_path = _backup_db(conn, resolved_db_path)

        conn.execute("BEGIN IMMEDIATE")
        try:
            _apply_migration(conn, result.planned_updates)
        except Exception:
            conn.rollback()
            raise
        else:
            conn.commit()
        result.migrated = result.planned_count
        return result
    finally:
        conn.close()


def _default_db_path(config_path: Path | None = None) -> Path:
    config = load_config(config_path)
    return Path(config.knowledge.db_path).expanduser()


def _print_result(result: EntityIdMigrationResult, *, verbose: bool) -> None:
    mode = "dry-run" if result.dry_run else "applied"
    print(f"Knowledge entity id migration ({mode})")
    print(f"db: {result.db_path}")
    if result.backup_path:
        print(f"backup: {result.backup_path}")
    print(f"scanned: {result.scanned}")
    print(f"already canonical: {result.already_canonical}")
    print(f"planned updates: {result.planned_count}")
    print(f"migrated: {result.migrated}")
    if verbose and result.planned_updates:
        print("")
        print("updates:")
        for update in result.planned_updates:
            label = update.canonical_name or update.entity_type
            print(
                f"- {update.old_entity_id} -> {update.new_entity_id} "
                f"({update.entity_type}: {label})"
            )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Migrate Knowledge Store entity IDs to opaque decimal strings."
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=get_config_path(),
        help="Path to nanobot config.json.",
    )
    parser.add_argument(
        "--db",
        type=Path,
        default=None,
        help="Knowledge SQLite path. Defaults to config.knowledge.dbPath.",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Apply the migration. Without this flag, only prints a dry run.",
    )
    parser.add_argument(
        "--no-backup",
        action="store_true",
        help="Do not create a SQLite backup before applying.",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="Print every planned entity ID rewrite.",
    )
    args = parser.parse_args(argv)

    db_path = args.db or _default_db_path(args.config)
    result = migrate_knowledge_entity_ids(
        db_path,
        apply=args.apply,
        backup=not args.no_backup,
    )
    _print_result(result, verbose=args.verbose)
    if result.dry_run and result.planned_count:
        print("")
        print("Stop nanobot, then re-run with --apply to update the database.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
