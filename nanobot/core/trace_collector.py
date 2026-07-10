"""Helpers for building turn-scoped debug traces."""

from __future__ import annotations

import dataclasses
import json
import re
from typing import TYPE_CHECKING, Any

from nanobot.core.contracts import (
    MemoryItem,
    MemoryRetrievalPlan,
    QuerySketch,
    ReferenceSearchPlan,
    ReferenceSnippet,
    TurnIngestStats,
)
from nanobot.core.runtime_events import RuntimeEvent
from nanobot.core.runtime_messages import MessageNormalizer
from nanobot.core.runtime_request import RuntimeRequest
from nanobot.core.turn_trace import TurnTrace
from nanobot.providers.base import LLMResponse, ToolCallRequest

if TYPE_CHECKING:
    from nanobot.agent.query_preflight import PreparedQueryTurn
    from nanobot.agent.runtime_router import RouteDecision


def _preview_text(value: str, *, limit: int = 160) -> str:
    if len(value) <= limit:
        return value
    return value[:limit] + "..."


def _preview_value(value: Any, *, limit: int = 240) -> str:
    if isinstance(value, str):
        return _preview_text(value, limit=limit)
    try:
        rendered = json.dumps(value, ensure_ascii=False, default=str)
    except TypeError:
        rendered = repr(value)
    return _preview_text(rendered, limit=limit)


def _json_safe(value: Any) -> Any:
    """Return a JSON-friendly copy, stringifying unusual provider payload values."""
    return json.loads(json.dumps(value, ensure_ascii=False, default=str))


_MEMORY_RESULT_COUNT_RE = re.compile(r"Found\s+(\d+)\s+memor(?:y|ies)", re.I)
_RETRIEVAL_TOOL_STORES = {
    "search_knowledge": "knowledge",
    "search_memory": "memory",
}


def _json_object(value: Any) -> dict[str, Any] | None:
    """Parse a tool result only when it is a JSON object."""
    if isinstance(value, dict):
        return value
    if not isinstance(value, str):
        return None
    try:
        parsed = json.loads(value)
    except json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, dict) else None


def _list_count(value: Any) -> int:
    return len(value) if isinstance(value, list) else 0


def _build_retrieval_trace_entry(
    *,
    iteration: int,
    tool_call: ToolCallRequest,
    duration_ms: float,
    result: Any | None,
    error: str | None,
) -> dict[str, Any] | None:
    """Build a compact retrieval trace record for the two agent search tools."""
    store = _RETRIEVAL_TOOL_STORES.get(tool_call.name)
    if store is None:
        return None

    entry: dict[str, Any] = {
        "iteration": iteration,
        "tool_call_id": tool_call.id,
        "tool_name": tool_call.name,
        "store": store,
        "duration_ms": round(duration_ms, 2),
        "ok": error is None,
    }
    query = tool_call.arguments.get("query")
    if isinstance(query, str) and query:
        entry["query"] = query

    if tool_call.name == "search_knowledge":
        for field in ("entity_type", "subject_entity_id"):
            value = tool_call.arguments.get(field)
            if isinstance(value, str) and value:
                entry[field] = value
        predicates = tool_call.arguments.get("predicates")
        if isinstance(predicates, list):
            entry["predicates"] = [
                predicate for predicate in predicates if isinstance(predicate, str)
            ]

    if error is not None:
        entry["status"] = "error"
        entry["error"] = _preview_text(error)
        return entry

    if tool_call.name == "search_memory":
        result_text = result if isinstance(result, str) else ""
        if result_text.startswith("Error:"):
            entry["status"] = "error"
        elif result_text.startswith("No memories found."):
            entry["status"] = "not_found"
            entry["hit_count"] = 0
        else:
            match = _MEMORY_RESULT_COUNT_RE.search(result_text)
            entry["status"] = "ok" if match is not None else "unknown"
            if match is not None:
                entry["hit_count"] = int(match.group(1))
        return entry

    payload = _json_object(result)
    if payload is None:
        entry["status"] = "error" if isinstance(result, str) and result.startswith("Error:") else "unknown"
        return entry

    entry["status"] = str(payload.get("status") or "unknown")
    entity_count = _list_count(payload.get("entities"))
    property_count = _list_count(payload.get("properties"))
    relation_count = _list_count(payload.get("relations"))
    search_result_count = _list_count(payload.get("search_results"))
    entry["entity_count"] = entity_count
    entry["property_count"] = property_count
    entry["relation_count"] = relation_count
    entry["hit_count"] = (
        search_result_count if search_result_count else property_count + relation_count
    )
    return entry


