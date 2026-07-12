"""Tests for agent-facing knowledge tools."""

from __future__ import annotations

import json

import pytest

from nanobot.agent.tools.factory import build_default_tools
from nanobot.agent.tools.knowledge import (
    ConfirmKnowledgeWriteTool,
    GetEntityCardTool,
    RememberGraphTool,
    SearchKnowledgeTool,
)
from nanobot.bus.queue import MessageBus
from nanobot.knowledge.backend import KnowledgeBackend
from nanobot.knowledge.store import KnowledgeStore


@pytest.fixture
def backend(tmp_path):
    store = KnowledgeStore(tmp_path / "knowledge.db")
    try:
        yield KnowledgeBackend(store)
    finally:
        store.close()


def test_remember_graph_description_exposes_predicate_catalog(backend):
    tool = RememberGraphTool(backend)

    description = tool.description

    assert "Available entity types:" in description
    assert "vehicle" in description
    assert "custom" not in description
    assert "Available predicate keys:" in description
    assert "healthcare.pediatrician" in description
    assert "healthcare.dentist" in description
    assert "relationship.friend" in description
    assert "relationship.coworker" in description
    assert "relationship.neighbor" in description
    assert "relationship.person" not in description
    assert "contact.phone" in description
    assert "contact.email" in description
    assert "contact.website" in description
    assert "contact.emergency_contact" in description
    assert "work.title" in description
    assert "healthcare.primary_care_doctor" in description
    assert "healthcare.pharmacy" in description
    assert "vehicle.make" in description
    assert "vehicle.model_year" in description
    assert "vehicle.odometer" in description
    assert "vehicle.license_plate" in description
    assert "vehicle.vin" in description
    assert "preferences.distance_unit" in description
    assert "preferences.weight_unit" in description
    assert "child or patient entity to its pediatrician entity" in description
    assert "address.city" in description
    assert "string/date/number/json predicates must go in properties" in description
    assert "A -> B predicates are entity_ref relations" in description


def test_search_knowledge_description_explains_retrieval_boundary(backend):
    description = SearchKnowledgeTool(backend).description

    assert "user-specific current fact" in description
    assert "Knowledge is authoritative" in description
    assert "use search_memory" in description
    assert "refine the query" in description


def test_search_knowledge_entity_type_filter_has_no_static_enum(backend):
    entity_type_schema = SearchKnowledgeTool(backend).parameters["properties"][
        "entity_type"
    ]

    assert entity_type_schema["type"] == "string"
    assert "enum" not in entity_type_schema


@pytest.mark.asyncio
async def test_remember_graph_declares_entity_type_and_echoes_endpoint_type(backend):
    tool = RememberGraphTool(backend)
    assert "coffee_appliance learned" not in tool.description
    output = await tool.execute(
        graph_json=json.dumps(
            {
                "entity_types": [
                    {
                        "type": "coffee_appliance",
                        "description": "A countertop coffee-making appliance.",
                        "aliases": ["coffee_device"],
                    }
                ],
                "entities": [
                    {
                        "ref": "machine",
                        "type": "coffee_device",
                        "name": "Espresso Machine",
                    }
                ],
                "set": {
                    "properties": [
                        {
                            "entity_ref": "machine",
                            "key": "profile.name",
                            "value": "Espresso Machine",
                        }
                    ]
                },
            }
        )
    )
    payload = json.loads(output)

    assert payload["status"] == "written"
    assert payload["entity_types"][0]["status"] == "created"
    assert payload["results"][0]["subject"]["entity_type"] == "coffee_appliance"
    assert payload["results"][0]["subject"]["canonical_name"] == "Espresso Machine"
    assert "coffee_appliance learned" in tool.description


@pytest.mark.asyncio
async def test_secret_write_echoes_endpoint_before_and_after_confirmation(backend):
    output = await RememberGraphTool(backend).execute(
        graph_json=json.dumps(
            {
                "predicates": [
                    {
                        "predicate": "identity.government_id",
                        "value_type": "string",
                        "cardinality": "single_property",
                        "sensitivity": "secret",
                        "description": "A government-issued identity number.",
                    }
                ],
                "set": {
                    "properties": [
                        {
                            "entity_ref": "self",
                            "key": "identity.government_id",
                            "value": "EXAMPLE-123",
                        }
                    ]
                },
            }
        )
    )
    pending = json.loads(output)["results"][0]

    assert pending["status"] == "needs_confirmation"
    assert pending["subject"]["entity_type"] == "person"
    confirmed = json.loads(
        await ConfirmKnowledgeWriteTool(backend).execute(
            confirmation_id=pending["confirmation_id"]
        )
    )
    assert confirmed["status"] == "written"
    assert confirmed["subject"]["entity_type"] == "person"


