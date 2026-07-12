"""Tests for query-time knowledge injection: intent selection, read-only lookup,
sensitivity filtering, and rendering into a system.knowledge block."""

from __future__ import annotations

import pytest

from nanobot.knowledge.models import Entity
from nanobot.knowledge.provider import KnowledgeContextProvider
from nanobot.knowledge.store import KnowledgeStore
from nanobot.knowledge.writer import KnowledgeWriter


@pytest.fixture
def env(tmp_path):
    store = KnowledgeStore(tmp_path / "knowledge.db")
    writer = KnowledgeWriter(store)
    provider = KnowledgeContextProvider(store)
    yield writer, provider
    store.close()


def _seed_home_and_units(writer):
    home = writer.store.upsert_entity(
        Entity(id="", entity_type="place", canonical_name="Home", aliases=["home"])
    )
    writer.write_item(subject=home.id, key="address.city", value="Example City")
    writer.write_item(subject=home.id, key="address.state", value="EX")
    writer.write_item(subject="self", key="preferences.temperature_unit", value="华氏")


def test_weather_query_injects_home_and_units(env):
    writer, provider = env
    _seed_home_and_units(writer)

    ctx = provider.get_context(user_text="今天天气怎么样?")
    predicates = {i.predicate for i in ctx.items}
    assert "address.city" in predicates
    assert "preferences.temperature_unit" in predicates

    block = ctx.render()
    assert "Home city: Example City" in block
    assert "Preferred temperature unit: fahrenheit" in block


def test_weather_query_uses_effective_temporal_units(env):
    writer, provider = env
    _seed_home_and_units(writer)
    result = writer.write_temporal_item(
        subject="self",
        key="preferences.temperature_unit",
        value="celsius",
        effective_from="2020-01-01T00:00:00Z",
        effective_to="2099-01-01T00:00:00Z",
    )
    assert result.status == "written"

    context = provider.get_context(user_text="weather today?")
    units = next(
        item.value
        for item in context.items
        if item.predicate == "preferences.temperature_unit"
    )
    assert units == "celsius"


def test_non_weather_query_injects_nothing(env):
    writer, provider = env
    _seed_home_and_units(writer)

    ctx = provider.get_context(user_text="帮我写封邮件")
    assert ctx.items == []
    assert ctx.render() == ""


def test_missing_facts_are_skipped(env):
    _writer, provider = env  # nothing seeded
    ctx = provider.get_context(user_text="weather today?")
    assert ctx.items == []


def test_fetch_filters_sensitive_by_default(env):
    writer, provider = env
    home = writer.store.upsert_entity(
        Entity(id="", entity_type="place", canonical_name="Home", aliases=["home"])
    )
    writer.write_item(
        subject=home.id,
        key="address.street",
        value="1 Infinite Loop",
    )

    # A private fact is withheld by default, surfaced only when explicitly allowed.
    assert provider._fetch("home", "address.street", "default", False) is None
    item = provider._fetch("home", "address.street", "default", True)
    assert item is not None and item.predicate == "address.street"


def test_per_user_units_are_isolated(env):
    writer, provider = env
    writer.write_item(
        subject="self",
        key="preferences.temperature_unit",
        value="c",
        request_user_id="telegram:dad",
    )
    writer.write_item(
        subject="self",
        key="preferences.temperature_unit",
        value="f",
        request_user_id="telegram:mom",
    )

    dad = provider.get_context(user_text="weather?", request_user_id="telegram:dad")
    mom = provider.get_context(user_text="weather?", request_user_id="telegram:mom")
    units = lambda ctx: next(  # noqa: E731
        i.value for i in ctx.items if i.predicate == "preferences.temperature_unit"
    )
    assert units(dad) == "celsius"
    assert units(mom) == "fahrenheit"
