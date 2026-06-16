"""JSONL-backed transcript archive store."""

from __future__ import annotations

import json
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from nanobot.core.runtime_messages import MessageNormalizer, RuntimeMessage
from nanobot.utils.helpers import ensure_dir, safe_filename


class JsonlTranscriptStore:
    """Append-only transcript storage for full session history."""

    def __init__(self, workspace: Path):
        """Create a transcript store rooted under the workspace transcript directory."""
        self.workspace = workspace
        self.transcripts_dir = ensure_dir(self.workspace / "transcripts")

    def _get_session_dir(self, key: str) -> Path:
        """Return the per-session directory used to store daily transcript shards."""
        safe_key = safe_filename(key.replace(":", "_"))
        return self.transcripts_dir / safe_key

    def _get_shard_path(self, key: str, day: str) -> Path:
        """Return the daily shard path for a session and UTC calendar day."""
        return self._get_session_dir(key) / f"{day}.jsonl"

    def _get_shard_paths(self, key: str) -> list[Path]:
        """List all shard files for a session in ascending day order."""
        session_dir = self._get_session_dir(key)
        return sorted(path for path in session_dir.glob("*.jsonl") if path.is_file())

    @staticmethod
    def _read_shard_metadata(path: Path) -> dict[str, Any]:
        """Read the first metadata row from a shard file, if present."""
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                data = json.loads(line)
                if data.get("_type") == "metadata":
                    return data
                break
        return {}

    @staticmethod
    def _local_timezone():
        """Return the current local timezone for interpreting naive legacy timestamps."""
        return datetime.now().astimezone().tzinfo or timezone.utc

    @classmethod
    def _normalize_timestamp_to_utc(cls, timestamp: Any) -> str:
        """Normalize an arbitrary timestamp input into a UTC-aware ISO string."""
        if isinstance(timestamp, datetime):
            dt = timestamp
        elif isinstance(timestamp, str):
            normalized = timestamp.replace("Z", "+00:00")
            try:
                dt = datetime.fromisoformat(normalized)
            except ValueError:
                return datetime.now(timezone.utc).isoformat()
        else:
            return datetime.now(timezone.utc).isoformat()

        if dt.tzinfo is None or dt.utcoffset() is None:
            dt = dt.replace(tzinfo=cls._local_timezone())
        return dt.astimezone(timezone.utc).isoformat()

    @classmethod
    def _normalize_entry_for_transcript(cls, entry: dict[str, Any]) -> dict[str, Any]:
        """Copy an entry and rewrite its canonical transcript timestamp into UTC."""
        normalized = dict(entry)
        normalized["timestamp"] = cls._normalize_timestamp_to_utc(
            normalized.get("timestamp")
        )
        return normalized

    @classmethod
    def _resolve_entry_day(cls, entry: dict[str, Any]) -> str:
        """Resolve the UTC shard day for a transcript entry."""
        timestamp = cls._normalize_timestamp_to_utc(entry.get("timestamp"))
        return datetime.fromisoformat(timestamp).date().isoformat()

    @staticmethod
    def _read_entries_from_path(path: Path) -> list[dict[str, Any]]:
        """Read one shard file and return only transcript entries, skipping metadata rows."""
        entries: list[dict[str, Any]] = []
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                data = json.loads(line)
                if data.get("_type") == "metadata":
                    continue
                entries.append(data)
        return entries

    def _append_entries_to_shard(
        self, key: str, day: str, entries: list[dict[str, Any]]
    ) -> None:
        """Append already-normalized entries into one daily shard, creating it if needed."""
        if not entries:
            return

        ensure_dir(self._get_session_dir(key))
        path = self._get_shard_path(key, day)
        file_exists = path.exists()
        with open(path, "a", encoding="utf-8") as f:
            if not file_exists:
                metadata_line = {
                    "_type": "metadata",
                    "key": key,
                    "day": day,
                }
                f.write(json.dumps(metadata_line, ensure_ascii=False) + "\n")
            for entry in entries:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def append_user_message(
        self,
        key: str,
        *,
        message_id: str,
        content: str,
        media: list[str],
        timestamp: Any,
    ) -> None:
        """Append an accepted raw user message using transcript-safe content blocks."""
        entry_content: str | list[dict[str, Any]] = content
        if media:
            content_blocks: list[dict[str, Any]] = []
            if content:
                content_blocks.append({"type": "text", "text": content})
            content_blocks.extend(
                {"type": "image_url", "image_url": {"url": item}} for item in media
            )
            entry_content = content_blocks

        entry = {
            "role": "user",
            "message_id": message_id,
            "content": entry_content,
            "timestamp": timestamp.isoformat()
            if isinstance(timestamp, datetime)
            else str(timestamp),
        }
        self.append_entries(key, [entry])

    def append_runtime_messages(
        self,
        key: str,
        messages: list[RuntimeMessage],
        *,
        skip: int,
    ) -> None:
        """Append exact transcript entries converted from runtime messages after `skip`."""
        entries = [
            dict(entry) for entry in MessageNormalizer.to_message_dicts(messages[skip:])
        ]
        self.append_entries(key, entries)

    def append_entries(self, key: str, entries: list[dict[str, Any]]) -> None:
        """Append exact transcript entries, normalizing timestamps and sharding by UTC day."""
        if not entries:
            return

        grouped_entries: dict[str, list[dict[str, Any]]] = {}
        for entry in entries:
            normalized_entry = self._normalize_entry_for_transcript(entry)
            day = self._resolve_entry_day(normalized_entry)
            grouped_entries.setdefault(day, []).append(normalized_entry)

        for day in sorted(grouped_entries):
            self._append_entries_to_shard(key, day, grouped_entries[day])

    def read_entries(self, key: str) -> list[dict[str, Any]]:
        """Read the full transcript for a session by stitching all daily shards together."""
        entries: list[dict[str, Any]] = []
        for path in self._get_shard_paths(key):
            entries.extend(self._read_entries_from_path(path))
        return entries

    def read_recent_entries(
        self, key: str, *, target_count: int
    ) -> list[dict[str, Any]]:
        """Read the newest transcript entries by scanning shards from most recent to oldest."""
        if target_count <= 0:
            return []

        collected: list[dict[str, Any]] = []
        for path in reversed(self._get_shard_paths(key)):
            shard_entries = self._read_entries_from_path(path)
            if shard_entries:
                collected = shard_entries + collected
                if len(collected) >= target_count:
                    return collected[-target_count:]

        return collected[-target_count:]

    def list_session_keys(self) -> list[str]:
        """List session keys that currently have transcript shards on disk."""
        keys: list[str] = []
        for session_dir in sorted(self.transcripts_dir.iterdir()):
            if not session_dir.is_dir():
                continue
            shard_paths = sorted(
                path for path in session_dir.glob("*.jsonl") if path.is_file()
            )
            if not shard_paths:
                continue
            metadata = self._read_shard_metadata(shard_paths[0])
            key = metadata.get("key")
            if isinstance(key, str) and key:
                keys.append(key)
        return keys

    def delete_session(self, key: str) -> bool:
        """Delete all transcript shards for one session."""
        session_dir = self._get_session_dir(key)
        if not session_dir.exists():
            return False
        shutil.rmtree(session_dir)
        return True