@pytest.mark.asyncio
async def test_search_knowledge_canonicalizes_entity_type_alias(backend):
    backend.remember_graph(
        entities=[{"ref": "car", "type": "vehicle", "name": "Family Car"}],
    )

    output = await SearchKnowledgeTool(backend).execute(
        query="Family Car",
        entity_type="car",
    )
    payload = json.loads(output)

    assert payload["status"] == "ok"
    assert payload["resolved_entity_type"] == "vehicle"
    assert payload["entities"][0]["entity_type"] == "vehicle"


def test_remember_graph_description_explains_temporal_writes(backend):
    description = RememberGraphTool(backend).description

    assert "effective_from/effective_to" in description
    assert "half-open [effective_from, effective_to)" in description
    assert "next local midnight" in description
    assert "never August 3 23:59:59" in description
    assert "delete.temporal_overrides" in description
    assert "work.status" in description
    assert "presence.expected_daytime_location" in description
    assert "travel.status" in description


@pytest.mark.asyncio
async def test_temporal_graph_write_search_and_cancel(backend):
    remember = RememberGraphTool(backend)
    search = SearchKnowledgeTool(backend)

    write_payload = json.loads(
        await remember.execute(
            graph_json=json.dumps(
                {
                    "entities": [],
                    "set": {
                        "properties": [
                            {
                                "entity_ref": "self",
                                "key": "work.status",
                                "value": "parental_leave",
                                "effective_from": "2099-07-10T00:00:00-07:00",
                                "effective_to": "2099-08-11T00:00:00-07:00",
                            }
                        ]
                    },
                }
            )
        )
    )
    result = write_payload["results"][0]
    assert result["status"] == "written"
    assert result["source"] == "temporal_override"
    assert result["effective_from"] == "2099-07-10T07:00:00.000000Z"
    override_id = result["override_id"]
    subject_id = result["subject_entity_id"]

    scheduled_payload = json.loads(
        await search.execute(
            subject_entity_id=subject_id,
            predicates=["work.status"],
            include_sensitive=True,
            include_scheduled=True,
            as_of="2099-07-01T00:00:00Z",
        )
    )
    assert scheduled_payload["properties"] == []
    assert scheduled_payload["scheduled_overrides"][0]["override_id"] == override_id

    active_payload = json.loads(
        await search.execute(
            subject_entity_id=subject_id,
            predicates=["work.status"],
            include_sensitive=True,
            as_of="2099-07-20T00:00:00Z",
        )
    )
    assert active_payload["properties"][0]["value"] == "parental_leave"
    assert active_payload["properties"][0]["override_id"] == override_id

    cancel_payload = json.loads(
        await remember.execute(
            graph_json=json.dumps(
                {
                    "entities": [],
                    "delete": {
                        "temporal_overrides": [
                            {
                                "override_id": override_id,
                                "effective_at": "2099-07-05T00:00:00Z",
                            }
                        ]
                    },
                }
            )
        )
    )
    assert cancel_payload["delete_results"][0]["status"] == "deleted"
    assert cancel_payload["delete_results"][0]["value"] == {
        "temporal_status": "cancelled"
    }


@pytest.mark.asyncio
async def test_temporal_graph_reschedule_is_atomic(backend):
    tool = RememberGraphTool(backend)
    first = json.loads(
        await tool.execute(
            graph_json=json.dumps(
                {
                    "entities": [],
                    "set": {
                        "properties": [
                            {
                                "entity_ref": "self",
                                "key": "work.status",
                                "value": "vacation",
                                "effective_from": "2099-09-01T00:00:00Z",
                                "effective_to": "2099-09-10T00:00:00Z",
                            }
                        ]
                    },
                }
            )
        )
    )
    old_id = first["results"][0]["override_id"]

    replaced = json.loads(
        await tool.execute(
            graph_json=json.dumps(
                {
                    "entities": [],
                    "set": {
                        "properties": [
                            {
                                "entity_ref": "self",
                                "key": "work.status",
                                "value": "vacation",
                                "effective_from": "2099-09-02T00:00:00Z",
                                "effective_to": "2099-09-12T00:00:00Z",
                            }
                        ]
                    },
                    "delete": {
                        "temporal_overrides": [
                            {
                                "override_id": old_id,
                                "effective_at": "2099-08-20T00:00:00Z",
                            }
                        ]
                    },
                }
            )
        )
    )

    assert replaced["results"][0]["status"] == "written"
    assert replaced["results"][0]["override_id"] != old_id
    assert replaced["delete_results"][0]["value"] == {"temporal_status": "replaced"}


