"""Transcript-backed active session recovery."""

from __future__ import annotations

from datetime import datetime, timezone

from nanobot.agent.context import DefaultContextAssembler
from nanobot.core.contracts import SessionStore, TranscriptStore
from nanobot.core.runtime_messages import MessageNormalizer
from nanobot.session.jsonl_session import JsonlSession


class SessionRecoveryLoader:
    """Verify active sessions against transcript history, rebuilding when stale."""

    def __init__(
        self,
        *,
        session_store: SessionStore | None,
        transcript_store: TranscriptStore | None,
        runtime_context_tag: str = DefaultContextAssembler._RUNTIME_CONTEXT_TAG,
        tool_result_max_chars: int = 500,
        recovery_max_messages: int = 500,
        recovery_scan_messages: int | None = None,
    ) -> None:
        self.session_store = session_store
        self.transcript_store = transcript_store
        self.runtime_context_tag = runtime_context_tag
        self.tool_result_max_chars = tool_result_max_chars
        self.recovery_max_messages = recovery_max_messages
        self.recovery_scan_messages = recovery_scan_messages or max(
            recovery_max_messages * 2, recovery_max_messages + 20
        )
        self._verified: set[str] = set()

    def maybe_recover(self, session: JsonlSession) -> None:
        """Verify a session against transcript and rebuild if stale.

        Skips transcript I/O for sessions already verified in this process.
        """
        if session.key in self._verified:
            return

        if self.transcript_store is None:
            self._verified.add(session.key)
            return

        transcript_entries = self.transcript_store.read_recent_entries(
            session.key,
            target_count=self.recovery_scan_messages,
        )

        if transcript_entries:
            recovered_entries = self._build_recovered_entries(transcript_entries)
            if recovered_entries and not self._checkpoint_matches_recovered_tail(
                session, recovered_entries
            ):
                self._apply_recovered_entries(session, recovered_entries)
                if self.session_store is not None:
                    self.session_store.save(session)

        self._verified.add(session.key)

    def invalidate(self, key: str) -> None:
        """Force re-verification on next recover() call for a session."""
        self._verified.discard(key)

    def _build_recovered_entries(
        self, transcript_entries: list[dict[str, object]]
    ) -> list[dict[str, object]]:
        """Convert transcript entries into session-safe active working-set entries."""
        session_entries = MessageNormalizer.to_session_entries(
            MessageNormalizer.from_message_dicts(transcript_entries),
            runtime_context_tag=self.runtime_context_tag,
            tool_result_max_chars=self.tool_result_max_chars,
        )
        if len(session_entries) > self.recovery_max_messages:
            session_entries = session_entries[-self.recovery_max_messages :]
        return self._align_to_latest_user_turn(session_entries)

    @staticmethod
    def _align_to_latest_user_turn(
        entries: list[dict[str, object]],
    ) -> list[dict[str, object]]:
        """Trim a bounded tail so recovery starts at a user-turn boundary when possible."""
        for index, entry in enumerate(entries):
            if entry.get("role") == "user":
                return entries[index:]
        return entries

    @staticmethod
    def _checkpoint_matches_recovered_tail(
        session: JsonlSession,
        recovered_entries: list[dict[str, object]],
    ) -> bool:
        """Return True when the checkpoint tail already matches transcript-derived state."""
        if not session.messages or not recovered_entries:
            return False

        compare_count = min(5, len(session.messages), len(recovered_entries))
        if compare_count <= 0:
            return False
        return session.messages[-compare_count:] == recovered_entries[-compare_count:]

    @staticmethod
    def _apply_recovered_entries(
        session: JsonlSession, recovered_entries: list[dict[str, object]]
    ) -> None:
        """Replace the active working set with transcript-derived entries."""
        session.messages = list(recovered_entries)
        session.last_consolidated = 0
        if recovered_entries:
            first_timestamp = recovered_entries[0].get("timestamp")
            if isinstance(first_timestamp, str):
                try:
                    session.created_at = datetime.fromisoformat(first_timestamp)
                except ValueError:
                    pass
        session.updated_at = datetime.now(timezone.utc)
