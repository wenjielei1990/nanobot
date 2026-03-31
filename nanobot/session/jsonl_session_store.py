"""JSONL-backed session store implementation."""

import json
import shutil
from datetime import datetime
from pathlib import Path

from loguru import logger

from nanobot.core.contracts import ConsolidationState
from nanobot.session.session import Session
from nanobot.utils.helpers import ensure_dir, safe_filename


class JsonlSessionStore:
    """
    Default JSONL-backed session store.

    Sessions are stored as JSONL files in the sessions directory.
    """

    def __init__(self, workspace: Path):
        self.workspace = workspace
        self.sessions_dir = ensure_dir(self.workspace / "sessions")
        self.legacy_sessions_dir = Path.home() / ".nanobot" / "sessions"
        self._cache: dict[str, Session] = {}

    def _get_session_path(self, key: str) -> Path:
        """Get the file path for a session."""
        safe_key = safe_filename(key.replace(":", "_"))
        return self.sessions_dir / f"{safe_key}.jsonl"

    def _get_legacy_session_path(self, key: str) -> Path:
        """Legacy global session path (~/.nanobot/sessions/)."""
        safe_key = safe_filename(key.replace(":", "_"))
        return self.legacy_sessions_dir / f"{safe_key}.jsonl"

    def get_or_create(self, key: str) -> Session:
        """
        Get an existing session or create a new one.

        Args:
            key: Session key (usually channel:chat_id).

        Returns:
            The session.
        """
        if key in self._cache:
            return self._cache[key]

        session = self._load(key)
        if session is None:
            session = Session(key=key)

        self._cache[key] = session
        return session

    def get_key(self, session: Session) -> str:
        """Return the canonical key for a session handle."""
        return session.key

    def get_history(self, session: Session, *, max_messages: int = 500) -> list[dict[str, object]]:
        """Return session history through the session-store interface."""
        return session.get_history(max_messages=max_messages)

    def get_unconsolidated_count(self, session: Session) -> int:
        """Return the number of messages not yet consolidated into external memory."""
        return len(session.messages) - session.last_consolidated

    def snapshot_unconsolidated(self, session: Session) -> Session:
        """Clone the unconsolidated slice of a session for archival/consolidation work."""
        snapshot = Session(key=session.key)
        snapshot.messages = list(session.messages[session.last_consolidated :])
        return snapshot

    def build_consolidation_state(
        self,
        session: Session,
        *,
        archive_all: bool = False,
    ) -> ConsolidationState:
        """Build a minimal consolidation payload for memory backends."""
        if archive_all:
            return ConsolidationState(
                key=session.key,
                messages=list(session.messages[session.last_consolidated :]),
                last_consolidated=0,
            )
        return ConsolidationState(
            key=session.key,
            messages=list(session.messages),
            last_consolidated=session.last_consolidated,
        )

    def apply_consolidation_result(
        self,
        session: Session,
        consolidation_state: ConsolidationState,
        *,
        archive_all: bool = False,
    ) -> None:
        """Apply consolidation cursor changes back onto the session handle."""
        if not archive_all:
            session.last_consolidated = consolidation_state.last_consolidated

    def append_entries(self, session: Session, entries: list[dict[str, object]]) -> None:
        """Append normalized session entries through the session-store interface."""
        session.messages.extend(entries)
        session.updated_at = datetime.now()

    def persist_turn_messages(
        self,
        session: Session,
        messages: list[dict[str, object]],
        *,
        skip: int,
        runtime_context_tag: str,
        tool_result_max_chars: int,
    ) -> None:
        """Normalize and append new-turn messages through the store interface."""
        new_entries: list[dict[str, object]] = []
        for message in messages[skip:]:
            entry = dict(message)
            role, content = entry.get("role"), entry.get("content")
            if role == "assistant" and not content and not entry.get("tool_calls"):
                continue
            if role == "tool" and isinstance(content, str) and len(content) > tool_result_max_chars:
                entry["content"] = content[:tool_result_max_chars] + "\n... (truncated)"
            elif role == "user":
                if isinstance(content, str) and content.startswith(runtime_context_tag):
                    parts = content.split("\n\n", 1)
                    if len(parts) > 1 and parts[1].strip():
                        entry["content"] = parts[1]
                    else:
                        continue
                if isinstance(content, list):
                    filtered = []
                    for item in content:
                        if (
                            item.get("type") == "text"
                            and isinstance(item.get("text"), str)
                            and item["text"].startswith(runtime_context_tag)
                        ):
                            continue
                        if item.get("type") == "image_url" and item.get("image_url", {}).get(
                            "url", ""
                        ).startswith("data:image/"):
                            filtered.append({"type": "text", "text": "[image]"})
                        else:
                            filtered.append(item)
                    if not filtered:
                        continue
                    entry["content"] = filtered
            entry.setdefault("timestamp", datetime.now().isoformat())
            new_entries.append(entry)

        if new_entries:
            self.append_entries(session, new_entries)

    def _load(self, key: str) -> Session | None:
        """Load a session from disk."""
        path = self._get_session_path(key)
        if not path.exists():
            legacy_path = self._get_legacy_session_path(key)
            if legacy_path.exists():
                try:
                    shutil.move(str(legacy_path), str(path))
                    logger.info("Migrated session {} from legacy path", key)
                except Exception:
                    logger.exception("Failed to migrate session {}", key)

        if not path.exists():
            return None

        try:
            messages = []
            metadata = {}
            created_at = None
            last_consolidated = 0

            with open(path, encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue

                    data = json.loads(line)

                    if data.get("_type") == "metadata":
                        metadata = data.get("metadata", {})
                        created_at = (
                            datetime.fromisoformat(data["created_at"])
                            if data.get("created_at")
                            else None
                        )
                        last_consolidated = data.get("last_consolidated", 0)
                    else:
                        messages.append(data)

            return Session(
                key=key,
                messages=messages,
                created_at=created_at or datetime.now(),
                metadata=metadata,
                last_consolidated=last_consolidated,
            )
        except Exception as e:
            logger.warning("Failed to load session {}: {}", key, e)
            return None

    def save(self, session: Session) -> None:
        """Save a session to disk."""
        path = self._get_session_path(session.key)

        with open(path, "w", encoding="utf-8") as f:
            metadata_line = {
                "_type": "metadata",
                "key": session.key,
                "created_at": session.created_at.isoformat(),
                "updated_at": session.updated_at.isoformat(),
                "metadata": session.metadata,
                "last_consolidated": session.last_consolidated,
            }
            f.write(json.dumps(metadata_line, ensure_ascii=False) + "\n")
            for msg in session.messages:
                f.write(json.dumps(msg, ensure_ascii=False) + "\n")

        self._cache[session.key] = session

    def clear(self, session: Session) -> None:
        """Clear a session through the session-store interface."""
        session.clear()

    def invalidate(self, key: str) -> None:
        """Remove a session from the in-memory cache."""
        self._cache.pop(key, None)

    def reset(self, session: Session) -> None:
        """Reset, persist, and invalidate a session through the store interface."""
        key = session.key
        session.clear()
        self.save(session)
        self.invalidate(key)

    def list_sessions(self) -> list[dict[str, object]]:
        """
        List all sessions.

        Returns:
            List of session info dicts.
        """
        sessions = []

        for path in self.sessions_dir.glob("*.jsonl"):
            try:
                with open(path, encoding="utf-8") as f:
                    first_line = f.readline().strip()
                    if first_line:
                        data = json.loads(first_line)
                        if data.get("_type") == "metadata":
                            key = data.get("key") or path.stem.replace("_", ":", 1)
                            sessions.append(
                                {
                                    "key": key,
                                    "created_at": data.get("created_at"),
                                    "updated_at": data.get("updated_at"),
                                    "path": str(path),
                                }
                            )
            except Exception:
                continue

        return sorted(sessions, key=lambda x: x.get("updated_at", ""), reverse=True)