@pytest.mark.asyncio
async def test_remember_graph_records_explicit_entities_and_edges(backend):
    tool = RememberGraphTool(backend)

    output = await tool.execute(
        graph_json=json.dumps(
            {
                "entities": [
                    {"ref": "child", "type": "person", "name": "Baby Example"},
                    {"ref": "doctor", "type": "person", "name": "Dr. Jordan Example"},
                ],
                "set": {
                    "properties": [
                        {
                            "entity_ref": "child",
                            "key": "profile.name",
                            "value": "Baby Example",
                        }
                    ],
                    "relations": [
                        {
                            "subject_ref": "self",
                            "relation_type": "family.child",
                            "object_ref": "child",
                        },
                        {
                            "subject_ref": "child",
                            "relation_type": "healthcare.pediatrician",
                            "object_ref": "doctor",
                        },
                    ],
                },
            }
        ),
    )
    payload = json.loads(output)

    assert payload["status"] == "written"
    assert [entity["status"] for entity in payload["entities"]] == [
        "resolved",
        "resolved",
    ]
    assert [item["predicate"] for item in payload["results"]] == [
        "profile.name",
        "family.child",
        "healthcare.pediatrician",
    ]
    assert payload["results"][2]["status"] == "written"
    assert payload["results"][2]["sensitivity"] == "private"


@pytest.mark.asyncio
async def test_remember_graph_accepts_entity_card_patch_shape(backend):
    tool = RememberGraphTool(backend)

    output = await tool.execute(
        graph_json=json.dumps(
            {
                "entities": [
                    {"ref": "child", "type": "person", "name": "Baby Example"},
                    {"ref": "doctor", "type": "person", "name": "Dr. Jordan Example"},
                ],
                "set": {
                    "properties": [
                        {
                            "entity_ref": "child",
                            "key": "profile.gender",
                            "value": "male",
                        }
                    ],
                    "relations": [
                        {
                            "subject_ref": "self",
                            "relation_type": "family.child",
                            "object_ref": "child",
                        },
                        {
                            "subject_ref": "child",
                            "relation_type": "healthcare.pediatrician",
                            "object_ref": "doctor",
                        },
                    ],
                },
            }
        ),
    )
    payload = json.loads(output)

    assert payload["status"] == "written"
    assert [item["predicate"] for item in payload["results"]] == [
        "profile.gender",
        "family.child",
        "healthcare.pediatrician",
    ]
    assert payload["results"][0]["status"] == "written"
    assert payload["results"][2]["status"] == "written"
    assert payload["results"][2]["sensitivity"] == "private"


@pytest.mark.asyncio
async def test_remember_graph_accepts_delete_patch_shape(backend):
    tool = RememberGraphTool(backend)
    await tool.execute(
        graph_json=json.dumps(
            {
                "entities": [
                    {"ref": "child", "type": "person", "name": "Baby Example"},
                ],
                "set": {
                    "properties": [
                        {
                            "entity_ref": "child",
                            "key": "profile.nickname",
                            "value": "Baby",
                        }
                    ],
                    "relations": [
                        {
                            "subject_ref": "self",
                            "relation_type": "family.child",
                            "object_ref": "child",
                        }
                    ],
                },
            }
        ),
    )

    output = await tool.execute(
        graph_json=json.dumps(
            {
                "entities": [
                    {"ref": "child", "type": "person", "name": "Baby Example"},
                ],
                "delete": {
                    "properties": [{"entity_ref": "child", "key": "profile.nickname"}],
                    "relations": [
                        {
                            "subject_ref": "self",
                            "relation_type": "family.child",
                            "object_ref": "child",
                        }
                    ],
                },
            }
        ),
    )
    payload = json.loads(output)

    assert payload["status"] == "deleted"
    assert payload["summary"] == {"deleted": 2}
    assert [item["predicate"] for item in payload["delete_results"]] == [
        "profile.nickname",
        "family.child",
    ]
    assert backend.list_items(predicates=["profile.nickname", "family.child"]) == []


