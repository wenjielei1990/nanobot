"""Agent tools for reading/writing the personal knowledge backend.

``remember_graph`` records explicit entity declarations plus property/edge facts;
sensitive facts come back needing confirmation, which ``confirm_fact`` finalizes.
The server resolves/creates entities, validates predicates, and enforces storage
policy.
"""

from __future__ import annotations

import json
from typing import Any

from nanobot.agent.context_vars import ctx_message_id, ctx_request_user_id
from nanobot.agent.tools.base import Tool
from nanobot.knowledge.backend import KnowledgeBackend
from nanobot.knowledge.writer import WriteResult

_REMEMBER_GRAPH_DESC = (
    "Record an explicit knowledge graph chosen from the user's current message. "
    "Use this when the user introduces people, places, organizations, providers, "
    "family members, addresses, or relationships among multiple entities. You "
    "decide the entity nodes and relationship/property facts; the backend only "
    "resolves/creates entities, validates predicates/types, and asks for "
    "confirmation on sensitive facts. Pass graph_json as one JSON object string "
    'with optional "predicates", plus "entities", "set", and "delete" patches. Entities use '
    '{"ref":"child","type":"person","name":"Baby Example","aliases":["Baby"]}. '
    "If search_knowledge returned an entity_id for an existing entity, include it "
    "in the entity declaration. If a predicate is not in the catalog, explicitly "
    "declare it in predicates[] with value_type/cardinality/sensitivity and type "
    "metadata before using it. Prefer set.properties and set.relations: "
    '{"entity_ref":"child","key":"profile.name","value":"Baby Example"} '
    "for properties, or "
    '{"subject_ref":"child","relation_type":"healthcare.pediatrician",'
    '"object_ref":"doctor"} for edges. Use delete.properties/delete.relations only '
    "when the user explicitly asks to remove, forget, or correct durable "
    "knowledge. The older facts[] shape is still accepted; "
    "when using facts[], every fact must include predicate_source: use existing "
    "for catalog/search_knowledge predicates, and declared only for predicates "
    "declared in this graph_json. "
    "Do not invent compound predicates like family.child.name; create a child "
    "entity, a family.child edge, and profile.* facts on the child."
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
    if result.status == "deleted":
        return {
            "status": "deleted",
            "predicate": result.predicate,
            "value": result.value,
            "fact_id": result.fact.id if result.fact else None,
            "subject_entity_id": result.fact.subject_entity_id if result.fact else None,
            "object_entity_id": result.fact.object_entity_id if result.fact else None,
            "message": result.message,
        }
    return {"status": result.status, "message": result.message or "Nothing to do."}


def _predicate_inventory(facts: list[Any]) -> list[dict[str, Any]]:
    """Summarize available predicates without exposing fact values."""
    by_predicate: dict[str, dict[str, Any]] = {}
    for fact in facts:
        entry = by_predicate.setdefault(
            fact.predicate,
            {
                "predicate": fact.predicate,
                "value_type": fact.value_type,
                "sensitivity": fact.sensitivity,
                "count": 0,
            },
        )
        entry["count"] += 1
        if fact.sensitivity in {"secret", "private"}:
            entry["sensitivity"] = fact.sensitivity
    return sorted(by_predicate.values(), key=lambda item: item["predicate"])


def _predicate_catalog(backend: KnowledgeBackend, *, limit: int = 80) -> str:
    """Render available predicates compactly for the tool schema."""
    records = backend.list_predicates(include_learned=True, limit=limit)
    if not records:
        return ""
    lines = ["Available predicate keys:"]
    for record in records:
        if record.value_type == "entity_ref":
            shape = f"{','.join(record.subject_types) or '*'} -> {record.object_type or 'entity'}"
        else:
            shape = record.value_type
            if record.values:
                shape = f"{shape}({', '.join(record.values)})"
        tier = "" if record.tier == "curated" else " learned"
        aliases = f"; aliases: {', '.join(record.aliases[:4])}" if record.aliases else ""
        inverse = ""
        if record.inverse_predicate:
            inverse = f"; inverse: {record.inverse_predicate}"
            if record.auto_inverse:
                inverse += " (repair fallback)"
        description = f"; {record.description}" if record.description else ""
        lines.append(
            f"- {record.predicate}: {shape}; {record.cardinality}; "
            f"{record.default_sensitivity}{tier}{aliases}{inverse}{description}"
        )
    return "\n".join(lines)


class RememberGraphTool(Tool):
    """Write explicit entity declarations plus property/edge facts."""

    def __init__(self, backend: KnowledgeBackend) -> None:
        self._backend = backend

    @property
    def name(self) -> str:
        return "remember_graph"

    @property
    def description(self) -> str:
        catalog = _predicate_catalog(self._backend)
        return f"{_REMEMBER_GRAPH_DESC}\n\n{catalog}" if catalog else _REMEMBER_GRAPH_DESC

    @property
    def parameters(self) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "graph_json": {
                    "type": "string",
                    "description": (
                        "A JSON object string with entities plus set/delete patches. "
                        'Optionally include predicates for new predicate declarations. '
                        'Example: {"entities":[{"ref":"child","type":"person",'
                        '"name":"Baby Example"}],"set":{"relations":[{"subject_ref":'
                        '"self","relation_type":"family.child","object_ref":"child"}]}}'
                    ),
                },
            },
            "required": ["graph_json"],
        }

    @staticmethod
    def _declared_predicates(predicates: list[dict[str, Any]]) -> set[str]:
        return {
            str(item.get("predicate") or item.get("key") or "").strip()
            for item in predicates
            if str(item.get("predicate") or item.get("key") or "").strip()
        }

    @staticmethod
    def _predicate_source(
        item: dict[str, Any],
        *,
        predicate: str,
        declared_predicates: set[str],
    ) -> str:
        explicit = item.get("predicate_source") or item.get("predicateSource")
        if explicit:
            return str(explicit)
        return "declared" if predicate in declared_predicates else "existing"

    @classmethod
    def _patch_facts(
        cls,
        parsed: dict[str, Any],
        *,
        predicates: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """Convert entity-card patch syntax into backend graph facts."""
        set_patch = parsed.get("set", {})
        delete_patch = parsed.get("delete", {})
        if set_patch in (None, ""):
            set_patch = {}
        if delete_patch in (None, ""):
            delete_patch = {}
        if not isinstance(set_patch, dict):
            raise ValueError("graph_json.set must be an object")
        if not isinstance(delete_patch, dict):
            raise ValueError("graph_json.delete must be an object")
        if any(set_patch.get(key) for key in ("notes", "narrative_links")):
            raise ValueError(
                "graph_json.set.notes and set.narrative_links are not supported yet"
            )

        declared = cls._declared_predicates(predicates)
        facts: list[dict[str, Any]] = []
        properties = set_patch.get("properties", [])
        relations = set_patch.get("relations", [])
        if not isinstance(properties, list):
            raise ValueError("graph_json.set.properties must be an array")
        if not isinstance(relations, list):
            raise ValueError("graph_json.set.relations must be an array")

        for index, item in enumerate(properties):
            if not isinstance(item, dict):
                raise ValueError(
                    f"graph_json.set.properties[{index}] must be an object"
                )
            subject = item.get("entity_ref") or item.get("subject") or item.get("subject_ref")
            predicate = str(item.get("key") or item.get("predicate") or "").strip()
            if not subject:
                raise ValueError(
                    f"graph_json.set.properties[{index}] is missing 'entity_ref'"
                )
            if not predicate:
                raise ValueError(
                    f"graph_json.set.properties[{index}] is missing 'key'"
                )
            if "value" not in item:
                raise ValueError(
                    f"graph_json.set.properties[{index}] is missing 'value'"
                )
            facts.append({
                "subject": str(subject),
                "predicate": predicate,
                "predicate_source": cls._predicate_source(
                    item,
                    predicate=predicate,
                    declared_predicates=declared,
                ),
                "value": item.get("value"),
            })

        for index, item in enumerate(relations):
            if not isinstance(item, dict):
                raise ValueError(
                    f"graph_json.set.relations[{index}] must be an object"
                )
            subject = item.get("subject_ref") or item.get("subject")
            predicate = str(item.get("relation_type") or item.get("predicate") or "").strip()
            object_ref = item.get("object_ref") or item.get("object")
            if not subject:
                raise ValueError(
                    f"graph_json.set.relations[{index}] is missing 'subject_ref'"
                )
            if not predicate:
                raise ValueError(
                    f"graph_json.set.relations[{index}] is missing 'relation_type'"
                )
            if not object_ref:
                raise ValueError(
                    f"graph_json.set.relations[{index}] is missing 'object_ref'"
                )
            facts.append({
                "subject": str(subject),
                "predicate": predicate,
                "predicate_source": cls._predicate_source(
                    item,
                    predicate=predicate,
                    declared_predicates=declared,
                ),
                "object": str(object_ref),
            })

        return facts

    @staticmethod
    def _patch_deletes(parsed: dict[str, Any]) -> list[dict[str, Any]]:
        """Convert delete patch syntax into backend graph delete items."""
        delete_patch = parsed.get("delete", {})
        if delete_patch in (None, ""):
            delete_patch = {}
        if not isinstance(delete_patch, dict):
            raise ValueError("graph_json.delete must be an object")
        if any(delete_patch.get(key) for key in ("notes", "narrative_links")):
            raise ValueError(
                "graph_json.delete.notes and delete.narrative_links are not supported yet"
            )

        deletes: list[dict[str, Any]] = []
        properties = delete_patch.get("properties", [])
        relations = delete_patch.get("relations", [])
        if not isinstance(properties, list):
            raise ValueError("graph_json.delete.properties must be an array")
        if not isinstance(relations, list):
            raise ValueError("graph_json.delete.relations must be an array")

        for index, item in enumerate(properties):
            if not isinstance(item, dict):
                raise ValueError(
                    f"graph_json.delete.properties[{index}] must be an object"
                )
            subject = item.get("entity_ref") or item.get("subject") or item.get("subject_ref")
            predicate = str(item.get("key") or item.get("predicate") or "").strip()
            if not subject:
                raise ValueError(
                    f"graph_json.delete.properties[{index}] is missing 'entity_ref'"
                )
            if not predicate:
                raise ValueError(
                    f"graph_json.delete.properties[{index}] is missing 'key'"
                )
            delete_item = {
                "subject": str(subject),
                "predicate": predicate,
            }
            if "value" in item:
                delete_item["value"] = item.get("value")
            deletes.append(delete_item)

        for index, item in enumerate(relations):
            if not isinstance(item, dict):
                raise ValueError(
                    f"graph_json.delete.relations[{index}] must be an object"
                )
            subject = item.get("subject_ref") or item.get("subject")
            predicate = str(item.get("relation_type") or item.get("predicate") or "").strip()
            object_ref = item.get("object_ref") or item.get("object")
            if not subject:
                raise ValueError(
                    f"graph_json.delete.relations[{index}] is missing 'subject_ref'"
                )
            if not predicate:
                raise ValueError(
                    f"graph_json.delete.relations[{index}] is missing 'relation_type'"
                )
            delete_item = {
                "subject": str(subject),
                "predicate": predicate,
            }
            if object_ref:
                delete_item["object"] = str(object_ref)
            deletes.append(delete_item)

        return deletes

    @staticmethod
    def _parse_graph(
        *,
        graph_json: str | None = None,
        graph: dict[str, Any] | None = None,
    ) -> tuple[
        list[dict[str, Any]],
        list[dict[str, Any]],
        list[dict[str, Any]],
        list[dict[str, Any]],
    ]:
        """Parse agent-facing JSON-string input while preserving internal dict calls."""
        parsed: Any
        if graph is not None:
            parsed = graph
        else:
            if not graph_json or not graph_json.strip():
                raise ValueError("graph_json must be a non-empty JSON object string")
            parsed = json.loads(graph_json)

        if not isinstance(parsed, dict):
            raise ValueError("graph_json must decode to an object")
        predicates = parsed.get("predicates", [])
        entities = parsed.get("entities", [])
        legacy_facts = parsed.get("facts", [])
        if not isinstance(predicates, list):
            raise ValueError("graph_json.predicates must be an array")
        if not isinstance(entities, list):
            raise ValueError("graph_json.entities must be an array")
        if not isinstance(legacy_facts, list):
            raise ValueError("graph_json.facts must be an array")
        facts = list(legacy_facts)
        deletes: list[dict[str, Any]] = []
        if "set" in parsed or "delete" in parsed:
            facts.extend(
                RememberGraphTool._patch_facts(parsed, predicates=predicates)
            )
            deletes.extend(RememberGraphTool._patch_deletes(parsed))
        for index, item in enumerate(predicates):
            if not isinstance(item, dict):
                raise ValueError(f"graph_json.predicates[{index}] must be an object")
            if "predicate" not in item and "key" not in item:
                raise ValueError(
                    f"graph_json.predicates[{index}] is missing 'predicate'"
                )
        for index, item in enumerate(entities):
            if not isinstance(item, dict):
                raise ValueError(f"graph_json.entities[{index}] must be an object")
            for key in ("ref", "type"):
                if key not in item:
                    raise ValueError(f"graph_json.entities[{index}] is missing {key!r}")
        for index, item in enumerate(facts):
            if not isinstance(item, dict):
                raise ValueError(f"graph_json.facts[{index}] must be an object")
            if "subject" not in item:
                raise ValueError(f"graph_json.facts[{index}] is missing 'subject'")
            if "predicate" not in item and "key" not in item:
                raise ValueError(
                    f"graph_json.facts[{index}] is missing 'predicate'"
                )
            if "predicate_source" not in item and "predicateSource" not in item:
                raise ValueError(
                    f"graph_json.facts[{index}] is missing 'predicate_source'"
                )
            if "value" not in item and "object" not in item:
                raise ValueError(
                    f"graph_json.facts[{index}] must include value or object"
                )
        for index, item in enumerate(deletes):
            if not isinstance(item, dict):
                raise ValueError(f"graph_json.delete item {index} must be an object")
            if "subject" not in item:
                raise ValueError(f"graph_json.delete item {index} is missing 'subject'")
            if "predicate" not in item and "key" not in item:
                raise ValueError(
                    f"graph_json.delete item {index} is missing 'predicate'"
                )
        return predicates, entities, facts, deletes

    async def execute(
        self,
        graph_json: str | None = None,
        graph: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> str:
        del kwargs
        try:
            predicates, entities, facts, deletes = self._parse_graph(
                graph_json=graph_json,
                graph=graph,
            )
        except (TypeError, ValueError, json.JSONDecodeError) as exc:
            return f"Error: Invalid graph_json for remember_graph: {exc}"

        request_user_id = ctx_request_user_id.get()
        source_item_id = ctx_message_id.get()
        result = self._backend.remember_graph(
            predicates=predicates,
            entities=entities,
            facts=facts,
            deletes=deletes,
            request_user_id=request_user_id,
            source_item_id=source_item_id,
        )

        counts: dict[str, int] = {}
        fact_results = []
        for index, (fact, write_result) in enumerate(zip(facts, result.facts, strict=False)):
            payload = _write_result_payload(write_result)
            counts[payload["status"]] = counts.get(payload["status"], 0) + 1
            fact_results.append({
                "index": index,
                "input": {
                    "subject": fact.get("subject", ""),
                    "predicate": fact.get("predicate") or fact.get("key") or "",
                    "predicate_source": (
                        fact.get("predicate_source") or fact.get("predicateSource") or ""
                    ),
                    "value": fact.get("value"),
                    "object": fact.get("object"),
                },
                **payload,
            })
        delete_results = []
        for index, (delete, write_result) in enumerate(
            zip(deletes, result.deletes, strict=False)
        ):
            payload = _write_result_payload(write_result)
            counts[payload["status"]] = counts.get(payload["status"], 0) + 1
            delete_results.append({
                "index": index,
                "input": {
                    "subject": delete.get("subject", ""),
                    "predicate": delete.get("predicate") or delete.get("key") or "",
                    "value": delete.get("value"),
                    "object": delete.get("object"),
                },
                **payload,
            })

        if counts.get("needs_confirmation"):
            status = "needs_confirmation"
            message = "Ask the user to confirm the sensitive facts, then call confirm_fact."
        elif counts.get("needs_clarification"):
            status = "partial" if counts.get("written") else "needs_clarification"
            message = "Some graph facts need clarification before they can be saved."
        elif counts.get("written"):
            status = "written"
            message = "Graph facts saved."
        elif counts.get("deleted"):
            status = "deleted"
            message = "Graph facts deleted."
        else:
            status = "noop"
            message = "No graph facts were saved."

        entity_payloads = [entity.to_dict() for entity in result.entities]
        predicate_payloads = [predicate.to_dict() for predicate in result.predicates]
        entity_errors = [
            entity for entity in entity_payloads if entity.get("status") != "resolved"
        ]
        predicate_errors = [
            predicate
            for predicate in predicate_payloads
            if predicate.get("status") not in {"created", "existing", "unused"}
        ]
        if entity_errors or predicate_errors:
            if status in {"written", "needs_confirmation"}:
                status = "partial"
            elif status == "noop":
                status = "needs_clarification"
            message = (
                "Some predicates or entities need clarification before all graph "
                "facts can be saved."
            )

        return _json({
            "status": status,
            "summary": counts,
            "message": message,
            "predicates": predicate_payloads,
            "entities": entity_payloads,
            "results": fact_results,
            "delete_results": delete_results,
        })


class ConfirmFactTool(Tool):
    """Finalize a fact that ``remember_graph`` flagged as needing confirmation."""

    def __init__(self, backend: KnowledgeBackend) -> None:
        self._backend = backend

    @property
    def name(self) -> str:
        return "confirm_fact"

    @property
    def description(self) -> str:
        return (
            "Confirm and save a sensitive fact that a remember_graph result item "
            "returned as needing confirmation. Only call after the user has agreed."
        )

    @property
    def parameters(self) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "confirmation_id": {
                    "type": "string",
                    "description": "The confirmation_id from the remember_graph result item.",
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


class GetEntityCardTool(Tool):
    """Fetch one current-view entity card by entity id."""

    def __init__(self, backend: KnowledgeBackend) -> None:
        self._backend = backend

    @property
    def name(self) -> str:
        return "get_entity_card"

    @property
    def description(self) -> str:
        return (
            "Fetch the current knowledge card for one entity_id. Use after "
            "search_knowledge when updating an existing person/place/organization, "
            "so you can inspect current properties and relations before writing a "
            "remember_graph set/delete patch. Default hides private/secret facts; "
            "set include_sensitive=true only when the user asks for or confirms "
            "sensitive details."
        )

    @property
    def parameters(self) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "entity_id": {
                    "type": "string",
                    "description": "Stable entity id returned by search_knowledge.",
                },
                "include_sensitive": {
                    "type": "boolean",
                    "description": "Whether to include private/secret properties and relations. Default false.",
                },
            },
            "required": ["entity_id"],
        }

    async def execute(
        self,
        entity_id: str | None = None,
        include_sensitive: bool = False,
        **kwargs: Any,
    ) -> str:
        del kwargs
        entity_id = (entity_id or "").strip()
        if not entity_id:
            return _json({
                "status": "error",
                "message": "entity_id is required.",
            })
        card = self._backend.get_entity_card(
            entity_id=entity_id,
            request_user_id=ctx_request_user_id.get(),
            include_sensitive=include_sensitive,
        )
        if card is None:
            return _json({
                "status": "not_found",
                "entity_id": entity_id,
                "message": "No active entity found for entity_id.",
            })
        return _json({
            "status": "ok",
            "entity_card": card.to_dict(),
        })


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
            "for transient memories or current external facts like weather/time. "
            "Results include entity_id; pass it into remember_graph when updating "
            "or adding facts to a specific existing entity. When exactly one "
            "entity matches and you need to update it, call get_entity_card next "
            "to inspect its current card before writing. "
            "If the result status is predicate_not_found, inspect "
            "available_predicates and retry with a relevant predicate or without "
            "a predicate filter."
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
        canonical_predicates = [self._backend.resolve_predicate(p)[0] for p in predicates]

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

        if not include_sensitive and canonical_predicates and (
            fact_subject_id is not None or not query
        ):
            predicate_sensitivity = {
                record.predicate: record.default_sensitivity
                for record in self._backend.list_predicates(include_learned=True, limit=500)
            }
            include_sensitive = any(
                predicate_sensitivity.get(predicate) in {"private", "secret"}
                for predicate in canonical_predicates
            )

        should_list_facts = fact_subject_id is not None or (
            not query and bool(canonical_predicates)
        )
        facts = self._backend.list_facts(
            subject_entity_id=fact_subject_id,
            predicates=canonical_predicates or None,
            request_user_id=request_user_id,
            include_sensitive=include_sensitive,
            limit=limit,
        ) if should_list_facts else []

        status = "ok"
        available_predicates = []
        message = None
        if query and not entities and not facts:
            status = "not_found"
        elif query and len(entities) > 1 and fact_subject_id is None:
            status = "candidates"
        elif canonical_predicates and fact_subject_id is not None and not facts:
            inventory_facts = self._backend.list_facts(
                subject_entity_id=fact_subject_id,
                predicates=None,
                request_user_id=request_user_id,
                include_sensitive=True,
                limit=20,
            )
            available_predicates = _predicate_inventory(inventory_facts)
            status = "predicate_not_found"
            message = (
                "Entity found, but no facts matched the requested predicates. "
                "Use available_predicates to choose a better predicate or retry "
                "without a predicate filter."
            )

        payload = {
            "status": status,
            "entities": [entity.to_dict() for entity in entities],
            "facts": [fact.to_dict() for fact in facts],
        }
        if canonical_predicates:
            payload["requested_predicates"] = predicates
            payload["resolved_predicates"] = canonical_predicates
        if available_predicates:
            payload["available_predicates"] = available_predicates
        if len(entities) == 1:
            payload["next_step"] = {
                "tool": "get_entity_card",
                "arguments": {
                    "entity_id": entities[0].entity_id,
                    "include_sensitive": include_sensitive,
                },
                "reason": (
                    "Fetch the current entity card before updating this entity."
                ),
            }
        if message:
            payload["message"] = message
        return _json(payload)
