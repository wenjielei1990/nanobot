"""Agent tools for reading/writing the personal knowledge backend.

``remember_graph`` records explicit type/entity declarations plus
property/relation patches. Secret writes come back needing confirmation, which
``confirm_knowledge_write`` finalizes.
The server resolves/creates entities, validates predicates, and enforces storage
policy.
"""

from __future__ import annotations

import json
from typing import Any

from nanobot.agent.context_vars import ctx_message_id, ctx_request_user_id
from nanobot.agent.tools.base import Tool
from nanobot.knowledge.backend import KnowledgeBackend
from nanobot.knowledge.temporal import canonical_utc
from nanobot.knowledge.writer import WriteResult

_REMEMBER_GRAPH_DESC = (
    "Record an explicit knowledge graph chosen from the user's current message. "
    "Use this when the user introduces people, animals, places, organizations, "
    "vehicles, or another durable entity kind, "
    "family members, addresses, or relationships among multiple entities. You "
    "decide the entity nodes plus relationship/property writes; the backend only "
    "resolves/creates declared entities, validates predicate shape, writes private "
    "knowledge directly, and asks for confirmation only on secret writes. Pass "
    "graph_json as one JSON object string "
    'with optional "entity_types" and "predicates", plus "entities", "set", and '
    '"delete" patches. Declare a new type before using it, for example '
    '{"entity_types":[{"type":"appliance","description":"A household appliance"}]}. '
    "Entities use "
    '{"ref":"child","type":"person","name":"Baby Example","aliases":["Baby"]}. '
    "If search_knowledge returned an entity_id for an existing entity, include it "
    "in the entity declaration. Set/delete endpoints accept only an entity_id, a "
    "ref declared in the same graph, or the reserved self ref; never put a raw "
    "entity name directly in a write. If a predicate is not in the catalog, explicitly "
    "declare it in predicates[] with description, value_type, cardinality, and "
    "sensitivity before using it. Prefer set.properties and set.relations: "
    '{"entity_ref":"child","key":"profile.name","value":"Baby Example"} '
    "for properties, or "
    '{"subject_ref":"child","relation_type":"healthcare.pediatrician",'
    '"object_ref":"doctor"} for edges. Use delete.properties/delete.relations only '
    "when the user explicitly asks to remove, forget, or correct durable "
    "knowledge. Predicate catalog shapes determine placement: string/date/number/json "
    "predicates must go in properties; A -> B predicates are entity_ref relations "
    "and must go in relations. "
    "For a bounded temporary or scheduled fact, add effective_from/effective_to "
    "as RFC 3339 timestamps with explicit UTC offsets; effective_to is required. "
    "Intervals are half-open [effective_from, effective_to). When the user gives "
    "an inclusive end date, use the next local midnight as effective_to; for "
    "example, 'through August 3' ends at August 4 00:00:00 in the user's timezone, "
    "never August 3 23:59:59. "
    "Use an override_id returned by search_knowledge to correct an existing temporal "
    "item, or delete.temporal_overrides with override_id/effective_at to cancel or "
    "end it. Do not use temporal fields for open-ended durable facts. "
    "Do not invent compound predicates like family.child.name; create a child "
    "entity, a family.child relation, and profile.* properties on the child."
)


def _json(data: dict[str, Any]) -> str:
    return json.dumps(data, ensure_ascii=False)


def _entity_endpoint_payload(
    backend: KnowledgeBackend,
    entity_id: str | None,
) -> dict[str, Any] | None:
    if not entity_id:
        return None
    entity = backend.get_entity_result(entity_id)
    return entity.to_dict() if entity is not None else {"entity_id": entity_id}


