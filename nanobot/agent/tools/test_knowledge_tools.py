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
            {"subject": "self", "key": "family.child", "value": "Huddy"},
            {"subject": "Huddy", "key": "family.parent", "value": "self"},
            {"subject": "Huddy", "key": "profile.name", "value": "Huddy"},
            {"subject": "Huddy", "key": "profile.gender", "value": "男宝宝"},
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
async def test_search_knowledge_returns_entity_and_facts(backend):
    backend.remember_fact(subject="home", key="address.city", value="Santa Clara")
    backend.remember_fact(subject="home", key="address.state", value="CA")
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
    assert payload["facts"][0]["value"] == "Santa Clara"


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