@pytest.mark.asyncio
async def test_remember_graph_accepts_explicit_predicate_declarations(backend):
    tool = RememberGraphTool(backend)

    output = await tool.execute(
        graph_json=json.dumps(
            {
                "predicates": [
                    {
                        "predicate": "service.cleaner",
                        "value_type": "entity_ref",
                        "cardinality": "single_edge",
                        "sensitivity": "private",
                        "description": "A person's house cleaner or cleaning service contact.",
                    }
                ],
                "entities": [
                    {"ref": "person", "type": "person", "name": "Example Person"},
                    {"ref": "cleaner", "type": "person", "name": "Jordan Cleaner"},
                ],
                "set": {
                    "relations": [
                        {
                            "subject_ref": "person",
                            "relation_type": "service.cleaner",
                            "predicate_source": "declared",
                            "object_ref": "cleaner",
                        }
                    ]
                },
            }
        ),
    )
    payload = json.loads(output)

    assert payload["status"] == "written"
    assert payload["predicates"][0]["status"] == "created"
    assert payload["results"][0]["predicate"] == "service.cleaner"
    assert payload["results"][0]["status"] == "written"
    assert payload["results"][0]["sensitivity"] == "private"


@pytest.mark.asyncio
async def test_remember_graph_rejects_legacy_facts_shape(backend):
    tool = RememberGraphTool(backend)

    output = await tool.execute(
        graph_json=json.dumps(
            {
                "facts": [
                    {
                        "subject": "self",
                        "predicate": "profile.nickname",
                        "value": "Example",
                    }
                ],
            }
        ),
    )

    assert output.startswith("Error: Invalid graph_json")
    assert "facts is no longer supported" in output


@pytest.mark.asyncio
async def test_search_knowledge_returns_entity_and_properties(backend):
    backend.remember_graph(
        entities=[{"ref": "home", "type": "place", "name": "Home"}],
        properties=[
            {"entity_ref": "home", "key": "address.city", "value": "Example City"},
            {"entity_ref": "home", "key": "address.state", "value": "EX"},
        ],
    )
    tool = SearchKnowledgeTool(backend)

    output = await tool.execute(
        query="home",
        entity_type="place",
        predicates=["address.city"],
    )
    payload = json.loads(output)

    assert payload["status"] == "ok"
    assert payload["entities"][0]["canonical_name"] == "Home"
    assert payload["properties"][0]["key"] == "address.city"
    assert payload["properties"][0]["value"] == "Example City"
    assert payload["relations"] == []
    assert payload["next_step"]["tool"] == "get_entity_card"
    assert (
        payload["next_step"]["arguments"]["entity_id"]
        == payload["entities"][0]["entity_id"]
    )
    assert payload["search_results"][0]["entity"]["canonical_name"] == "Home"
    assert payload["search_results"][0]["score"] > 0
    assert "entity_name" in payload["search_results"][0]["matched_fields"]


@pytest.mark.asyncio
async def test_search_knowledge_matches_property_value_with_rank_metadata(backend):
    backend.remember_graph(
        entities=[{"ref": "home", "type": "place", "name": "Home"}],
        properties=[
            {"entity_ref": "home", "key": "address.city", "value": "Example City"},
            {"entity_ref": "home", "key": "address.state", "value": "EX"},
        ],
    )
    tool = SearchKnowledgeTool(backend)

    output = await tool.execute(query="Example City")
    payload = json.loads(output)

    assert payload["status"] == "ok"
    assert payload["entities"][0]["canonical_name"] == "Home"
    assert any(item["key"] == "address.city" for item in payload["properties"])
    assert "property_value" in payload["search_results"][0]["matched_fields"]
    assert "address.city" in payload["search_results"][0]["matched_predicates"]


