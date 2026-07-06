"""Agent tools for reading/writing the personal knowledge backend.

``remember_facts`` records one or more durable personal/household facts; sensitive
facts come back needing confirmation, which ``confirm_fact`` finalizes. The tool
description
is intentionally minimal (the full predicate guide is loaded on demand, not kept
in every prompt); the server resolves/normalizes/validates.
"""

from __future__ import annotations

import json
from typing import Any

from nanobot.agent.context_vars import ctx_message_id, ctx_request_user_id
from nanobot.agent.tools.base import Tool
from nanobot.knowledge.backend import KnowledgeBackend
from nanobot.knowledge.writer import WriteResult

_REMEMBER_FACTS_DESC = (
    "Record one or more durable personal or household facts the user explicitly "
    "states (home location, a preference, a family member, a contact, a birthday). "
    "Put each clear fact as one {subject, key, value} item — a single fact is a "
    "one-item list, e.g. {subject:'home', key:'address.city', value:'Santa Clara'} "
    "or {subject:'self', key:'preferences.temperature_unit', value:'celsius'}. "
    "Prefer existing dotted keys. Do NOT include guesses, transient facts "
    "(current weather/time/traffic/locations), or anything merely implied. "
    "Sensitive facts (address, phone, email) come back needing confirmation — ask "
    "the user, then call confirm_fact. If you're unsure which keys to use or how "
    "to model a relationship (address, residence, work, family), read the "
    "'knowledge-facts' skill first."
)


def _json(data: dict[str, Any]) -> str:
    return json.dumps(data, ensure_ascii=False)


def _write_result_payload(result: WriteResult) -> dict[str, Any]:
    if result.status == "written":
        return {
            "status": "written",
            "predicate": result.predicate,
            "value": result.value,
            "fact_id": result.fact.id if result.fact else None,
            "subject_entity_id": result.fact.subject_entity_id if result.fact else None,
            "object_entity_id": result.fact.object_entity_id if result.fact else None,
            "sensitivity": result.fact.sensitivity if result.fact else None,
        }
    if result.status == "needs_confirmation":
        return {
            "status": "needs_confirmation",
            "predicate": result.predicate,
            "value": result.value,
            "confirmation_id": result.pending_id,
            "message": "Ask the user to confirm before saving.",
        }
    if result.status == "needs_clarification":
        return {
            "status": "needs_clarification",
            "predicate": result.predicate,
            "value": result.value,
            "message": result.message,
        }
    return {"status": result.status, "message": result.message or "Nothing to do."}


class RememberFactsTool(Tool):
    """Write multiple typed facts to the knowledge store."""

    def __init__(self, backend: KnowledgeBackend) -> None:
        self._backend = backend

    @property
    def name(self) -> str:
        return "remember_facts"

    @property
    def description(self) -> str:
        return _REMEMBER_FACTS_DESC

    @property
    def parameters(self) -> dict[str, Any]:
        fact_schema = {
            "type": "object",
            "properties": {
                "subject": {
                    "type": "string",
                    "description": "Whose/what the fact is about: self, home, "
                    "a person's name, or an existing entity.",
                },
                "key": {
                    "type": "string",
                    "description": "The dotted fact key, e.g. profile.name, "
                    "profile.birth_date, profile.gender, family.child.",
                },
                "value": {
                    "type": "string",
                    "description": "The value; for relationship keys, the target "
                    "entity's name.",
                },
            },
            "required": ["subject", "key", "value"],
        }
        return {
            "type": "object",
            "properties": {
                "facts": {
                    "type": "array",
                    "items": fact_schema,
                    "minItems": 1,
                    "maxItems": 20,
                    "description": "Facts to remember from the current user message.",
                },
            },
            "required": ["facts"],
        }

    async def execute(self, facts: list[dict[str, Any]], **kwargs: Any) -> str:
        del kwargs
        results = []
        counts: dict[str, int] = {}
        request_user_id = ctx_request_user_id.get()
        source_item_id = ctx_message_id.get()
        limited_facts = facts[:20]

        write_results = self._backend.remember_facts(
            facts=limited_facts,
            request_user_id=request_user_id,
            source_item_id=source_item_id,
            limit=20,
        )
        for index, (fact, result) in enumerate(zip(limited_facts, write_results, strict=False)):
            payload = _write_result_payload(result)
            counts[payload["status"]] = counts.get(payload["status"], 0) + 1
            results.append({
                "index": index,
                "input": {
                    "subject": fact.get("subject", ""),
                    "key": fact.get("key", ""),
                    "value": fact.get("value"),
                },
                **payload,
            })

        if counts.get("needs_confirmation"):
            status = "needs_confirmation"
            message = "Ask the user to confirm the sensitive facts, then call confirm_fact."
        elif counts.get("needs_clarification"):
            status = "partial" if counts.get("written") else "needs_clarification"
            message = "Some facts need clarification before they can be saved."
        elif counts.get("written"):
            status = "written"
            message = "Facts saved."
        else:
            status = "noop"
            message = "No facts were saved."

        return _json({
            "status": status,
            "summary": counts,
            "message": message,
            "results": results,
        })


