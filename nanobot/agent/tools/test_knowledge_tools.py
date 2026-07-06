"""Tests for agent-facing knowledge tools."""

from __future__ import annotations

import json

import pytest

from nanobot.agent.tools.factory import build_default_tools
from nanobot.agent.tools.knowledge import RememberFactTool, SearchKnowledgeTool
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
async def test_remember_fact_returns_compact_json(backend):
    tool = RememberFactTool(backend)

    output = await tool.execute(
        subject="self",
        key="temperature unit",
        value="华氏",
    )
    payload = json.loads(output)

    assert payload["status"] == "written"
    assert payload["predicate"] == "preferences.temperature_unit"
    assert payload["value"] == "fahrenheit"
    assert payload["fact_id"].startswith("fact:")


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

    assert tools.has("remember_fact")
    assert tools.has("confirm_fact")
    assert tools.has("search_knowledge")