def _serialize_memory_retrieval_plan(
    plan: MemoryRetrievalPlan | None,
) -> dict[str, Any] | None:
    if plan is None:
        return None
    return {
        "mode": plan.mode,
        "top_k": plan.top_k,
        "metadata": dict(plan.metadata),
    }


def _serialize_memory_items(items: list[MemoryItem]) -> list[dict[str, Any]]:
    return [
        {
            "text": item.text,
            "tier": item.tier,
            "id": item.id,
            "score": item.score,
            "source": item.source,
            "metadata": dict(item.metadata),
        }
        for item in items
    ]


def _serialize_query_sketch(sketch: QuerySketch | None) -> dict[str, Any] | None:
    if sketch is None:
        return None
    return {
        "knowledge_scope": sketch.knowledge_scope,
        "evidence_mode": sketch.evidence_mode,
        "view_hint": sketch.view_hint,
        "reasoning_hint": sketch.reasoning_hint,
        "entity_kind": sketch.entity_kind,
        "selector_kind": sketch.selector_kind,
        "external_fact_kind": sketch.external_fact_kind,
        "temporal_scope": sketch.temporal_scope,
        "internal_resolution_required": sketch.internal_resolution_required,
        "parser_confidence": sketch.parser_confidence,
        "routing_confidence": sketch.routing_confidence,
        "metadata": dict(sketch.metadata),
    }


def _serialize_reference_search_plan(
    plan: ReferenceSearchPlan | None,
) -> dict[str, Any] | None:
    if plan is None:
        return None
    return {
        "level": plan.level,
        "knowledge_scope": plan.knowledge_scope,
        "source_types": list(plan.source_types),
        "query_text": plan.query_text,
        "query_mode": plan.query_mode,
        "reason": plan.reason,
        "metadata": dict(plan.metadata),
    }


def _serialize_reference_snippets(
    items: list[ReferenceSnippet],
) -> list[dict[str, Any]]:
    return [
        {
            "text": item.text,
            "source_type": item.source_type,
            "source_ref": item.source_ref,
            "title": item.title,
            "timestamp": item.timestamp,
            "exact": item.exact,
            "metadata": dict(item.metadata),
        }
        for item in items
    ]


