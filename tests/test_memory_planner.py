from __future__ import annotations

from nanobot.agent.memory_planner import DefaultMemoryQueryPlanner, HeuristicMemoryQueryPlanner
from nanobot.core.contracts import MemoryQuery


def test_default_memory_query_planner_returns_configured_query_for_normal_turn() -> None:
    planner = DefaultMemoryQueryPlanner(
        MemoryQuery(mode="l2_only", top_k=3, metadata={"source": "default"})
    )

    query = planner.plan(
        session_key="cli:direct",
        user_text="Can you summarize this note?",
        l1_history=[],
    )

    assert query.mode == "l2_only"
    assert query.top_k == 3
    assert query.metadata == {"source": "default"}


def test_default_memory_query_planner_preserves_explicit_l2_l3_default() -> None:
    planner = DefaultMemoryQueryPlanner(
        MemoryQuery(mode="l2_l3", top_k=2, metadata={"source": "compat"})
    )

    query = planner.plan(
        session_key="cli:direct",
        user_text="What's the weather today?",
        l1_history=[],
    )

    assert query.mode == "l2_l3"
    assert query.top_k == 2
    assert query.metadata == {"source": "compat"}


def test_heuristic_memory_query_planner_upgrades_to_l2_l3_for_recall_cue() -> None:
    planner = HeuristicMemoryQueryPlanner(MemoryQuery(mode="l2_only", top_k=5))

    query = planner.plan(
        session_key="cli:direct",
        user_text="Do you remember what I said last month about my insurance claim?",
        l1_history=[],
    )

    assert query.mode == "l2_l3"
    assert query.top_k == 5
    assert query.metadata["planner_trigger"] == "hard_recall_cue"


def test_heuristic_memory_query_planner_detects_chinese_recall_cue() -> None:
    planner = HeuristicMemoryQueryPlanner(MemoryQuery(mode="l2_only", top_k=4))

    query = planner.plan(
        session_key="cli:direct",
        user_text="你还记得我之前提过的那个健身计划吗？",
        l1_history=[],
    )

    assert query.mode == "l2_l3"
    assert query.top_k == 4
    assert query.metadata["planner_trigger"] == "hard_recall_cue"


def test_heuristic_memory_query_planner_keeps_l2_only_when_recent_history_matches() -> None:
    planner = HeuristicMemoryQueryPlanner(MemoryQuery(mode="l2_only", top_k=4))

    query = planner.plan(
        session_key="cli:direct",
        user_text="Do you remember the insurance claim details?",
        l1_history=[
            {"role": "user", "content": "Let's discuss the insurance claim details for my dad."},
            {
                "role": "assistant",
                "content": "Sure, the insurance claim needs the policy number and receipts.",
            },
        ],
    )

    assert query.mode == "l2_only"
    assert "planner_trigger" not in query.metadata


def test_heuristic_memory_query_planner_uses_l2_l3_for_unresolved_reference() -> None:
    planner = HeuristicMemoryQueryPlanner(MemoryQuery(mode="l2_only", top_k=4))

    query = planner.plan(
        session_key="cli:direct",
        user_text="Can you summarize that plan again?",
        l1_history=[
            {"role": "user", "content": "Let's talk about dinner options for tonight."},
            {"role": "assistant", "content": "We can try the new ramen place downtown."},
        ],
    )

    assert query.mode == "l2_l3"
    assert query.metadata["planner_trigger"] == "unresolved_reference"
