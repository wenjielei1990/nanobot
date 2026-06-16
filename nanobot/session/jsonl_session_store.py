"""JSONL-backed active session checkpoint store."""

import json
from datetime import datetime, timezone
from pathlib import Path

from loguru import logger

from nanobot.core.contracts import ConsolidationState
from nanobot.core.runtime_messages import MessageNormalizer
from nanobot.session.jsonl_session import JsonlSession
from nanobot.session.session import Session
from nanobot.utils.helpers import ensure_dir, safe_filename


class JsonlSessionStore:
    """
    Default JSONL-backed active session checkpoint store.

    Active session checkpoints are stored as bounded JSONL tails in the
    sessions directory. Full exact history is handled separately by
    transcript storage.
    """

    def __init__(self, workspace: Path, *, checkpoint_max_messages: int = 500):
        self.workspace = workspace
        self.sessions_dir = ensure_dir(self.workspace / "sessions")
        self.checkpoint_max_messages = max(0, checkpoint_max_messages)
        self._cache: dict[str, JsonlSession] = {}

    def _get_session_path(self, key: str) -> Path:
        """Get the file path for a session."""
        safe_key = safe_filename(key.replace(":", "_"))
        return self.sessions_dir / f"{safe_key}.jsonl"

    def get_or_create(self, key: str) -> JsonlSession:
        """Get an existing session or create a new one."""
        if key in self._cache:
            return self._cache[key]

        session = self._load(key)
        if session is None:
            session = JsonlSession(key=key)

        self._cache[key] = session
        return session

    def get_key(self, session: Session) -> str:
        """Return the canonical key for a session handle."""
        return session.key

    def get_history(
        self, session: Session, *, max_messages: int = 500
    ) -> list[dict[str, object]]:
        """Return session history through the session-store interface."""
        return session.get_history(max_messages=max_messages)

    def get_unconsolidated_count(self, session: Session) -> int:
        """Return the number of messages not yet consolidated into external memory."""
        return len(session.messages) - session.last_consolidated

    def snapshot_unconsolidated(self, session: Session) -> JsonlSession:
        """Clone the unconsolidated slice of a session for archival/consolidation work."""
        snapshot = JsonlSession(key=session.key)
        snapshot.messages = list(session.messages[session.last_consolidated :])  # type: ignore[attr-defined]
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
        consolidated_count = max(
            0, min(session.last_consolidated, len(session.messages))
        )
        if consolidated_count <= 0:
            return False

        session.messages = list(session.messages[consolidated_count:])
        session.last_consolidated = 0
        session.updated_at = datetime.now(timezone.utc)
        return True

    def append_entries(
        self, session: Session, entries: list[dict[str, object]]
    ) -> None:
        """Append normalized session entries through the session-store interface."""
        if not entries:
            return

        session.messages.extend(entries)
        session.updated_at = datetime.now(timezone.utc)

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

    def _load(self, key: str) -> JsonlSession | None:
        """Load a session from disk."""
        path = self._get_session_path(key)
        if not path.exists():
            return None

        try:
            messages = []
            metadata = {}
            created_at = None
            updated_at = None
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
                        updated_at = (
                            datetime.fromisoformat(data["updated_at"])
                            if data.get("updated_at")
                            else None
                        )
                        last_consolidated = data.get("last_consolidated", 0)
                    else:
                        messages.append(data)

            normalized_last_consolidated = max(
                0, min(int(last_consolidated), len(messages))
            )
            now = datetime.now(timezone.utc)
            return JsonlSession(
                key=key,
                messages=messages,
                created_at=created_at or now,
                updated_at=updated_at or created_at or now,
                metadata=metadata,
                last_consolidated=normalized_last_consolidated,
            )
        except Exception as e:
            logger.warning("Failed to load session {}: {}", key, e)
            return None

    def _build_checkpoint_payload(
        self, session: Session
    ) -> tuple[list[dict[str, object]], int]:
        """Build the bounded checkpoint tail and relative consolidation cursor."""
        if self.checkpoint_max_messages <= 0:
            return [], 0

        start = max(0, len(session.messages) - self.checkpoint_max_messages)
        checkpoint_messages = list(session.messages[start:])
        checkpoint_last_consolidated = max(session.last_consolidated - start, 0)
        checkpoint_last_consolidated = min(
            checkpoint_last_consolidated, len(checkpoint_messages)
        )
        return checkpoint_messages, checkpoint_last_consolidated

    def save(self, session: Session) -> None:
        """Save a bounded active-session checkpoint to disk."""
        path = self._get_session_path(session.key)
        checkpoint_messages, checkpoint_last_consolidated = (
            self._build_checkpoint_payload(session)
        )

        with open(path, "w", encoding="utf-8") as f:
            metadata_line = {
                "_type": "metadata",
                "key": session.key,
                "created_at": session.created_at.isoformat(),
                "updated_at": session.updated_at.isoformat(),
                "metadata": session.metadata,
                "last_consolidated": checkpoint_last_consolidated,
                "checkpoint_message_count": len(checkpoint_messages),
                "checkpoint_max_messages": self.checkpoint_max_messages,
            }
            f.write(json.dumps(metadata_line, ensure_ascii=False) + "\n")
            for msg in checkpoint_messages:
                f.write(json.dumps(msg, ensure_ascii=False) + "\n")

        self._cache[session.key] = session

    def clear(self, session: Session) -> None:
        """Clear a session through the session-store interface."""
        session.clear()

    def invalidate(self, key: str) -> None:
        """Remove a session from the in-memory cache."""
        self._cache.pop(key, None)

    def delete_session(self, key: str) -> bool:
        """Delete one persisted session checkpoint and invalidate any cached handle."""
        self.invalidate(key)
        path = self._get_session_path(key)
        if not path.exists():
            return False
        path.unlink()
        return True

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
