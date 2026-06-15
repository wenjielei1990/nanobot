"""Memory system for persistent agent memory."""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING

from loguru import logger

from nanobot.core.contracts import (
    ConsolidationState,
    MemoryCapabilities,
    MemoryItem,
    MemoryRetrievalPlan,
)
from nanobot.utils.helpers import ensure_dir

if TYPE_CHECKING:
    from nanobot.providers.base import LLMProvider


_SAVE_MEMORY_TOOL = [
    {
        "type": "function",
        "function": {
            "name": "save_memory",
            "description": "Save the memory consolidation result to persistent storage.",
            "parameters": {
                "type": "object",
                "properties": {
                    "history_entry": {
                        "type": "string",
                        "description": "A paragraph (2-5 sentences) summarizing key events/decisions/topics. "
                        "Start with [YYYY-MM-DD HH:MM]. Include detail useful for grep search.",
                    },
                    "memory_update": {
                        "type": "string",
                        "description": "Full updated long-term memory as markdown. Include all existing "
                        "facts plus new ones. Return unchanged if nothing new.",
                    },
                },
                "required": ["history_entry", "memory_update"],
            },
        },
    }
]


def _ensure_text(value: object) -> str:
    """Normalize tool-call payload values to text for file storage."""
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)


def _normalize_save_memory_args(args: object) -> dict[str, object] | None:
    """Normalize provider tool-call arguments to the expected dict shape."""
    if isinstance(args, str):
        args = json.loads(args)
    if isinstance(args, list):
        return args[0] if args and isinstance(args[0], dict) else None
    return args if isinstance(args, dict) else None


_TOOL_CHOICE_ERROR_MARKERS = (
    "tool_choice",
    "toolchoice",
    "does not support",
    'should be ["none", "auto"]',
)


def _is_tool_choice_unsupported(content: str | None) -> bool:
    """Detect provider errors caused by forced tool_choice being unsupported."""
    text = (content or "").lower()
    return any(marker in text for marker in _TOOL_CHOICE_ERROR_MARKERS)