def _write_result_payload(
    backend: KnowledgeBackend,
    result: WriteResult,
) -> dict[str, Any]:
    if result.status == "written":
        payload = {
            "status": "written",
            "predicate": result.predicate,
            "value": result.value,
            "item_id": result.item.id if result.item else None,
            "subject_entity_id": result.item.subject_entity_id if result.item else None,
            "object_entity_id": result.item.object_entity_id if result.item else None,
            "subject": _entity_endpoint_payload(
                backend,
                result.item.subject_entity_id if result.item else None,
            ),
            "object_entity": _entity_endpoint_payload(
                backend,
                result.item.object_entity_id if result.item else None,
            ),
            "sensitivity": result.item.sensitivity if result.item else None,
        }
        if result.item and result.item.metadata.get("source") == "temporal_override":
            payload.update(
                {
                    "source": "temporal_override",
                    "override_id": result.item.metadata.get("override_id"),
                    "effective_from": result.item.metadata.get("effective_from"),
                    "effective_to": result.item.metadata.get("effective_to"),
                }
            )
        return payload
    if result.status == "needs_confirmation":
        return {
            "status": "needs_confirmation",
            "predicate": result.predicate,
            "value": result.value,
            "subject_entity_id": (
                result.item.subject_entity_id if result.item else None
            ),
            "object_entity_id": (result.item.object_entity_id if result.item else None),
            "subject": _entity_endpoint_payload(
                backend,
                result.item.subject_entity_id if result.item else None,
            ),
            "object_entity": _entity_endpoint_payload(
                backend,
                result.item.object_entity_id if result.item else None,
            ),
            "sensitivity": result.item.sensitivity if result.item else None,
            "confirmation_id": result.pending_id,
            "message": "Ask the user to confirm this secret write before saving.",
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
            "item_id": result.item.id if result.item else None,
            "subject_entity_id": result.item.subject_entity_id if result.item else None,
            "object_entity_id": result.item.object_entity_id if result.item else None,
            "subject": _entity_endpoint_payload(
                backend,
                result.item.subject_entity_id if result.item else None,
            ),
            "object_entity": _entity_endpoint_payload(
                backend,
                result.item.object_entity_id if result.item else None,
            ),
            "message": result.message,
        }
    return {"status": result.status, "message": result.message or "Nothing to do."}


def _predicate_inventory(items: list[Any]) -> list[dict[str, Any]]:
    """Summarize available property/relation keys without exposing values."""
    by_predicate: dict[str, dict[str, Any]] = {}
    for item in items:
        predicate = getattr(item, "key", None) or getattr(item, "relation_type", "")
        entry = by_predicate.setdefault(
            predicate,
            {
                "predicate": predicate,
                "value_type": getattr(item, "value_type", "entity_ref"),
                "sensitivity": item.sensitivity,
                "count": 0,
            },
        )
        entry["count"] += 1
        if item.sensitivity in {"secret", "private"}:
            entry["sensitivity"] = item.sensitivity
    return sorted(by_predicate.values(), key=lambda item: item["predicate"])


def _filter_card_items(
    card: Any | None,
    *,
    predicates: list[str],
) -> tuple[list[Any], list[Any]]:
    """Return properties/relations on a card, optionally filtered by key."""
    if card is None:
        return [], []
    predicate_set = set(predicates)
    properties = [
        item
        for item in card.properties
        if not predicate_set or item.key in predicate_set
    ]
    relations = [
        item
        for item in card.outgoing_relations
        if not predicate_set or item.relation_type in predicate_set
    ]
    return properties, relations


def _predicate_catalog(backend: KnowledgeBackend, *, limit: int = 80) -> str:
    """Render available predicates compactly for the tool schema."""
    records = backend.list_predicates(include_learned=True, limit=limit)
    if not records:
        return ""
    lines = ["Available predicate keys:"]
    for record in records:
        if record.value_type == "entity_ref":
            shape = "entity -> entity"
        else:
            shape = record.value_type
            if record.values:
                shape = f"{shape}({', '.join(record.values)})"
        tier = "" if record.tier == "curated" else " learned"
        aliases = (
            f"; aliases: {', '.join(record.aliases[:4])}" if record.aliases else ""
        )
        inverse = ""
        if record.inverse_predicate:
            inverse = f"; inverse: {record.inverse_predicate}"
            if record.auto_inverse:
                inverse += " (repair fallback)"
        description = f"; {record.description}" if record.description else ""
        examples = (
            f"; examples: {', '.join(record.examples[:2])}" if record.examples else ""
        )
        lines.append(
            f"- {record.predicate}: {shape}; {record.cardinality}; "
            f"{record.default_sensitivity}{tier}{aliases}{inverse}{description}{examples}"
        )
    return "\n".join(lines)


