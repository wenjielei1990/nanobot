"""JSONL-backed session store implementation."""

import json
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any

from loguru import logger

from nanobot.core.contracts import ConsolidationState, TranscriptStore
from nanobot.core.runtime_messages import MessageNormalizer
from nanobot.session.jsonl_transcript_store import JsonlTranscriptStore
from nanobot.session.session import Session
from nanobot.utils.helpers import ensure_dir, safe_filename


class JsonlSessionStore:
    """
    Default JSONL-backed active session checkpoint store.

    Active session checkpoints are stored as JSONL files in the sessions directory.
    Full exact history is delegated to the configured transcript store.
    """

    def __init__(
        self,
        workspace: Path,
        *,
        transcript_store: TranscriptStore | None = None,
    ):
        self.workspace = workspace
        self.sessions_dir = ensure_dir(self.workspace / "sessions")
        self.legacy_sessions_dir = Path.home() / ".nanobot" / "sessions"
        self.transcript_store = transcript_store or JsonlTranscriptStore(self.workspace)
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

    def _sync_transcript_through_active_tail(self, session: Session) -> None:
        """
        Ensure the transcript contains the current active session messages.

        This keeps transcript completeness independent from compact timing and
        lets older sessions be backfilled lazily the first time they are touched.
        """
        synced_count = max(0, min(session.transcript_synced_count, len(session.messages)))
        if synced_count >= len(session.messages):
            session.transcript_synced_count = len(session.messages)
            return

        missing_entries = list(session.messages[synced_count:])
        if missing_entries:
            self.transcript_store.append_entries(session.key, missing_entries)
        session.transcript_synced_count = len(session.messages)

    def snapshot_unconsolidated(self, session: Session) -> Session:
        """Clone the unconsolidated slice of a session for archival/consolidation work."""
        self._sync_transcript_through_active_tail(session)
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
        if archive_all:
            return

        session.last_consolidated = consolidation_state.last_consolidated
        if self.compact_consolidated(session):
            self.save(session)

    def compact_consolidated(self, session: Session) -> bool:
        """Physically drop already-consolidated prefix messages from active session state."""
        consolidated_count = max(0, min(session.last_consolidated, len(session.messages)))
        if consolidated_count <= 0:
            return False

        self._sync_transcript_through_active_tail(session)
        session.messages = list(session.messages[consolidated_count:])
        session.last_consolidated = 0
        session.transcript_synced_count = min(
            session.transcript_synced_count - consolidated_count,
            len(session.messages),
        )
        session.updated_at = datetime.now()
        return True

    def append_entries(self, session: Session, entries: list[dict[str, object]]) -> None:
        """Append normalized session entries through the session-store interface."""
        if not entries:
            return

        self._sync_transcript_through_active_tail(session)
        accepted_only = max(0, min(session.accepted_transcript_only_count, len(entries)))
        if accepted_only < len(entries):
            self.transcript_store.append_entries(session.key, entries[accepted_only:])
        session.messages.extend(entries)
        session.transcript_synced_count = len(session.messages)
        session.accepted_transcript_only_count = 0
        session.updated_at = datetime.now()

    def record_accepted_user_message(
        self,
        session: Session,
        *,
        content: str,
        media: list[str],
        timestamp: Any,
    ) -> None:
        """Eagerly record an accepted user message into transcript before the turn finishes."""
        self._sync_transcript_through_active_tail(session)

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

        transcript_entry = {
            "role": "user",
            "content": entry_content,
            "timestamp": timestamp.isoformat() if isinstance(timestamp, datetime) else str(timestamp),
        }
        self.transcript_store.append_entries(session.key, [transcript_entry])
        session.accepted_transcript_only_count += 1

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
        new_entries = MessageNormalizer.to_session_entries(
            MessageNormalizer.from_message_dicts(messages[skip:]),
            runtime_context_tag=runtime_context_tag,
            tool_result_max_chars=tool_result_max_chars,
        )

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
            transcript_synced_count = 0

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
                        transcript_synced_count = data.get("transcript_synced_count", 0)
                    else:
                        messages.append(data)

            return Session(
                key=key,
                messages=messages,
                created_at=created_at or datetime.now(),
                metadata=metadata,
                last_consolidated=last_consolidated,
                transcript_synced_count=transcript_synced_count,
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
                "transcript_synced_count": session.transcript_synced_count,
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