class FileMemoryBackend:
    """File-backed memory backend using MEMORY.md and HISTORY.md."""

    def __init__(self, workspace: Path):
        self.memory_dir = ensure_dir(workspace / "memory")
        self.memory_file = self.memory_dir / "MEMORY.md"
        self.history_file = self.memory_dir / "HISTORY.md"

    def read_long_term(self) -> str:
        if self.memory_file.exists():
            return self.memory_file.read_text(encoding="utf-8")
        return ""

    def write_long_term(self, content: str) -> None:
        self.memory_file.write_text(content, encoding="utf-8")

    def append_history(self, entry: str) -> None:
        with open(self.history_file, "a", encoding="utf-8") as f:
            f.write(entry.rstrip() + "\n\n")

    def get_memory_context(self) -> str:
        long_term = self.read_long_term()
        return f"## Long-term Memory\n{long_term}" if long_term else ""

    def capabilities(self) -> MemoryCapabilities:
        """Return current memory backend capabilities."""
        return MemoryCapabilities(features={"context_fetch", "writeback"})

    def get_context_memory(
        self,
        *,
        session_key: str,
        user_text: str,
        l1_history: list[dict[str, object]],
        plan: MemoryRetrievalPlan | None = None,
    ) -> list[MemoryItem]:
        """Return current file-backed memory as external context items."""
        del session_key, user_text, l1_history
        plan = plan or MemoryRetrievalPlan()
        del plan
        context = self.get_memory_context()
        if not context:
            return []
        return [MemoryItem(text=context, tier="l2", source="file_memory")]

    def get_turn_history(
        self,
        *,
        session_key: str,
        max_messages: int,
    ) -> list[dict] | None:
        del session_key, max_messages
        return None  # delegate to session store

    async def ingest_turn(
        self,
        *,
        session_key: str,
        messages: list[dict[str, object]],
    ) -> None:
        """Ingestion hook for future backends.

        The file-backed backend keeps existing behavior for now and performs
        consolidation on demand from the agent loop.
        """
        del session_key, messages

    async def consolidate(
        self,
        consolidation_state: ConsolidationState,
        provider: LLMProvider,
        model: str,
        *,
        archive_all: bool = False,
        memory_window: int = 50,
    ) -> bool:
        """Consolidate old messages into MEMORY.md + HISTORY.md via LLM tool call.

        Returns True on success (including no-op), False on failure.
        """
        if archive_all:
            old_messages = consolidation_state.messages
            keep_count = 0
            logger.info(
                "Memory consolidation (archive_all): {} messages",
                len(consolidation_state.messages),
            )
        else:
            keep_count = memory_window // 2
            if len(consolidation_state.messages) <= keep_count:
                return True
            if (
                len(consolidation_state.messages)
                - consolidation_state.last_consolidated
                <= 0
            ):
                return True
            old_messages = consolidation_state.messages[
                consolidation_state.last_consolidated : -keep_count
            ]
            if not old_messages:
                return True
            logger.info(
                "Memory consolidation: {} to consolidate, {} keep",
                len(old_messages),
                keep_count,
            )

        lines = []
        for m in old_messages:
            if not m.get("content"):
                continue
            tools = (
                f" [tools: {', '.join(m['tools_used'])}]" if m.get("tools_used") else ""
            )
            lines.append(
                f"[{m.get('timestamp', '?')[:16]}] {m['role'].upper()}{tools}: {m['content']}"
            )

        current_memory = self.read_long_term()
        prompt = f"""Process this conversation and call the save_memory tool with your consolidation.

## Current Long-term Memory
{current_memory or "(empty)"}

## Conversation to Process
{chr(10).join(lines)}"""

        try:
            forced = {"type": "function", "function": {"name": "save_memory"}}
            response = await provider.chat_with_retry(
                messages=[
                    {
                        "role": "system",
                        "content": "You are a memory consolidation agent. Call the save_memory tool with your consolidation of the conversation.",
                    },
                    {"role": "user", "content": prompt},
                ],
                tools=_SAVE_MEMORY_TOOL,
                model=model,
                tool_choice=forced,
            )

            if response.finish_reason == "error" and _is_tool_choice_unsupported(
                response.content
            ):
                logger.warning("Forced tool_choice unsupported, retrying with auto")
                response = await provider.chat_with_retry(
                    messages=[
                        {
                            "role": "system",
                            "content": "You are a memory consolidation agent. Call the save_memory tool with your consolidation of the conversation.",
                        },
                        {"role": "user", "content": prompt},
                    ],
                    tools=_SAVE_MEMORY_TOOL,
                    model=model,
                    tool_choice="auto",
                )

            if not response.has_tool_calls:
                logger.warning(
                    "Memory consolidation: LLM did not call save_memory, skipping"
                )
                return False

            args = _normalize_save_memory_args(response.tool_calls[0].arguments)
            if args is None:
                logger.warning("Memory consolidation: unexpected save_memory arguments")
                return False

            if "history_entry" not in args or "memory_update" not in args:
                logger.warning(
                    "Memory consolidation: save_memory payload missing required fields"
                )
                return False

            entry = args["history_entry"]
            update = args["memory_update"]

            if entry is None or update is None:
                logger.warning(
                    "Memory consolidation: save_memory payload contains null required fields"
                )
                return False

            entry_text = _ensure_text(entry).strip()
            if not entry_text:
                logger.warning(
                    "Memory consolidation: history_entry is empty after normalization"
                )
                return False

            update_text = _ensure_text(update).strip()
            if not update_text:
                logger.warning(
                    "Memory consolidation: memory_update is empty after normalization"
                )
                return False

            self.append_history(entry_text)
            if update_text != current_memory:
                self.write_long_term(update_text)

            consolidation_state.last_consolidated = (
                0 if archive_all else len(consolidation_state.messages) - keep_count
            )
            logger.info(
                "Memory consolidation done: {} messages, last_consolidated={}",
                len(consolidation_state.messages),
                consolidation_state.last_consolidated,
            )
            return True
        except Exception:
            logger.exception("Memory consolidation failed")
            return False


class MemoryStore(FileMemoryBackend):
    """Backward-compatible alias for the legacy file-backed memory implementation."""