def _entity_type_catalog(backend: KnowledgeBackend, *, limit: int = 80) -> str:
    """Render active entity types for prompt-time semantic selection."""
    records = backend.list_entity_types(include_learned=True, limit=limit)
    if not records:
        return ""
    lines = ["Available entity types:"]
    for record in records:
        tier = "" if record.tier == "curated" else " learned"
        aliases = (
            f"; aliases: {', '.join(record.aliases[:4])}" if record.aliases else ""
        )
        description = f"; {record.description}" if record.description else ""
        lines.append(f"- {record.entity_type}{tier}{aliases}{description}")
    lines.append(
        "For a durable kind not listed above, declare a meaningful lowercase "
        "snake_case type in graph.entity_types before declaring its first entity."
    )
    return "\n".join(lines)


class RememberGraphTool(Tool):
    """Write explicit entity declarations plus property/relation patches."""

    def __init__(self, backend: KnowledgeBackend) -> None:
        self._backend = backend

    @property
    def name(self) -> str:
        return "remember_graph"

    @property
    def description(self) -> str:
        entity_types = _entity_type_catalog(self._backend)
        catalog = _predicate_catalog(self._backend)
        sections = [_REMEMBER_GRAPH_DESC, entity_types, catalog]
        return "\n\n".join(section for section in sections if section)

    @property
    def parameters(self) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "graph_json": {
                    "type": "string",
                    "description": (
                        "A JSON object string with entities plus set/delete patches. "
                        "Optionally include entity_types and predicates declarations. "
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
    def _patch_writes(
        cls,
        parsed: dict[str, Any],
        *,
        predicates: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """Convert entity-card patch syntax into backend graph write items."""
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
        declared = cls._declared_predicates(predicates)
        writes: list[dict[str, Any]] = []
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
            subject = (
                item.get("entity_ref") or item.get("subject") or item.get("subject_ref")
            )
            predicate = str(item.get("key") or item.get("predicate") or "").strip()
            if not subject:
                raise ValueError(
                    f"graph_json.set.properties[{index}] is missing 'entity_ref'"
                )
            if not predicate:
                raise ValueError(f"graph_json.set.properties[{index}] is missing 'key'")
            if "value" not in item:
                raise ValueError(
                    f"graph_json.set.properties[{index}] is missing 'value'"
                )
            write = {
                "kind": "property",
                "subject": str(subject),
                "predicate": predicate,
                "predicate_source": cls._predicate_source(
                    item,
                    predicate=predicate,
                    declared_predicates=declared,
                ),
                "value": item.get("value"),
            }
            for field in ("effective_from", "effective_to", "override_id"):
                if item.get(field) not in (None, ""):
                    write[field] = item.get(field)
            writes.append(write)

        for index, item in enumerate(relations):
            if not isinstance(item, dict):
                raise ValueError(f"graph_json.set.relations[{index}] must be an object")
            subject = item.get("subject_ref") or item.get("subject")
            predicate = str(
                item.get("relation_type") or item.get("predicate") or ""
            ).strip()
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
            write = {
                "kind": "relation",
                "subject": str(subject),
                "predicate": predicate,
                "predicate_source": cls._predicate_source(
                    item,
                    predicate=predicate,
                    declared_predicates=declared,
                ),
                "object": str(object_ref),
            }
            for field in ("effective_from", "effective_to", "override_id"):
                if item.get(field) not in (None, ""):
                    write[field] = item.get(field)
            writes.append(write)

        return writes

    @staticmethod
    def _patch_deletes(parsed: dict[str, Any]) -> list[dict[str, Any]]:
        """Convert delete patch syntax into backend graph delete items."""
        delete_patch = parsed.get("delete", {})
        if delete_patch in (None, ""):
            delete_patch = {}
        if not isinstance(delete_patch, dict):
            raise ValueError("graph_json.delete must be an object")
        deletes: list[dict[str, Any]] = []
        properties = delete_patch.get("properties", [])
        relations = delete_patch.get("relations", [])
        temporal_overrides = delete_patch.get("temporal_overrides", [])
        if not isinstance(properties, list):
            raise ValueError("graph_json.delete.properties must be an array")
        if not isinstance(relations, list):
            raise ValueError("graph_json.delete.relations must be an array")
        if not isinstance(temporal_overrides, list):
            raise ValueError("graph_json.delete.temporal_overrides must be an array")

        for index, item in enumerate(properties):
            if not isinstance(item, dict):
                raise ValueError(
                    f"graph_json.delete.properties[{index}] must be an object"
                )
            subject = (
                item.get("entity_ref") or item.get("subject") or item.get("subject_ref")
            )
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
                "kind": "property",
                "subject": str(subject),
                "predicate": predicate,
            }
            if "value" in item:
                delete_item["value"] = item.get("value")
            deletes.append(delete_item)

        for index, item in enumerate(temporal_overrides):
            if not isinstance(item, dict):
                raise ValueError(
                    f"graph_json.delete.temporal_overrides[{index}] must be an object"
                )
            override_id = str(item.get("override_id") or "").strip()
            if not override_id:
                raise ValueError(
                    f"graph_json.delete.temporal_overrides[{index}] is missing 'override_id'"
                )
            delete_item = {
                "kind": "temporal_override",
                "override_id": override_id,
            }
            if item.get("effective_at") not in (None, ""):
                delete_item["effective_at"] = item.get("effective_at")
            deletes.append(delete_item)

        for index, item in enumerate(relations):
            if not isinstance(item, dict):
                raise ValueError(
                    f"graph_json.delete.relations[{index}] must be an object"
                )
            subject = item.get("subject_ref") or item.get("subject")
            predicate = str(
                item.get("relation_type") or item.get("predicate") or ""
            ).strip()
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
                "kind": "relation",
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
        entity_types = parsed.get("entity_types", [])
        predicates = parsed.get("predicates", [])
        entities = parsed.get("entities", [])
        if not isinstance(entity_types, list):
            raise ValueError("graph_json.entity_types must be an array")
        if not isinstance(predicates, list):
            raise ValueError("graph_json.predicates must be an array")
        if not isinstance(entities, list):
            raise ValueError("graph_json.entities must be an array")
        if "facts" in parsed:
            raise ValueError(
                "graph_json.facts is no longer supported; use set.properties "
                "and set.relations"
            )
        writes: list[dict[str, Any]] = []
        deletes: list[dict[str, Any]] = []
        if "set" in parsed or "delete" in parsed:
            writes.extend(
                RememberGraphTool._patch_writes(parsed, predicates=predicates)
            )
            deletes.extend(RememberGraphTool._patch_deletes(parsed))
        for index, item in enumerate(entity_types):
            if not isinstance(item, dict):
                raise ValueError(f"graph_json.entity_types[{index}] must be an object")
            if "type" not in item and "entity_type" not in item:
                raise ValueError(f"graph_json.entity_types[{index}] is missing 'type'")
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
        for index, item in enumerate(writes):
            if not isinstance(item, dict):
                raise ValueError(f"graph_json set write {index} must be an object")
            if "subject" not in item:
                raise ValueError(f"graph_json set write {index} is missing 'subject'")
            if "predicate" not in item and "key" not in item:
                raise ValueError(f"graph_json set write {index} is missing 'predicate'")
            if "predicate_source" not in item and "predicateSource" not in item:
                raise ValueError(
                    f"graph_json set write {index} is missing 'predicate_source'"
                )
            if "value" not in item and "object" not in item:
                raise ValueError(
                    f"graph_json set write {index} must include value or object"
                )
        for index, item in enumerate(deletes):
            if not isinstance(item, dict):
                raise ValueError(f"graph_json.delete item {index} must be an object")
            if item.get("kind") == "temporal_override":
                if not item.get("override_id"):
                    raise ValueError(
                        f"graph_json.delete item {index} is missing 'override_id'"
                    )
                continue
            if "subject" not in item:
                raise ValueError(f"graph_json.delete item {index} is missing 'subject'")
            if "predicate" not in item and "key" not in item:
                raise ValueError(
                    f"graph_json.delete item {index} is missing 'predicate'"
                )
        return entity_types, predicates, entities, writes, deletes

    async def execute(
        self,
        graph_json: str | None = None,
        graph: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> str:
        del kwargs
        try:
            entity_types, predicates, entities, writes, deletes = self._parse_graph(
                graph_json=graph_json,
                graph=graph,
            )
        except (TypeError, ValueError, json.JSONDecodeError) as exc:
            return f"Error: Invalid graph_json for remember_graph: {exc}"

        request_user_id = ctx_request_user_id.get()
        source_item_id = ctx_message_id.get()
        result = self._backend.remember_graph(
            entity_types=entity_types,
            predicates=predicates,
            entities=entities,
            properties=[item for item in writes if "value" in item],
            relations=[item for item in writes if "object" in item],
            deletes=deletes,
            request_user_id=request_user_id,
            source_item_id=source_item_id,
        )

        counts: dict[str, int] = {}
        write_results = []
        for index, (write, write_result) in enumerate(
            zip(writes, result.writes, strict=False)
        ):
            payload = _write_result_payload(self._backend, write_result)
            counts[payload["status"]] = counts.get(payload["status"], 0) + 1
            write_results.append(
                {
                    "index": index,
                    "input": {
                        "subject": write.get("subject", ""),
                        "kind": write.get("kind", ""),
                        "predicate": write.get("predicate") or write.get("key") or "",
                        "predicate_source": (
                            write.get("predicate_source")
                            or write.get("predicateSource")
                            or ""
                        ),
                        "value": write.get("value"),
                        "object": write.get("object"),
                        "override_id": write.get("override_id"),
                        "effective_from": write.get("effective_from"),
                        "effective_to": write.get("effective_to"),
                    },
                    **payload,
                }
            )
        delete_results = []
        for index, (delete, write_result) in enumerate(
            zip(deletes, result.deletes, strict=False)
        ):
            payload = _write_result_payload(self._backend, write_result)
            counts[payload["status"]] = counts.get(payload["status"], 0) + 1
            delete_results.append(
                {
                    "index": index,
                    "input": {
                        "subject": delete.get("subject", ""),
                        "kind": delete.get("kind", ""),
                        "predicate": delete.get("predicate") or delete.get("key") or "",
                        "value": delete.get("value"),
                        "object": delete.get("object"),
                        "override_id": delete.get("override_id"),
                        "effective_at": delete.get("effective_at"),
                    },
                    **payload,
                }
            )

        if counts.get("needs_confirmation"):
            status = "needs_confirmation"
            message = (
                "Ask the user to confirm the secret writes, then call "
                "confirm_knowledge_write."
            )
        elif counts.get("needs_clarification"):
            status = "partial" if counts.get("written") else "needs_clarification"
            message = "Some graph writes need clarification before they can be saved."
        elif counts.get("written"):
            status = "written"
            message = "Graph writes saved."
        elif counts.get("deleted"):
            status = "deleted"
            message = "Graph writes deleted."
        else:
            status = "noop"
            message = "No graph writes were saved."

        entity_payloads = [entity.to_dict() for entity in result.entities]
        entity_type_payloads = [
            entity_type.to_dict() for entity_type in result.entity_types
        ]
        predicate_payloads = [predicate.to_dict() for predicate in result.predicates]
        entity_type_errors = [
            entity_type
            for entity_type in entity_type_payloads
            if entity_type.get("status") not in {"created", "existing", "unused"}
        ]
        entity_errors = [
            entity for entity in entity_payloads if entity.get("status") != "resolved"
        ]
        predicate_errors = [
            predicate
            for predicate in predicate_payloads
            if predicate.get("status") not in {"created", "existing", "unused"}
        ]
        if entity_type_errors or entity_errors or predicate_errors:
            if status in {"written", "needs_confirmation"}:
                status = "partial"
            elif status == "noop":
                status = "needs_clarification"
            message = (
                "Some entity types, predicates, or entities need clarification before all graph "
                "writes can be saved."
            )

        return _json(
            {
                "status": status,
                "summary": counts,
                "message": message,
                "entity_types": entity_type_payloads,
                "predicates": predicate_payloads,
                "entities": entity_payloads,
                "results": write_results,
                "delete_results": delete_results,
            }
        )


class ConfirmKnowledgeWriteTool(Tool):
    """Finalize a pending sensitive write from ``remember_graph``."""

    def __init__(self, backend: KnowledgeBackend) -> None:
        self._backend = backend

    @property
    def name(self) -> str:
        return "confirm_knowledge_write"

    @property
    def description(self) -> str:
        return (
            "Confirm and save a sensitive knowledge write that a remember_graph result item "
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
        result = self._backend.confirm_write(
            confirmation_id=str(kwargs.get("confirmation_id", "")),
            request_user_id=ctx_request_user_id.get(),
        )
        payload = _write_result_payload(self._backend, result)
        if result.status == "noop" and not payload.get("message"):
            payload["message"] = "No pending knowledge write with that id."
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
            "remember_graph set/delete patch. Default hides private/secret properties and relations; "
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
                "as_of": {
                    "type": "string",
                    "description": (
                        "Optional RFC 3339 timestamp with UTC offset for an effective-time "
                        "view. Defaults to now."
                    ),
                },
            },
            "required": ["entity_id"],
        }

    async def execute(
        self,
        entity_id: str | None = None,
        include_sensitive: bool = False,
        as_of: str | None = None,
        **kwargs: Any,
    ) -> str:
        del kwargs
        entity_id = (entity_id or "").strip()
        if not entity_id:
            return _json(
                {
                    "status": "error",
                    "message": "entity_id is required.",
                }
            )
        if as_of:
            try:
                canonical_utc(as_of)
            except ValueError as exc:
                return _json({"status": "error", "message": str(exc)})
        card = self._backend.get_entity_card(
            entity_id=entity_id,
            request_user_id=ctx_request_user_id.get(),
            include_sensitive=include_sensitive,
            as_of=as_of,
        )
        if card is None:
            return _json(
                {
                    "status": "not_found",
                    "entity_id": entity_id,
                    "message": "No active entity found for entity_id.",
                }
            )
        return _json(
            {
                "status": "ok",
                "entity_card": card.to_dict(),
            }
        )


class SearchKnowledgeTool(Tool):
    """Search knowledge entities and list matching properties/relations."""

    def __init__(self, backend: KnowledgeBackend) -> None:
        self._backend = backend

    @property
    def name(self) -> str:
        return "search_knowledge"

    @property
    def description(self) -> str:
        return (
            "Search structured personal/household knowledge. Before answering, use "
            "this when you need a user-specific current fact that is not reliably "
            "present in the current message or context: known people, places, home/work "
            "locations, family relationships, contacts, addresses, or durable preferences. "
            "Knowledge is authoritative for current structured facts. This is not "
            "for prior conversation history, decisions, reasons, or transient external "
            "facts like current weather/time; use search_memory or an appropriate live "
            "tool for those. Do not call this when the current message already supplies "
            "what is needed. "
            "Results include entity_id; pass it into remember_graph when updating "
            "or adding properties/relations to a specific existing entity. When exactly one "
            "entity matches and you need to update it, call get_entity_card next "
            "to inspect its current card before writing. "
            "If the result status is predicate_not_found, inspect "
            "available_predicates and retry with a relevant predicate or without "
            "a predicate filter. If the entity is not found or ambiguous, refine the "
            "query or ask one concise clarification instead of guessing. Set "
            "include_scheduled=true when the user asks about or wants to cancel a "
            "future bounded fact; scheduled results include override_id."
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
                    "description": (
                        "Optional active entity type key or alias. The catalog is "
                        "dynamic and is not limited to curated types."
                    ),
                },
                "subject_entity_id": {
                    "type": "string",
                    "description": "Known entity id; when provided, properties/relations are listed directly.",
                },
                "predicates": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional property keys or relation types to fetch, e.g. address.city.",
                },
                "include_sensitive": {
                    "type": "boolean",
                    "description": "Whether to include private/secret properties/relations. Default false.",
                },
                "as_of": {
                    "type": "string",
                    "description": (
                        "Optional RFC 3339 timestamp with UTC offset for an effective-time "
                        "view. Defaults to now."
                    ),
                },
                "include_scheduled": {
                    "type": "boolean",
                    "description": (
                        "Also return future temporal overrides separately. Use when "
                        "reviewing, changing, or cancelling a future plan."
                    ),
                },
                "limit": {
                    "type": "integer",
                    "description": "Maximum entities/properties/relations to return.",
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
        as_of: str | None = None,
        include_scheduled: bool = False,
        limit: int = 10,
        **kwargs: Any,
    ) -> str:
        del kwargs
        request_user_id = ctx_request_user_id.get()
        query = (query or "").strip()
        subject_entity_id = (subject_entity_id or "").strip() or None
        limit = max(1, min(int(limit or 10), 20))
        predicates = [p for p in (predicates or []) if p]
        canonical_predicates = [
            self._backend.resolve_predicate(p)[0] for p in predicates
        ]
        canonical_entity_type = None
        if entity_type:
            type_record = self._backend.resolve_entity_type(entity_type)
            if type_record is None:
                return _json(
                    {
                        "status": "entity_type_not_found",
                        "requested_entity_type": entity_type,
                        "available_entity_types": [
                            record.entity_type
                            for record in self._backend.list_entity_types(
                                include_learned=True,
                                limit=100,
                            )
                        ],
                        "message": "Unknown or inactive entity type filter.",
                    }
                )
            canonical_entity_type = type_record.entity_type

        if as_of:
            try:
                canonical_utc(as_of)
            except ValueError as exc:
                return _json({"status": "error", "message": str(exc)})

        if (
            not query
            and subject_entity_id is None
            and not predicates
            and not include_scheduled
        ):
            return _json(
                {
                    "status": "error",
                    "message": "Provide query, subject_entity_id, or predicates.",
                }
            )

        if not include_sensitive and canonical_predicates:
            predicate_sensitivity = {
                record.predicate: record.default_sensitivity
                for record in self._backend.list_predicates(
                    include_learned=True, limit=500
                )
            }
            include_sensitive = any(
                predicate_sensitivity.get(predicate) in {"private", "secret"}
                for predicate in canonical_predicates
            )

        entities = []
        search_results = []
        active_card = None
        if query:
            search_results = self._backend.search_entity_cards(
                query=query,
                entity_types=[canonical_entity_type] if canonical_entity_type else None,
                predicates=canonical_predicates,
                request_user_id=request_user_id,
                include_sensitive=include_sensitive,
                as_of=as_of,
                limit=limit,
            )
            entities = [result.card.entity for result in search_results]

        card_subject_id = subject_entity_id
        if card_subject_id is None and len(entities) == 1:
            card_subject_id = entities[0].entity_id
            active_card = search_results[0].card if search_results else None

        should_list_items = card_subject_id is not None or (
            not query and bool(canonical_predicates)
        )
        properties = []
        relations = []
        if should_list_items and card_subject_id is not None:
            card = active_card
            if card is None:
                card = self._backend.get_entity_card(
                    entity_id=card_subject_id,
                    request_user_id=request_user_id,
                    include_sensitive=include_sensitive,
                    as_of=as_of,
                )
            properties, relations = _filter_card_items(
                card,
                predicates=canonical_predicates,
            )
            properties = properties[:limit]
            relations = relations[:limit]
        elif should_list_items:
            for card in self._backend.list_entity_cards(
                request_user_id=request_user_id,
                include_sensitive=include_sensitive,
                as_of=as_of,
                limit=limit,
            ):
                card_properties, card_relations = _filter_card_items(
                    card,
                    predicates=canonical_predicates,
                )
                properties.extend(card_properties)
                relations.extend(card_relations)
                if len(properties) + len(relations) >= limit:
                    break
            properties = properties[:limit]
            relations = relations[:limit]

        status = "ok"
        available_predicates = []
        message = None
        if query and not entities and not properties and not relations:
            status = "not_found"
        elif query and len(entities) > 1 and card_subject_id is None:
            status = "candidates"
        elif (
            canonical_predicates
            and card_subject_id is not None
            and not (properties or relations)
        ):
            inventory_card = self._backend.get_entity_card(
                entity_id=card_subject_id,
                request_user_id=request_user_id,
                include_sensitive=True,
                as_of=as_of,
            )
            inventory_properties, inventory_relations = _filter_card_items(
                inventory_card,
                predicates=[],
            )
            available_predicates = _predicate_inventory(
                [*inventory_properties, *inventory_relations]
            )
            status = "predicate_not_found"
            message = (
                "Entity found, but no properties or relations matched the requested predicates. "
                "Use available_predicates to choose a better predicate or retry "
                "without a predicate filter."
            )

        payload = {
            "status": status,
            "entities": [entity.to_dict() for entity in entities],
            "properties": [item.to_dict() for item in properties],
            "relations": [item.to_dict() for item in relations],
        }
        if include_scheduled:
            scheduled_subject_id = card_subject_id
            scheduled = self._backend.list_scheduled_temporal_items(
                subject_entity_id=scheduled_subject_id,
                predicates=canonical_predicates or None,
                request_user_id=request_user_id,
                include_sensitive=include_sensitive,
                as_of=as_of,
                limit=limit,
            )
            payload["scheduled_overrides"] = [item.to_dict() for item in scheduled]
            if scheduled and payload["status"] in {"not_found", "predicate_not_found"}:
                payload["status"] = "scheduled"
        if search_results:
            payload["search_results"] = [result.to_dict() for result in search_results]
        if canonical_predicates:
            payload["requested_predicates"] = predicates
            payload["resolved_predicates"] = canonical_predicates
        if entity_type:
            payload["requested_entity_type"] = entity_type
            payload["resolved_entity_type"] = canonical_entity_type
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