class ConfirmFactTool(Tool):
    """Finalize a fact that ``remember_facts`` flagged as needing confirmation."""

    def __init__(self, backend: KnowledgeBackend) -> None:
        self._backend = backend

    @property
    def name(self) -> str:
        return "confirm_fact"

    @property
    def description(self) -> str:
        return (
            "Confirm and save a sensitive fact that a remember_facts result item "
            "returned as needing confirmation. Only call after the user has agreed."
        )

    @property
    def parameters(self) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "confirmation_id": {
                    "type": "string",
                    "description": "The confirmation_id from the remember_facts result item.",
                }
            },
            "required": ["confirmation_id"],
        }

    async def execute(self, **kwargs: Any) -> str:
        result = self._backend.confirm_fact(
            confirmation_id=str(kwargs.get("confirmation_id", "")),
            request_user_id=ctx_request_user_id.get(),
        )
        payload = _write_result_payload(result)
        if result.status == "noop" and not payload.get("message"):
            payload["message"] = "No pending fact with that id."
        return _json(payload)


class SearchKnowledgeTool(Tool):
    """Search knowledge entities and list matching facts."""

    def __init__(self, backend: KnowledgeBackend) -> None:
        self._backend = backend

    @property
    def name(self) -> str:
        return "search_knowledge"

    @property
    def description(self) -> str:
        return (
            "Search structured personal/household knowledge. Use this when you "
            "need known entities or durable facts such as home/work locations, "
            "family members, contacts, preferences, or addresses. This is not "
            "for transient memories or current external facts like weather/time."
        )

    @property
    def parameters(self) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Entity name/alias or natural label, e.g. home, dad, Costco.",
                },
                "entity_type": {
                    "type": "string",
                    "enum": ["person", "place", "organization", "custom"],
                    "description": "Optional entity type filter.",
                },
                "subject_entity_id": {
                    "type": "string",
                    "description": "Known entity id; when provided, facts are listed directly.",
                },
                "predicates": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional fact predicates to fetch, e.g. address.city.",
                },
                "include_sensitive": {
                    "type": "boolean",
                    "description": "Whether to include private/secret facts. Default false.",
                },
                "limit": {
                    "type": "integer",
                    "description": "Maximum entities/facts to return.",
                    "minimum": 1,
                    "maximum": 20,
                },
            },
        }

    async def execute(
        self,
        query: str | None = None,
        entity_type: str | None = None,
        subject_entity_id: str | None = None,
        predicates: list[str] | None = None,
        include_sensitive: bool = False,
        limit: int = 10,
        **kwargs: Any,
    ) -> str:
        del kwargs
        request_user_id = ctx_request_user_id.get()
        query = (query or "").strip()
        subject_entity_id = (subject_entity_id or "").strip() or None
        limit = max(1, min(int(limit or 10), 20))
        predicates = [p for p in (predicates or []) if p]

        if not query and subject_entity_id is None and not predicates:
            return _json({
                "status": "error",
                "message": "Provide query, subject_entity_id, or predicates.",
            })

        entities = []
        if query:
            entities = self._backend.search_entities(
                query=query,
                entity_types=[entity_type] if entity_type else None,
                request_user_id=request_user_id,
                limit=limit,
            )

        fact_subject_id = subject_entity_id
        if fact_subject_id is None and len(entities) == 1:
            fact_subject_id = entities[0].entity_id

        facts = self._backend.list_facts(
            subject_entity_id=fact_subject_id,
            predicates=predicates or None,
            request_user_id=request_user_id,
            include_sensitive=include_sensitive,
            limit=limit,
        ) if (fact_subject_id is not None or predicates) else []

        status = "ok"
        if query and not entities and not facts:
            status = "not_found"
        elif query and len(entities) > 1 and fact_subject_id is None:
            status = "candidates"

        return _json({
            "status": status,
            "entities": [entity.to_dict() for entity in entities],
            "facts": [fact.to_dict() for fact in facts],
        })
