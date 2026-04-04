"""JSONL-backed transcript archive store."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

from nanobot.core.runtime_messages import MessageNormalizer, RuntimeMessage
from nanobot.utils.helpers import ensure_dir, safe_filename


class JsonlTranscriptStore:
    """Append-only transcript storage for full session history."""

    def __init__(self, workspace: Path):
        self.workspace = workspace
        self.transcripts_dir = ensure_dir(self.workspace / "transcripts")

    def _get_session_dir(self, key: str) -> Path:
        safe_key = safe_filename(key.replace(":", "_"))
        return self.transcripts_dir / safe_key

    def _get_shard_path(self, key: str, day: str) -> Path:
        return self._get_session_dir(key) / f"{day}.jsonl"

    def _get_shard_paths(self, key: str) -> list[Path]:
        session_dir = self._get_session_dir(key)
        return sorted(path for path in session_dir.glob("*.jsonl") if path.is_file())

    @staticmethod
    def _resolve_entry_day(entry: dict[str, Any]) -> str:
        timestamp = entry.get("timestamp")
        if isinstance(timestamp, datetime):
            return timestamp.date().isoformat()
        if isinstance(timestamp, str):
            normalized = timestamp.replace("Z", "+00:00")
            try:
                return datetime.fromisoformat(normalized).date().isoformat()
            except ValueError:
                if len(timestamp) >= 10 and timestamp[4] == "-" and timestamp[7] == "-":
                    return timestamp[:10]
        return datetime.now().date().isoformat()

    @staticmethod
    def _read_entries_from_path(path: Path) -> list[dict[str, Any]]:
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

    def _append_entries_to_shard(self, key: str, day: str, entries: list[dict[str, Any]]) -> None:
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
        """Append an accepted raw user message to the transcript."""
        entry_content: str | list[dict[str, Any]] = content
        if media:
            content_blocks: list[dict[str, Any]] = []
            if content:
                content_blocks.append({"type": "text", "text": content})
            content_blocks.extend(
                {"type": "image_url", "image_url": {"url": item}}
                for item in media
            )
            entry_content = content_blocks

        entry = {
            "role": "user",
            "message_id": message_id,
            "content": entry_content,
            "timestamp": timestamp.isoformat() if isinstance(timestamp, datetime) else str(timestamp),
        }
        self.append_entries(key, [entry])

    def append_runtime_messages(
        self,
        key: str,
        messages: list[RuntimeMessage],
        *,
        skip: int,
    ) -> None:
        """Append exact transcript entries from runtime messages."""
        entries = [dict(entry) for entry in MessageNormalizer.to_message_dicts(messages[skip:])]
        self.append_entries(key, entries)

    def append_entries(self, key: str, entries: list[dict[str, Any]]) -> None:
        """Append exact transcript entries for a session."""
        if not entries:
            return

        grouped_entries: dict[str, list[dict[str, Any]]] = {}
        for entry in entries:
            day = self._resolve_entry_day(entry)
            grouped_entries.setdefault(day, []).append(entry)

        for day in sorted(grouped_entries):
            self._append_entries_to_shard(key, day, grouped_entries[day])

    def read_entries(self, key: str) -> list[dict[str, Any]]:
        """Read archived transcript entries for a session."""
        entries: list[dict[str, Any]] = []
        for path in self._get_shard_paths(key):
            entries.extend(self._read_entries_from_path(path))
        return entries

    def read_recent_entries(self, key: str, *, target_count: int) -> list[dict[str, Any]]:
        """Read the most recent transcript entries without scanning all shards eagerly."""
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
