"""Migrate legacy memstore memory_items.session_id values to UUID sessions."""

from __future__ import annotations

import argparse
import shutil
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from nanobot.config import get_config_path, load_config


@dataclass(frozen=True)
class MemorySessionIdUpdate:
    """One planned memory_items.session_id rewrite."""

    memory_id: str
    old_session_id: str
    new_session_id: str
    reason: str


@dataclass
class MemorySessionIdMigrationResult:
    """Summary of a dry-run or applied migration."""

    db_path: Path
    dry_run: bool
    scanned: int = 0
    already_canonical: int = 0
    skipped_null_session: int = 0
    skipped_no_target: int = 0
    skipped_ambiguous_name: int = 0
    planned_updates: list[MemorySessionIdUpdate] = field(default_factory=list)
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
            "skipped_null_session": self.skipped_null_session,
            "skipped_no_target": self.skipped_no_target,
            "skipped_ambiguous_name": self.skipped_ambiguous_name,
            "planned_count": self.planned_count,
            "migrated": self.migrated,
            "backup_path": str(self.backup_path) if self.backup_path else None,
            "planned_updates": [
                {
                    "memory_id": update.memory_id,
                    "old_session_id": update.old_session_id,
                    "new_session_id": update.new_session_id,
                    "reason": update.reason,
                }
                for update in self.planned_updates
            ],
        }


def _connect(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    return conn


def _load_schema_tables(conn: sqlite3.Connection) -> set[str]:
    rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE type IN ('table', 'view')"
    ).fetchall()
    return {str(row["name"]) for row in rows}


def _validate_schema(conn: sqlite3.Connection) -> None:
    tables = _load_schema_tables(conn)
    missing = {"memory_items", "source_items", "sessions"} - tables
    if missing:
        raise RuntimeError(
            "memstore database is missing required table(s): "
            + ", ".join(sorted(missing))
        )


def _session_name_matches(
    conn: sqlite3.Connection,
    *,
    user_id: str,
    session_name: str,
) -> list[str]:
    rows = conn.execute(
        """
        SELECT session_id
        FROM sessions
        WHERE user_id = ? AND name = ?
        ORDER BY created_at DESC
        """,
        (user_id, session_name),
    ).fetchall()
    return [str(row["session_id"]) for row in rows if row["session_id"]]


def _plan_migration(conn: sqlite3.Connection, db_path: Path) -> MemorySessionIdMigrationResult:
    result = MemorySessionIdMigrationResult(db_path=db_path, dry_run=True)
    rows = conn.execute(
        """
        SELECT
            mi.id AS memory_id,
            mi.user_id AS user_id,
            mi.session_id AS old_session_id,
            mi.source_item_id AS source_item_id,
            si.session_id AS source_session_id
        FROM memory_items mi
        LEFT JOIN source_items si
          ON si.id = mi.source_item_id AND si.user_id = mi.user_id
        ORDER BY mi.created_at ASC, mi.id ASC
        """
    ).fetchall()

    for row in rows:
        result.scanned += 1
        memory_id = str(row["memory_id"])
        user_id = str(row["user_id"])
        old_session_id = row["old_session_id"]
        source_session_id = row["source_session_id"]

        if old_session_id is None or not str(old_session_id).strip():
            result.skipped_null_session += 1
            continue

        old_session_id = str(old_session_id)
        if source_session_id:
            source_session_id = str(source_session_id)
            if old_session_id == source_session_id:
                result.already_canonical += 1
                continue
            result.planned_updates.append(
                MemorySessionIdUpdate(
                    memory_id=memory_id,
                    old_session_id=old_session_id,
                    new_session_id=source_session_id,
                    reason="source_item_session_id",
                )
            )
            continue

        name_matches = _session_name_matches(
            conn,
            user_id=user_id,
            session_name=old_session_id,
        )
        if len(name_matches) == 1:
            new_session_id = name_matches[0]
            if old_session_id == new_session_id:
                result.already_canonical += 1
                continue
            result.planned_updates.append(
                MemorySessionIdUpdate(
                    memory_id=memory_id,
                    old_session_id=old_session_id,
                    new_session_id=new_session_id,
                    reason="session_name_match",
                )
            )
        elif len(name_matches) > 1:
            result.skipped_ambiguous_name += 1
        else:
            result.skipped_no_target += 1

    return result


def _backup_db(db_path: Path) -> Path:
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    backup_path = db_path.with_name(f"{db_path.name}.bak-{timestamp}")
    shutil.copy2(db_path, backup_path)
    return backup_path


def migrate_memory_session_ids(
    db_path: Path,
    *,
    apply: bool = False,
    backup: bool = True,
) -> MemorySessionIdMigrationResult:
    """Rewrite legacy memory item session ids to canonical memstore UUIDs.

    The migration is intentionally conservative:
    - If a memory item has a source_item_id, source_items.session_id wins.
    - Otherwise, exactly one sessions.name match may be used.
    - Ambiguous or orphaned rows are skipped and reported.
    """
    resolved_db_path = db_path.expanduser().resolve()
    if not resolved_db_path.exists():
        raise FileNotFoundError(f"memstore database not found: {resolved_db_path}")

    with _connect(resolved_db_path) as conn:
        _validate_schema(conn)
        result = _plan_migration(conn, resolved_db_path)
        result.dry_run = not apply

        if not apply or not result.planned_updates:
            return result

        if backup:
            result.backup_path = _backup_db(resolved_db_path)

        with conn:
            for update in result.planned_updates:
                conn.execute(
                    "UPDATE memory_items SET session_id = ? WHERE id = ?",
                    (update.new_session_id, update.memory_id),
                )
        result.migrated = result.planned_count
        return result


def _default_db_path(config_path: Path | None = None) -> Path:
    config = load_config(config_path)
    return Path(config.memstore.db_path).expanduser()


def _print_result(result: MemorySessionIdMigrationResult, *, verbose: bool) -> None:
    mode = "dry-run" if result.dry_run else "applied"
    print(f"Memory session id migration ({mode})")
    print(f"db: {result.db_path}")
    if result.backup_path:
        print(f"backup: {result.backup_path}")
    print(f"scanned: {result.scanned}")
    print(f"already canonical: {result.already_canonical}")
    print(f"planned updates: {result.planned_count}")
    print(f"migrated: {result.migrated}")
    print(f"skipped null session: {result.skipped_null_session}")
    print(f"skipped no target: {result.skipped_no_target}")
    print(f"skipped ambiguous name: {result.skipped_ambiguous_name}")
    if verbose and result.planned_updates:
        print("")
        print("updates:")
        for update in result.planned_updates:
            print(
                f"- {update.memory_id}: {update.old_session_id} -> "
                f"{update.new_session_id} ({update.reason})"
            )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Migrate legacy memstore memory_items.session_id values from "
            "human session keys to canonical UUID session ids."
        )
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
        help="Path to memstore SQLite database. Defaults to config.memstore.dbPath.",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Apply the migration. Without this flag, only prints a dry run.",
    )
    parser.add_argument(
        "--no-backup",
        action="store_true",
        help="Do not create a .bak-* copy before applying.",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="Print every planned row update.",
    )
    args = parser.parse_args(argv)

    db_path = args.db or _default_db_path(args.config)
    result = migrate_memory_session_ids(
        db_path,
        apply=args.apply,
        backup=not args.no_backup,
    )
    _print_result(result, verbose=args.verbose)
    if result.dry_run and result.planned_count:
        print("")
        print("Re-run with --apply to update the database.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
