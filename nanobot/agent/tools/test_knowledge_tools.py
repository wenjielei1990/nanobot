"""Tests for agent-facing knowledge tools."""

from __future__ import annotations

import json

import pytest

from nanobot.agent.tools.factory import build_default_tools
from nanobot.agent.tools.knowledge import (
    RememberFactsTool,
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


@pytest.mark.asyncio
async def test_remember_facts_single_item_normalizes(backend):
    tool = RememberFactsTool(backend)

    output = await tool.execute(
        facts=[{"subject": "self", "key": "temperature unit", "value": "华氏"}],
    )
    payload = json.loads(output)

    assert payload["status"] == "written"
    assert payload["results"][0]["predicate"] == "preferences.temperature_unit"
    assert payload["results"][0]["value"] == "fahrenheit"
    assert payload["results"][0]["fact_id"].startswith("fact:")


@pytest.mark.asyncio
async def test_remember_facts_records_multiple_explicit_facts(backend):
    tool = RememberFactsTool(backend)

    output = await tool.execute(
        facts=[
            {"subject": "self", "key": "family.child", "value": "Baby Example"},
            {"subject": "Baby Example", "key": "family.parent", "value": "self"},
            {"subject": "Baby Example", "key": "profile.name", "value": "Baby Example"},
            {"subject": "Baby Example", "key": "profile.gender", "value": "男宝宝"},
        ],
    )
    payload = json.loads(output)

    assert payload["status"] == "written"
    assert payload["summary"] == {"written": 4}
    assert [item["predicate"] for item in payload["results"]] == [
        "family.child",
        "family.parent",
        "profile.name",
        "profile.gender",
    ]
    assert payload["results"][3]["value"] == "male"


@pytest.mark.asyncio
async def test_remember_facts_accepts_agent_facing_json_string(backend):
    tool = RememberFactsTool(backend)

    output = await tool.execute(
        facts_json=json.dumps(
            [
                {"subject": "self", "key": "family.child", "value": "Baby Example"},
                {"subject": "Baby Example", "key": "profile.gender", "value": "男宝宝"},
            ]
        ),
    )
    payload = json.loads(output)

    assert payload["status"] == "written"
    assert payload["summary"] == {"written": 2}
    assert payload["results"][1]["predicate"] == "profile.gender"
    assert payload["results"][1]["value"] == "male"


def test_remember_facts_schema_uses_json_string_for_gemini_compatibility(backend):
    tool = RememberFactsTool(backend)

    schema = tool.parameters

    assert schema["required"] == ["facts_json"]
    assert schema["properties"]["facts_json"]["type"] == "string"
    assert "facts" not in schema["properties"]


@pytest.mark.asyncio
async def test_remember_facts_result_inputs_follow_normalized_child_facts(backend):
    tool = RememberFactsTool(backend)

    output = await tool.execute(
        facts_json=json.dumps(
            [
                {
                    "subject": "self",
                    "key": "family.child.name",
                    "value": "Example Child Fullname",
                },
                {"subject": "self", "key": "family.child.nickname", "value": "Baby Example"},
                {"subject": "self", "key": "family.child.nickname", "value": "Baby Ex"},
                {"subject": "self", "key": "family.child.birth_date", "value": "--06-03"},
                {"subject": "self", "key": "family.child.gender", "value": "male"},
            ]
        ),
    )
    payload = json.loads(output)

    assert [item["input"]["key"] for item in payload["results"]] == [
        "family.child",
        "profile.name",
        "profile.nickname",
        "profile.nickname",
        "profile.birth_date",
        "profile.gender",
    ]
    assert [item["predicate"] for item in payload["results"]] == [
        "family.child",
        "profile.name",
        "profile.nickname",
        "profile.nickname",
        "profile.birth_date",
        "profile.gender",
    ]


@pytest.mark.asyncio
async def test_search_knowledge_returns_entity_and_facts(backend):
    backend.remember_fact(subject="home", key="address.city", value="Example City")
    backend.remember_fact(subject="home", key="address.state", value="EX")
    tool = SearchKnowledgeTool(backend)

    output = await tool.execute(
        query="home",
        entity_type="place",
        predicates=["address.city"],
    )
    payload = json.loads(output)

    assert payload["status"] == "ok"
    assert payload["entities"][0]["canonical_name"] == "Home"
    assert payload["facts"][0]["predicate"] == "address.city"
    assert payload["facts"][0]["value"] == "Example City"


@pytest.mark.asyncio
async def test_search_knowledge_fetches_explicit_private_curated_predicate(backend):
    backend.remember_fact(subject="Baby Example", key="profile.name", value="Example Child Fullname")
    backend.remember_fact(subject="Example Child Fullname", key="profile.nickname", value="Baby Example")
    pending = backend.remember_fact(
        subject="Example Child Fullname",
        key="profile.birth_date",
        value="2026-09-18",
    )
    backend.confirm_fact(confirmation_id=pending.pending_id or "")
    tool = SearchKnowledgeTool(backend)

    output = await tool.execute(
        query="Baby Example",
        entity_type="person",
        predicates=["birthday"],
    )
    payload = json.loads(output)

    assert payload["status"] == "ok"
    assert payload["facts"][0]["predicate"] == "profile.birth_date"
    assert payload["facts"][0]["value"] == "2026-09-18"
    assert payload["facts"][0]["sensitivity"] == "private"


@pytest.mark.asyncio
async def test_search_knowledge_returns_predicate_inventory_on_filter_miss(backend):
    backend.remember_fact(subject="Baby Example", key="profile.name", value="Example Child Fullname")
    backend.remember_fact(subject="Example Child Fullname", key="profile.nickname", value="Baby Example")
    pending = backend.remember_fact(
        subject="Example Child Fullname",
        key="profile.birth_date",
        value="2026-09-18",
    )
    backend.confirm_fact(confirmation_id=pending.pending_id or "")
    tool = SearchKnowledgeTool(backend)

    output = await tool.execute(
        query="Baby Example",
        entity_type="person",
        predicates=["favorite_food"],
    )
    payload = json.loads(output)

    assert payload["status"] == "predicate_not_found"
    assert payload["facts"] == []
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

    assert not tools.has("remember_fact")  # singular is backend-only now
    assert tools.has("remember_facts")
    assert tools.has("confirm_fact")
    assert tools.has("search_knowledge")
