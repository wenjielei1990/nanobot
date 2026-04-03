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

    def _get_transcript_path(self, key: str) -> Path:
        safe_key = safe_filename(key.replace(":", "_"))
        return self.transcripts_dir / f"{safe_key}.jsonl"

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

        path = self._get_transcript_path(key)
        file_exists = path.exists()
        with open(path, "a", encoding="utf-8") as f:
            if not file_exists:
                metadata_line = {
                    "_type": "metadata",
                    "key": key,
                }
                f.write(json.dumps(metadata_line, ensure_ascii=False) + "\n")
            for entry in entries:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def read_entries(self, key: str) -> list[dict[str, Any]]:
        """Read archived transcript entries for a session."""
        path = self._get_transcript_path(key)
        if not path.exists():
            return []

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
