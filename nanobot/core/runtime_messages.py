"""Runtime-internal message model and normalization helpers."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

_RUNTIME_MESSAGE_KNOWN_KEYS = {
    "role",
    "message_id",
    "content",
    "timestamp",
    "metadata",
    "tool_calls",
    "tool_call_id",
    "name",
    "reasoning_content",
    "thinking_blocks",
}

_RUNTIME_CONTEXT_OPEN = "<runtime_context>"
_RUNTIME_CONTEXT_CLOSE = "</runtime_context>"
_USER_MESSAGE_OPEN = "<user_message>"
_USER_MESSAGE_CLOSE = "</user_message>"


@dataclass
class RuntimeMessage:
    """Canonical runtime-internal message shape.

    This model is intentionally lightweight. Transport envelopes and persisted
    session entries stay separate; RuntimeMessage acts as the normalization
    boundary between runtime messages and downstream provider/persistence
    formats.
    """

    role: str
    message_id: str | None = None
    content: Any = ""
    timestamp: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    tool_call_id: str | None = None
    # Primarily used on role="tool" messages to record which tool produced
    # this result. Kept as `name` for provider/runtime compatibility today;
    # semantically this is closer to `tool_name`.
    name: str | None = None
    reasoning_content: str | None = None
    thinking_blocks: list[dict[str, Any]] | None = None
    extras: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "RuntimeMessage":
        """Create a RuntimeMessage from an existing dict-based message."""
        metadata = data.get("metadata")
        tool_calls = data.get("tool_calls")
        thinking_blocks = data.get("thinking_blocks")
        return cls(
            role=str(data.get("role", "")),
            message_id=data.get("message_id")
            if isinstance(data.get("message_id"), str)
            else None,
            content=data.get("content", ""),
            timestamp=data.get("timestamp")
            if isinstance(data.get("timestamp"), str)
            else None,
            metadata=dict(metadata) if isinstance(metadata, dict) else {},
            tool_calls=[dict(item) for item in tool_calls if isinstance(item, dict)]
            if isinstance(tool_calls, list)
            else [],
            tool_call_id=data.get("tool_call_id")
            if isinstance(data.get("tool_call_id"), str)
            else None,
            name=data.get("name") if isinstance(data.get("name"), str) else None,
            reasoning_content=data.get("reasoning_content")
            if isinstance(data.get("reasoning_content"), str)
            else None,
            thinking_blocks=[
                dict(item) for item in thinking_blocks if isinstance(item, dict)
            ]
            if isinstance(thinking_blocks, list)
            else None,
            extras={
                key: value
                for key, value in data.items()
                if key not in _RUNTIME_MESSAGE_KNOWN_KEYS
            },
        )


class MessageNormalizer:
    """Normalize runtime messages into provider or persistence formats."""

    @staticmethod
    def from_message_dicts(messages: list[dict[str, Any]]) -> list[RuntimeMessage]:
        """Convert dict-based runtime messages into RuntimeMessage values."""
        return [RuntimeMessage.from_dict(message) for message in messages]

    @staticmethod
    def to_message_dicts(messages: list[RuntimeMessage]) -> list[dict[str, Any]]:
        """Render runtime messages back into internal dict-based messages."""
        message_dicts: list[dict[str, Any]] = []
        for message in messages:
            entry: dict[str, Any] = {
                "role": message.role,
                "content": message.content,
            }
            if message.message_id:
                entry["message_id"] = message.message_id
            if message.timestamp is not None:
                entry["timestamp"] = message.timestamp
            if message.metadata:
                entry["metadata"] = dict(message.metadata)
            if message.tool_calls:
                entry["tool_calls"] = [
                    dict(tool_call) for tool_call in message.tool_calls
                ]
            if message.tool_call_id:
                entry["tool_call_id"] = message.tool_call_id
            if message.name:
                entry["name"] = message.name
            if message.reasoning_content is not None:
                entry["reasoning_content"] = message.reasoning_content
            if message.thinking_blocks:
                entry["thinking_blocks"] = [
                    dict(block) for block in message.thinking_blocks
                ]
            entry.update(message.extras)
            message_dicts.append(entry)
        return message_dicts

    @staticmethod
    def to_provider_messages(messages: list[RuntimeMessage]) -> list[dict[str, Any]]:
        """Render runtime messages into provider-facing message dicts."""
        provider_messages: list[dict[str, Any]] = []
        for message in messages:
            entry: dict[str, Any] = {
                "role": message.role,
                "content": message.content,
            }
            if message.tool_calls:
                entry["tool_calls"] = [
                    dict(tool_call) for tool_call in message.tool_calls
                ]
            if message.tool_call_id:
                entry["tool_call_id"] = message.tool_call_id
            if message.name:
                entry["name"] = message.name
            if message.reasoning_content is not None:
                entry["reasoning_content"] = message.reasoning_content
            if message.thinking_blocks:
                entry["thinking_blocks"] = [
                    dict(block) for block in message.thinking_blocks
                ]
            provider_messages.append(entry)
        return provider_messages

    @classmethod
    def to_session_entries(
        cls,
        messages: list[RuntimeMessage],
        *,
        runtime_context_tag: str,
        tool_result_max_chars: int,
    ) -> list[dict[str, Any]]:
        """Render runtime messages into session-safe persisted entries."""
        entries: list[dict[str, Any]] = []
        for message in messages:
            if (
                message.role == "assistant"
                and not message.content
                and not message.tool_calls
            ):
                continue

            entry = cls._message_to_session_entry(message)
            normalized_content = cls._normalize_content_for_session(
                message,
                runtime_context_tag=runtime_context_tag,
                tool_result_max_chars=tool_result_max_chars,
            )
            if normalized_content is _SKIP_ENTRY:
                continue
            entry["content"] = normalized_content
            entry.setdefault(
                "timestamp", message.timestamp or datetime.now(timezone.utc).isoformat()
            )
            entries.append(entry)
        return entries

    @staticmethod
    def _message_to_session_entry(message: RuntimeMessage) -> dict[str, Any]:
        entry: dict[str, Any] = {"role": message.role, "content": message.content}
        if message.message_id:
            entry["message_id"] = message.message_id
        if message.timestamp is not None:
            entry["timestamp"] = message.timestamp
        if message.metadata:
            entry["metadata"] = dict(message.metadata)
        if message.tool_calls:
            entry["tool_calls"] = [dict(tool_call) for tool_call in message.tool_calls]
        if message.tool_call_id:
            entry["tool_call_id"] = message.tool_call_id
        if message.name:
            entry["name"] = message.name
        if message.reasoning_content is not None:
            entry["reasoning_content"] = message.reasoning_content
        if message.thinking_blocks:
            entry["thinking_blocks"] = [
                dict(block) for block in message.thinking_blocks
            ]
        entry.update(message.extras)
        return entry

    @classmethod
    def _extract_between_tags(
        cls,
        content: str,
        *,
        open_tag: str,
        close_tag: str,
    ) -> str | None:
        start = content.find(open_tag)
        if start < 0:
            return None
        body_start = start + len(open_tag)
        end = content.find(close_tag, body_start)
        if end < 0:
            return None
        return content[body_start:end].strip()

    @classmethod
    def _extract_structured_user_message(cls, content: str) -> str | None:
        return cls._extract_between_tags(
            content,
            open_tag=_USER_MESSAGE_OPEN,
            close_tag=_USER_MESSAGE_CLOSE,
        )

    @classmethod
    def _is_structured_runtime_context(cls, content: str, runtime_context_tag: str) -> bool:
        runtime_context = cls._extract_between_tags(
            content,
            open_tag=_RUNTIME_CONTEXT_OPEN,
            close_tag=_RUNTIME_CONTEXT_CLOSE,
        )
        return bool(runtime_context and runtime_context.startswith(runtime_context_tag))

    @classmethod
    def _normalize_content_for_session(
        cls,
        message: RuntimeMessage,
        *,
        runtime_context_tag: str,
        tool_result_max_chars: int,
    ) -> Any:
        content = message.content
        if (
            message.role == "tool"
            and isinstance(content, str)
            and len(content) > tool_result_max_chars
        ):
            return content[:tool_result_max_chars] + "\n... (truncated)"
        if message.role != "user":
            return content
        if isinstance(content, str):
            structured_user_message = cls._extract_structured_user_message(content)
            if structured_user_message is not None:
                return structured_user_message or _SKIP_ENTRY
            if content.startswith(runtime_context_tag):
                parts = content.split("\n\n", 1)
                if len(parts) > 1 and parts[1].strip():
                    return parts[1]
                return _SKIP_ENTRY
            return content
        if isinstance(content, list):
            filtered: list[Any] = []
            for item in content:
                if isinstance(item, dict):
                    item_type = item.get("type")
                    if (
                        item_type == "text"
                        and isinstance(item.get("text"), str)
                        and (
                            item["text"].startswith(runtime_context_tag)
                            or cls._is_structured_runtime_context(
                                item["text"], runtime_context_tag
                            )
                        )
                    ):
                        continue
                    if item_type == "text" and isinstance(item.get("text"), str):
                        structured_user_message = cls._extract_structured_user_message(
                            item["text"]
                        )
                        if structured_user_message is not None:
                            filtered.append(
                                {**item, "text": structured_user_message}
                            )
                            continue
                    image_url = item.get("image_url")
                    if (
                        item_type == "image_url"
                        and isinstance(image_url, dict)
                        and isinstance(image_url.get("url"), str)
                        and image_url["url"].startswith("data:image/")
                    ):
                        filtered.append({"type": "text", "text": "[image]"})
                        continue
                    filtered.append(dict(item))
                    continue
                filtered.append(item)
            if not filtered:
                return _SKIP_ENTRY
            return filtered
        return content


_SKIP_ENTRY = object()


def create_message_uuid() -> str:
    """Generate a stable id for a canonical conversation message."""
    return f"msg-{uuid4().hex}"
