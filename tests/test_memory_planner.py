from __future__ import annotations

from nanobot.agent.memory_planner import DefaultMemoryQueryPlanner
from nanobot.core.contracts import MemoryQuery


def test_default_memory_query_planner_keeps_default_mode_for_normal_turn() -> None:
    planner = DefaultMemoryQueryPlanner(MemoryQuery(mode="l2_only", top_k=3, metadata={"source": "default"}))

    query = planner.plan(
        session_key="cli:direct",
        user_text="Can you summarize this note?",
        l1_history=[],
    )

    assert query.mode == "l2_only"
    assert query.top_k == 3
    assert query.metadata["source"] == "default"
    assert "planner" not in query.metadata
    assert "planner_trigger" not in query.metadata


def test_default_memory_query_planner_upgrades_to_l2_l3_for_recall_cue() -> None:
    planner = DefaultMemoryQueryPlanner(MemoryQuery(mode="l2_only", top_k=5))

    query = planner.plan(
        session_key="cli:direct",
        user_text="Do you remember what I said last month about my insurance claim?",
        l1_history=[],
    )

    assert query.mode == "l2_l3"
    assert query.top_k == 5
    assert query.metadata["planner_trigger"] == "recall_cue"


def test_default_memory_query_planner_detects_chinese_recall_cue() -> None:
    planner = DefaultMemoryQueryPlanner(MemoryQuery(mode="l2_only", top_k=4))

    query = planner.plan(
        session_key="cli:direct",
        user_text="你还记得我之前提过的那个健身计划吗？",
        l1_history=[],
    )

    assert query.mode == "l2_l3"
    assert query.top_k == 4
    assert query.metadata["planner_trigger"] == "recall_cue"


def test_default_memory_query_planner_preserves_explicit_l2_l3_default() -> None:
    planner = DefaultMemoryQueryPlanner(MemoryQuery(mode="l2_l3", top_k=2, metadata={"source": "compat"}))

    query = planner.plan(
        session_key="cli:direct",
        user_text="What's the weather today?",
        l1_history=[],
    )

    assert query.mode == "l2_l3"
    assert query.top_k == 2
    assert query.metadata["source"] == "compat"
