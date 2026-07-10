"""Tests for SearchMemoryTool."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from unittest.mock import MagicMock

import pytest

from nanobot.agent.tools.memory import SearchMemoryTool


@dataclass
class _FakeItem:
    text: str
    id: str = "item-1"
    created_at: str | None = None
    memory_kind: str = "fact"


@dataclass
class _FakeResult:
    item: _FakeItem
    score: float


def _make_store(results: list[_FakeResult]) -> Any:
    store = MagicMock()
    store.search_memory.return_value = results
    return store


def test_description_explains_episodic_memory_boundary() -> None:
    description = SearchMemoryTool(MagicMock()).description

    assert "past events, decisions, discussion history" in description
    assert "search_knowledge for those" in description
    assert "refine the query" in description


@pytest.mark.asyncio
async def test_returns_formatted_results() -> None:
    results = [
        _FakeResult(
            item=_FakeItem(
                "User prefers dark mode.", created_at="2026-05-01T10:00:00Z"
            ),
            score=0.95,
        ),
        _FakeResult(item=_FakeItem("Project uses OAuth2."), score=0.82),
    ]
    tool = SearchMemoryTool(_make_store(results))
    output = await tool.execute(query="preferences")

    assert "Found 2 memories" in output
    assert "dark mode" in output
    assert "0.95" in output
    assert "2026-05-01" in output
    assert "OAuth2" in output
    assert "0.82" in output


@pytest.mark.asyncio
async def test_no_results() -> None:
    tool = SearchMemoryTool(_make_store([]))
    output = await tool.execute(query="something obscure")
    assert output == "No memories found."


@pytest.mark.asyncio
async def test_passes_top_k_to_store() -> None:
    store = _make_store([])
    tool = SearchMemoryTool(store, user_id="alice")
    await tool.execute(query="test", top_k=3)
    store.search_memory.assert_called_once_with(
        user_id="alice", query="test", top_k=3, search_mode="hybrid"
    )


@pytest.mark.asyncio
async def test_store_error_returns_error_string() -> None:
    store = MagicMock()
    store.search_memory.side_effect = RuntimeError("db locked")
    tool = SearchMemoryTool(store)
    output = await tool.execute(query="anything")
    assert output.startswith("Error:")
    assert "db locked" in output


def test_validates_missing_query() -> None:
    tool = SearchMemoryTool(MagicMock())
    errors = tool.validate_params({})
    assert any("query" in e for e in errors)


def test_validates_top_k_range() -> None:
    tool = SearchMemoryTool(MagicMock())
    errors = tool.validate_params({"query": "x", "top_k": 0})
    assert any("top_k" in e for e in errors)