class TraceCollector:
    """Accumulate structured debug trace data for a single turn."""

    def __init__(self, request: RuntimeRequest, *, enabled: bool) -> None:
        self.enabled = enabled
        self._trace = TurnTrace(
            session_key=request.session_key,
            channel=request.channel,
            chat_id=request.chat_id,
            turn_id=request.turn_id,
            trace_id=request.trace_id,
        )
        if self.enabled:
            self.record_request(request)

    def record_request(self, request: RuntimeRequest) -> None:
        """Record normalized request details."""
        if not self.enabled:
            return
        self._trace.request = {
            "sender_id": request.sender_id,
            "message_id": request.message_id,
            "content": request.content,
            "media": list(request.media),
            "media_count": len(request.media),
            "client_timezone": request.client_timezone,
            "client_location": request.client_location,
            "client_input_mode": request.client_input_mode,
            "turn_id": request.turn_id,
            "trace_id": request.trace_id,
            "debug_mode": request.debug_mode,
            "seq": request.seq,
            "timestamp": request.timestamp.isoformat(),
            "is_system": request.is_system,
        }
        self._trace.request_summary = _preview_text(request.content)

    def record_routing(
        self, decision: "RouteDecision", *, executed: bool = False
    ) -> None:
        """Record the Stage-0 runtime router decision (see design §11)."""
        if not self.enabled:
            return
        self._trace.routing = {
            "turn_id": self._trace.turn_id,
            "route_id": decision.route_id,
            "mode": "shadow" if decision.shadow else "enabled",
            "stage": "pre_preflight",
            "path": decision.path,
            "intents": list(decision.intents),
            "normalized_text": decision.normalized_text,
            "reasons": list(decision.reasons),
            "matched_rules": list(decision.matched_rules),
            "blocked_reasons": list(decision.blocked_reasons),
            "executed": executed,
            "latency_ms": decision.latency_ms,
            "rule_engine_version": decision.rule_engine_version,
        }

    def record_preflight(self, prepared_turn: PreparedQueryTurn) -> None:
        """Record the prepared query turn and initial model context."""
        if not self.enabled:
            return
        runtime_messages = MessageNormalizer.to_message_dicts(
            prepared_turn.runtime_messages
        )
        provider_messages = MessageNormalizer.to_provider_messages(
            prepared_turn.runtime_messages
        )
        self._trace.preflight = {
            "history_count": len(prepared_turn.history),
            "history_messages": [dict(message) for message in prepared_turn.history],
            "query_sketch": _serialize_query_sketch(prepared_turn.query_sketch),
            "memory_retrieval_plan": _serialize_memory_retrieval_plan(
                prepared_turn.memory_retrieval_plan
            ),
            "external_memory_count": len(prepared_turn.external_memory),
            "external_memory_items": _serialize_memory_items(
                prepared_turn.external_memory
            ),
            "reference_search_plan": _serialize_reference_search_plan(
                prepared_turn.reference_search_plan
            ),
            "reference_snippet_count": len(prepared_turn.reference_snippets),
            "reference_snippets": _serialize_reference_snippets(
                prepared_turn.reference_snippets
            ),
            "runtime_message_count": len(prepared_turn.runtime_messages),
            "trace": dataclasses.asdict(prepared_turn.trace),
        }
        self._trace.assembled_context = {
            "runtime_messages": runtime_messages,
            "provider_messages": provider_messages,
            "system_prompt_preview": _preview_text(
                str(runtime_messages[0].get("content", ""))
            )
            if runtime_messages and runtime_messages[0].get("role") == "system"
            else "",
        }

    def record_provider_call(
        self,
        *,
        iteration: int,
        provider_name: str,
        model: str | None,
        max_tokens: int,
        temperature: float,
        reasoning_effort: str | None,
        tool_count: int,
        response: LLMResponse,
        latency_ms: float,
        new_messages: list[dict[str, Any]] | None = None,
        prompt_budget: dict[str, Any] | None = None,
    ) -> None:
        """Record a provider call summary for one loop iteration."""
        if not self.enabled:
            return
        entry: dict[str, Any] = {
            "iteration": iteration,
            "provider": provider_name,
            "model": model,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "reasoning_effort": reasoning_effort,
            "tool_count": tool_count,
            "latency_ms": round(latency_ms, 2),
            "finish_reason": response.finish_reason,
            "usage": dict(response.usage),
            "usage_normalized": dict(response.usage_normalized),
            "tool_call_count": len(response.tool_calls),
            "tool_call_names": [tool_call.name for tool_call in response.tool_calls],
            "content_preview": _preview_text(response.content or ""),
        }
        if new_messages is not None:
            # Only the tool steps appended this turn — the assembled prefix is
            # stored once under ``assembled_context``, not repeated per call.
            entry["provider_payload"] = {
                "new_message_count": len(new_messages),
                "new_messages": _json_safe(new_messages),
            }
        if prompt_budget is not None:
            entry["prompt_budget"] = prompt_budget
        self._trace.provider_calls.append(entry)

    def record_tool_step(
        self,
        *,
        iteration: int,
        tool_call: ToolCallRequest,
        duration_ms: float,
        result: Any | None = None,
        error: str | None = None,
    ) -> None:
        """Record a tool execution step."""
        if not self.enabled:
            return
        self._trace.tool_steps.append(
            {
                "iteration": iteration,
                "tool_call_id": tool_call.id,
                "tool_name": tool_call.name,
                "arguments": tool_call.arguments,
                "duration_ms": round(duration_ms, 2),
                "ok": error is None,
                "result_preview": _preview_value(result) if error is None else "",
                "error": error or "",
            }
        )
        retrieval = _build_retrieval_trace_entry(
            iteration=iteration,
            tool_call=tool_call,
            duration_ms=duration_ms,
            result=result,
            error=error,
        )
        if retrieval is not None:
            self._trace.retrieval.append(retrieval)

    def record_final_event(self, event: RuntimeEvent) -> None:
        """Record the final runtime event emitted for the turn."""
        if not self.enabled:
            return
        self._trace.final_event = {
            "event_type": event.event_type,
            "content": event.content,
            "media": list(event.media),
            "turn_id": event.turn_id,
            "trace_id": event.trace_id,
            "transcription": event.transcription,
        }
        self._trace.retrieval_summary = {
            "attempt_count": len(self._trace.retrieval),
            "answer_after_retrieval": bool(self._trace.retrieval),
        }
        self._trace.completed = True

    def record_memory_ingest(self, stats: TurnIngestStats) -> None:
        """Record memory queue stats after ingest_turn() completes."""
        if not self.enabled:
            return
        self._trace.memory_ingest = {
            "queue_total": stats.queue_total,
            "compressed_turns": stats.compressed_turns,
            "uncompressed_turns": stats.uncompressed_turns,
            "compression_triggered": stats.compression_triggered,
        }

    def record_error(self, error: str) -> None:
        """Record an error string for the current trace."""
        if not self.enabled:
            return
        self._trace.errors.append(error)

    def build(self) -> TurnTrace | None:
        """Return the finished trace if collection was enabled."""
        if not self.enabled:
            return None
        return self._trace