@pytest.mark.asyncio
async def test_get_entity_card_returns_current_card(backend):
    result = backend.remember_graph(
        entities=[
            {"ref": "child", "type": "person", "name": "Baby Example"},
            {"ref": "doctor", "type": "person", "name": "Dr. Jordan Example"},
        ],
        properties=[
            {
                "entity_ref": "child",
                "key": "profile.gender",
                "predicate_source": "existing",
                "value": "male",
            },
        ],
        relations=[
            {
                "subject_ref": "child",
                "relation_type": "healthcare.pediatrician",
                "predicate_source": "existing",
                "object_ref": "doctor",
            },
        ],
    )
    backend.confirm_write(confirmation_id=result.writes[1].pending_id or "")
    child = backend.search_entities(query="Baby Example", entity_types=["person"])[0]
    tool = GetEntityCardTool(backend)

    public_output = await tool.execute(entity_id=child.entity_id)
    public_payload = json.loads(public_output)
    sensitive_output = await tool.execute(
        entity_id=child.entity_id,
        include_sensitive=True,
    )
    sensitive_payload = json.loads(sensitive_output)

    assert public_payload["status"] == "ok"
    public_card = public_payload["entity_card"]
    assert public_card["entity"]["canonical_name"] == "Baby Example"
    assert [(item["key"], item["value"]) for item in public_card["properties"]] == [
        ("profile.gender", "male")
    ]
    assert public_card["outgoing_relations"] == []

    sensitive_card = sensitive_payload["entity_card"]
    assert [item["relation_type"] for item in sensitive_card["outgoing_relations"]] == [
        "healthcare.pediatrician"
    ]
    assert (
        sensitive_card["outgoing_relations"][0]["object_entity"]["canonical_name"]
        == "Dr. Jordan Example"
    )


@pytest.mark.asyncio
async def test_search_knowledge_fetches_explicit_private_curated_predicate(backend):
    result = backend.remember_graph(
        entities=[
            {
                "ref": "child",
                "type": "person",
                "name": "Example Child Fullname",
                "aliases": ["Baby Example"],
            }
        ],
        properties=[
            {
                "entity_ref": "child",
                "key": "profile.name",
                "value": "Example Child Fullname",
            },
            {"entity_ref": "child", "key": "profile.nickname", "value": "Baby Example"},
            {"entity_ref": "child", "key": "profile.birth_date", "value": "2026-09-18"},
        ],
    )
    backend.confirm_write(confirmation_id=result.writes[2].pending_id or "")
    tool = SearchKnowledgeTool(backend)

    output = await tool.execute(
        query="Baby Example",
        entity_type="person",
        predicates=["birthday"],
    )
    payload = json.loads(output)

    assert payload["status"] == "ok"
    assert payload["properties"][0]["key"] == "profile.birth_date"
    assert payload["properties"][0]["value"] == "2026-09-18"
    assert payload["properties"][0]["sensitivity"] == "private"


@pytest.mark.asyncio
async def test_search_knowledge_returns_predicate_inventory_on_filter_miss(backend):
    result = backend.remember_graph(
        entities=[
            {
                "ref": "child",
                "type": "person",
                "name": "Example Child Fullname",
                "aliases": ["Baby Example"],
            }
        ],
        properties=[
            {
                "entity_ref": "child",
                "key": "profile.name",
                "value": "Example Child Fullname",
            },
            {"entity_ref": "child", "key": "profile.nickname", "value": "Baby Example"},
            {"entity_ref": "child", "key": "profile.birth_date", "value": "2026-09-18"},
        ],
    )
    backend.confirm_write(confirmation_id=result.writes[2].pending_id or "")
    tool = SearchKnowledgeTool(backend)

    output = await tool.execute(
        query="Baby Example",
        entity_type="person",
        predicates=["favorite_food"],
    )
    payload = json.loads(output)

    assert payload["status"] == "predicate_not_found"
    assert payload["properties"] == []
    assert payload["relations"] == []
    assert payload["requested_predicates"] == ["favorite_food"]
    assert payload["resolved_predicates"] == ["favorite_food"]
    assert {
        (item["predicate"], item["value_type"], item["sensitivity"], item["count"])
        for item in payload["available_predicates"]
    } == {
        ("profile.birth_date", "date", "private", 1),
        ("profile.name", "string", "normal", 1),
        ("profile.nickname", "string", "normal", 1),
    }
    assert all("value" not in item for item in payload["available_predicates"])
    assert "available_predicates" in payload["message"]


@pytest.mark.asyncio
async def test_default_tools_register_knowledge_tools(tmp_path):
    backend = KnowledgeBackend(KnowledgeStore(tmp_path / "knowledge.db"))
    tools = build_default_tools(
        workspace=tmp_path,
        bus=MessageBus(),
        knowledge_backend=backend,
    )

    assert not tools.has("remember_fact")  # old fact-writing tools are gone
    assert tools.has("remember_graph")
    assert not tools.has("remember_facts")
    assert not tools.has("confirm_fact")
    assert tools.has("confirm_knowledge_write")
    assert tools.has("get_entity_card")
    assert tools.has("search_knowledge")
