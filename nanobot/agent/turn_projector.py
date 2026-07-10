"""Deterministic projections of raw turns for prompt/history consumers."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class TurnProjection:
    """Projected views of one raw chat turn.

    ``prompt_messages`` is intentionally terse and should not contain raw tool
    protocol messages. ``compression_messages`` can retain a little more
    evidence for memory extraction, while still omitting stable resource blobs
    such as SKILL.md content.
    """

    prompt_messages: list[dict[str, Any]]
    compression_messages: list[dict[str, Any]]


@dataclass(frozen=True)
class _ToolCallInfo:
    name: str
    arguments: dict[str, Any]


class DeterministicTurnProjector:
    """Project a raw turn into compact, provider-safe history messages."""

    _SKILL_SCRIPT_RE = re.compile(r"(?:^|/)nanobot/skills/([^/\s]+)/scripts/")

    def project(self, turn_messages: list[dict[str, Any]]) -> TurnProjection:
        return TurnProjection(
            prompt_messages=self._project_messages(turn_messages, profile="prompt"),
            compression_messages=self._project_messages(
                turn_messages, profile="compression"
            ),
        )

    def _project_messages(
        self, messages: list[dict[str, Any]], *, profile: str
    ) -> list[dict[str, Any]]:
        projected: list[dict[str, Any]] = []
        tool_calls_by_id: dict[str, _ToolCallInfo] = {}
        pending_tool_summaries: list[str] = []

        for message in messages:
            role = message.get("role")
            if role == "assistant" and message.get("tool_calls"):
                self._record_tool_calls(message, tool_calls_by_id)
                if message.get("content"):
                    self._append_message(projected, self._plain_message(message))
                continue

            if role == "tool":
                pending_tool_summaries.append(
                    self._summarize_tool_result(
                        message, tool_calls_by_id=tool_calls_by_id, profile=profile
                    )
                )
                continue

            plain = self._plain_message(message)
            if pending_tool_summaries and role == "assistant" and message.get("content"):
                plain = self._prefix_tool_summary(plain, pending_tool_summaries)
                pending_tool_summaries = []
            self._append_message(projected, plain)

        if pending_tool_summaries:
            self._append_message(
                projected,
                {
                    "role": "assistant",
                    "content": self._format_tool_summary(pending_tool_summaries),
                },
            )

        return projected

    def _record_tool_calls(
        self,
        message: dict[str, Any],
        tool_calls_by_id: dict[str, _ToolCallInfo],
    ) -> None:
        raw_tool_calls = message.get("tool_calls")
        if not isinstance(raw_tool_calls, list):
            return
        for raw_call in raw_tool_calls:
            if not isinstance(raw_call, dict):
                continue
            call_id = raw_call.get("id")
            function = raw_call.get("function")
            if not isinstance(call_id, str) or not isinstance(function, dict):
                continue
            name = function.get("name")
            if not isinstance(name, str):
                continue
            tool_calls_by_id[call_id] = _ToolCallInfo(
                name=name,
                arguments=self._parse_arguments(function.get("arguments")),
            )

    @staticmethod
    def _parse_arguments(raw_arguments: Any) -> dict[str, Any]:
        if isinstance(raw_arguments, dict):
            return dict(raw_arguments)
        if not isinstance(raw_arguments, str) or not raw_arguments.strip():
            return {}
        try:
            parsed = json.loads(raw_arguments)
        except json.JSONDecodeError:
            return {}
        return dict(parsed) if isinstance(parsed, dict) else {}

    def _summarize_tool_result(
        self,
        message: dict[str, Any],
        *,
        tool_calls_by_id: dict[str, _ToolCallInfo],
        profile: str,
    ) -> str:
        call = tool_calls_by_id.get(str(message.get("tool_call_id", "")))
        tool_name = (
            message.get("name")
            if isinstance(message.get("name"), str)
            else call.name
            if call
            else "tool"
        )
        content = message.get("content")
        content_text = content if isinstance(content, str) else ""
        status = "failed" if self._looks_like_failure(content_text) else "succeeded"
        arguments = call.arguments if call else {}

        if tool_name == "read_skill":
            skill_name = self._skill_name_from_read_skill(arguments, content_text)
            return (
                f"read_skill({skill_name}) {status}; SKILL.md content omitted from "
                "history. Re-read the skill before relying on exact usage."
            )

        if tool_name == "exec":
            command = arguments.get("command")
            command_text = command if isinstance(command, str) else ""
            skill_name = self._skill_name_from_command(command_text)
            if skill_name:
                if profile == "prompt":
                    summary = (
                        f"exec ran {skill_name} skill script and {status}; command "
                        "and result omitted from history. Re-read the skill before "
                        "running it again."
                    )
                    if status == "failed":
                        summary += (
                            f" error_preview={self._error_preview(content_text)!r}."
                        )
                    return summary
                return (
                    f"exec ran {skill_name} skill script and {status}; "
                    f"command={self._shorten(command_text, 240)!r}; "
                    f"result_preview={self._shorten(content_text, 500)!r}."
                )
            if profile == "prompt":
                if status == "failed":
                    return (
                        f"exec failed; error_preview={self._error_preview(content_text)!r}. "
                        "Re-run the command if exact output is needed."
                    )
                return "exec succeeded; result omitted from history."
            return (
                f"exec {status}; command={self._shorten(command_text, 240)!r}; "
                f"result_preview={self._shorten(content_text, 500)!r}."
            )

        if tool_name == "search_knowledge":
            return self._summarize_search_knowledge(content_text, status=status)

        if tool_name == "remember_graph":
            return self._summarize_remember_graph(content_text, status=status)

        if tool_name == "confirm_knowledge_write":
            return self._summarize_confirm_knowledge_write(content_text, status=status)

        if status == "failed":
            return (
                f"{tool_name} failed; "
                f"error_preview={self._error_preview(content_text)!r}. "
                "Re-run the tool if exact output is needed."
            )

        if profile == "prompt":
            return (
                f"{tool_name} {status}; tool result omitted from history. Re-run "
                "the tool if exact output is needed."
            )
        return (
            f"{tool_name} {status}; "
            f"result_preview={self._shorten(content_text, 500)!r}."
        )

    @staticmethod
    def _skill_name_from_read_skill(
        arguments: dict[str, Any], content_text: str
    ) -> str:
        name = arguments.get("name")
        if isinstance(name, str) and name.strip():
            return name.strip()
        first_line = content_text.splitlines()[0].strip() if content_text else ""
        prefix = "Skill:"
        if first_line.startswith(prefix):
            parsed = first_line[len(prefix) :].strip()
            if parsed:
                return parsed
        return "unknown"

    def _summarize_search_knowledge(self, content_text: str, *, status: str) -> str:
        try:
            payload = json.loads(content_text)
        except json.JSONDecodeError:
            return (
                f"search_knowledge {status}; tool result omitted from history. "
                "Re-run the tool if exact output is needed."
            )
        if not isinstance(payload, dict):
            return (
                f"search_knowledge {status}; tool result omitted from history. "
                "Re-run the tool if exact output is needed."
            )

        result_status = str(payload.get("status") or status)
        if result_status != "predicate_not_found":
            returned_predicates = self._format_knowledge_item_inventory(
                payload.get("properties"),
                payload.get("relations"),
            )
            if returned_predicates:
                return (
                    f"search_knowledge {result_status}; "
                    f"returned_predicates={returned_predicates}; "
                    "property/relation values omitted from history. Re-run the "
                    "tool if exact values are needed."
                )
            return (
                f"search_knowledge {result_status}; property/relation values "
                "omitted from history. Re-run the tool if exact values are needed."
            )

        requested = self._string_list(payload.get("requested_predicates"))
        resolved = self._string_list(payload.get("resolved_predicates"))
        inventory = self._format_predicate_inventory(payload.get("available_predicates"))
        return (
            "search_knowledge predicate_not_found; "
            f"requested_predicates={requested}; "
            f"resolved_predicates={resolved}; "
            f"available_predicates={inventory}; property/relation values omitted "
            "from history. Retry with a relevant available predicate or without a "
            "predicate filter."
        )

    @staticmethod
    def _string_list(value: Any) -> list[str]:
        if not isinstance(value, list):
            return []
        return [str(item) for item in value if isinstance(item, str)]

    @staticmethod
    def _format_predicate_inventory(value: Any) -> list[str]:
        if not isinstance(value, list):
            return []
        formatted: list[str] = []
        for item in value:
            if not isinstance(item, dict):
                continue
            predicate = item.get("predicate")
            if not isinstance(predicate, str) or not predicate:
                continue
            value_type = str(item.get("value_type") or "unknown")
            sensitivity = str(item.get("sensitivity") or "normal")
            count = item.get("count")
            count_text = str(count) if isinstance(count, int) else "?"
            formatted.append(
                f"{predicate}({value_type}, {sensitivity}, count={count_text})"
            )
        return formatted

    @staticmethod
    def _format_knowledge_item_inventory(
        properties: Any,
        relations: Any,
    ) -> list[str]:
        items: list[Any] = []
        if isinstance(properties, list):
            items.extend(properties)
        if isinstance(relations, list):
            items.extend(relations)
        by_predicate: dict[str, dict[str, Any]] = {}
        for item in items:
            if not isinstance(item, dict):
                continue
            predicate = item.get("key") or item.get("relation_type")
            if not isinstance(predicate, str) or not predicate:
                continue
            entry = by_predicate.setdefault(
                predicate,
                {
                    "predicate": predicate,
                    "value_type": item.get("value_type") or "entity_ref",
                    "sensitivity": item.get("sensitivity") or "normal",
                    "count": 0,
                },
            )
            entry["count"] += 1
            if item.get("sensitivity") in {"secret", "private"}:
                entry["sensitivity"] = item["sensitivity"]
        return DeterministicTurnProjector._format_predicate_inventory(
            sorted(by_predicate.values(), key=lambda item: item["predicate"])
        )

    def _summarize_remember_graph(self, content_text: str, *, status: str) -> str:
        try:
            payload = json.loads(content_text)
        except json.JSONDecodeError:
            if status == "failed":
                return (
                    "remember_graph failed; "
                    f"error_preview={self._error_preview(content_text)!r}."
                )
            return (
                "remember_graph succeeded; knowledge write result omitted from "
                "history. Re-run the tool if exact output is needed."
            )
        if not isinstance(payload, dict):
            return (
                "remember_graph succeeded; knowledge write result omitted from "
                "history. Re-run the tool if exact output is needed."
            )

        result_status = str(payload.get("status") or status)
        counts = self._format_counts(payload.get("summary"))
        entities = self._format_graph_entity_inventory(payload.get("entities"))
        writes = self._format_graph_write_inventory(
            payload.get("results"), payload.get("delete_results")
        )
        details = [
            f"remember_graph {result_status}",
            f"summary={counts}" if counts else "",
            f"entities={entities}" if entities else "",
            f"predicates={writes}" if writes else "",
        ]
        text = "; ".join(part for part in details if part)
        return (
            f"{text}; fact values omitted from history because Knowledge Store "
            "is the source of truth for structured facts."
        )

    def _summarize_confirm_knowledge_write(
        self, content_text: str, *, status: str
    ) -> str:
        try:
            payload = json.loads(content_text)
        except json.JSONDecodeError:
            if status == "failed":
                return (
                    "confirm_knowledge_write failed; "
                    f"error_preview={self._error_preview(content_text)!r}."
                )
            return (
                "confirm_knowledge_write succeeded; knowledge write result "
                "omitted from history. Re-run the tool if exact output is needed."
            )
        if not isinstance(payload, dict):
            return (
                "confirm_knowledge_write succeeded; knowledge write result "
                "omitted from history. Re-run the tool if exact output is needed."
            )

        result_status = str(payload.get("status") or status)
        predicate = payload.get("predicate")
        sensitivity = str(payload.get("sensitivity") or "normal")
        value_type = (
            "entity_ref" if payload.get("object_entity_id") else "literal"
        )
        predicate_text = (
            f"{predicate}({value_type}, {sensitivity})"
            if isinstance(predicate, str) and predicate
            else "unknown"
        )
        return (
            f"confirm_knowledge_write {result_status}; predicate={predicate_text}; "
            "fact value omitted from history because Knowledge Store is the "
            "source of truth for structured facts."
        )

    @staticmethod
    def _format_counts(value: Any) -> str:
        if not isinstance(value, dict):
            return ""
        parts = [
            f"{key}={count}"
            for key, count in sorted(value.items())
            if isinstance(key, str) and isinstance(count, int)
        ]
        return "{" + ", ".join(parts) + "}" if parts else ""

    @staticmethod
    def _format_graph_entity_inventory(value: Any) -> list[str]:
        if not isinstance(value, list):
            return []
        counts: dict[str, int] = {}
        for item in value:
            if not isinstance(item, dict):
                continue
            status = str(item.get("status") or "unknown")
            entity = item.get("entity")
            entity_type = "unknown"
            if isinstance(entity, dict) and isinstance(entity.get("entity_type"), str):
                entity_type = entity["entity_type"]
            key = f"{entity_type}:{status}"
            counts[key] = counts.get(key, 0) + 1
        return [
            f"{key} x{count}" if count > 1 else key
            for key, count in sorted(counts.items())
        ]

    @staticmethod
    def _format_graph_write_inventory(results: Any, delete_results: Any) -> list[str]:
        entries: list[Any] = []
        if isinstance(results, list):
            entries.extend(results)
        if isinstance(delete_results, list):
            entries.extend(delete_results)

        counts: dict[tuple[str, str, str, str], int] = {}
        for item in entries:
            if not isinstance(item, dict):
                continue
            predicate = item.get("predicate")
            if not isinstance(predicate, str) or not predicate:
                continue
            status = str(item.get("status") or "unknown")
            sensitivity = str(item.get("sensitivity") or "normal")
            input_payload = item.get("input")
            has_object_input = (
                isinstance(input_payload, dict) and "object" in input_payload
            )
            value_type = (
                "entity_ref"
                if item.get("object_entity_id") or has_object_input
                else "literal"
            )
            key = (predicate, value_type, sensitivity, status)
            counts[key] = counts.get(key, 0) + 1

        return [
            f"{predicate}({value_type}, {sensitivity}, {status}, count={count})"
            for (predicate, value_type, sensitivity, status), count in sorted(
                counts.items()
            )
        ]

    def _skill_name_from_command(self, command: str) -> str | None:
        match = self._SKILL_SCRIPT_RE.search(command)
        return match.group(1) if match else None

    @staticmethod
    def _looks_like_failure(content: str) -> bool:
        text = content.lstrip()
        return (
            text.startswith("COMMAND FAILED")
            or text.startswith("ERROR:")
            or text.startswith("Error:")
        )

    @staticmethod
    def _shorten(text: str, limit: int) -> str:
        if len(text) <= limit:
            return text
        return text[:limit].rstrip() + "..."

    def _error_preview(self, content: str, limit: int = 360) -> str:
        lines = [line.rstrip() for line in content.strip().splitlines()]
        if not lines:
            return ""
        useful_lines = [
            line
            for line in lines
            if line
            and not line.startswith("Traceback (most recent call last)")
            and not re.match(r'\s*File ".+", line \d+', line)
        ]
        preview = "\n".join(useful_lines[:6] or lines[:6])
        return self._shorten(preview, limit)

    @staticmethod
    def _plain_message(message: dict[str, Any]) -> dict[str, Any]:
        plain = dict(message)
        plain.pop("tool_calls", None)
        plain.pop("tool_call_id", None)
        plain.pop("name", None)
        return plain

    def _prefix_tool_summary(
        self, message: dict[str, Any], summaries: list[str]
    ) -> dict[str, Any]:
        content = message.get("content")
        if not isinstance(content, str):
            return message
        return {
            **message,
            "content": f"{self._format_tool_summary(summaries)}\n\n{content}",
        }

    @staticmethod
    def _format_tool_summary(summaries: list[str]) -> str:
        return f"[Tool summary: {'; '.join(summaries)}]"

    @staticmethod
    def _append_message(
        messages: list[dict[str, Any]], message: dict[str, Any]
    ) -> None:
        content = message.get("content")
        if message.get("role") == "assistant" and not content:
            return
        if (
            messages
            and messages[-1].get("role") == message.get("role") == "assistant"
            and isinstance(messages[-1].get("content"), str)
            and isinstance(content, str)
        ):
            messages[-1]["content"] = f"{messages[-1]['content']}\n\n{content}"
            return
        messages.append(message)
