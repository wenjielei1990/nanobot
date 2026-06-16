from __future__ import annotations

from nanobot.agent.memory_planner import (
    DefaultMemoryRetrievalPlanner,
    HeuristicMemoryRetrievalPlanner,
)
from nanobot.core.contracts import MemoryRetrievalPlan, QuerySketch


def test_default_memory_retrieval_planner_returns_configured_plan_for_normal_turn() -> (
    None
):
    planner = DefaultMemoryRetrievalPlanner(
        MemoryRetrievalPlan(mode="l2_only", top_k=3, metadata={"source": "default"})
    )

    plan = planner.plan(
        session_key="cli:direct",
        user_text="Can you summarize this note?",
        l1_history=[],
    )

    assert plan.mode == "l2_only"
    assert plan.top_k == 3
    assert plan.metadata == {"source": "default"}


def test_default_memory_retrieval_planner_preserves_explicit_l2_l3_default() -> None:
    planner = DefaultMemoryRetrievalPlanner(
        MemoryRetrievalPlan(mode="l2_l3", top_k=2, metadata={"source": "compat"})
    )

    plan = planner.plan(
        session_key="cli:direct",
        user_text="What's the weather today?",
        l1_history=[],
    )

    assert plan.mode == "l2_l3"
    assert plan.top_k == 2
    assert plan.metadata == {"source": "compat"}


def test_heuristic_memory_retrieval_planner_upgrades_to_l2_l3_for_recall_cue() -> None:
    planner = HeuristicMemoryRetrievalPlanner(
        MemoryRetrievalPlan(mode="l2_only", top_k=5)
    )

    plan = planner.plan(
        session_key="cli:direct",
        user_text="Do you remember what I said last month about my insurance claim?",
        l1_history=[],
    )

    assert plan.mode == "l2_l3"
    assert plan.top_k == 5
    assert plan.metadata["planner_trigger"] == "hard_recall_cue"


def test_heuristic_memory_retrieval_planner_detects_chinese_recall_cue() -> None:
    planner = HeuristicMemoryRetrievalPlanner(
        MemoryRetrievalPlan(mode="l2_only", top_k=4)
    )

    plan = planner.plan(
        session_key="cli:direct",
        user_text="你还记得我之前提过的那个健身计划吗？",
        l1_history=[],
    )

    assert plan.mode == "l2_l3"
    assert plan.top_k == 4
    assert plan.metadata["planner_trigger"] == "hard_recall_cue"


def test_heuristic_memory_retrieval_planner_keeps_l2_only_when_recent_history_matches() -> (
    None
):
    planner = HeuristicMemoryRetrievalPlanner(
        MemoryRetrievalPlan(mode="l2_only", top_k=4)
    )

    plan = planner.plan(
        session_key="cli:direct",
        user_text="Do you remember the insurance claim details?",
        l1_history=[
            {
                "role": "user",
                "content": "Let's discuss the insurance claim details for my dad.",
            },
            {
                "role": "assistant",
                "content": "Sure, the insurance claim needs the policy number and receipts.",
            },
        ],
    )

    assert plan.mode == "l2_only"
    assert "planner_trigger" not in plan.metadata


def test_heuristic_memory_retrieval_planner_uses_l2_l3_for_unresolved_reference() -> (
    None
):
    planner = HeuristicMemoryRetrievalPlanner(
        MemoryRetrievalPlan(mode="l2_only", top_k=4)
    )

    plan = planner.plan(
        session_key="cli:direct",
        user_text="Can you summarize that plan again?",
        l1_history=[
            {"role": "user", "content": "Let's talk about dinner options for tonight."},
            {
                "role": "assistant",
                "content": "We can try the new ramen place downtown.",
            },
        ],
    )

    assert plan.mode == "l2_l3"
    assert plan.metadata["planner_trigger"] == "unresolved_reference"


def test_heuristic_memory_retrieval_planner_respects_query_sketch_view_hint() -> None:
    planner = HeuristicMemoryRetrievalPlanner(
        MemoryRetrievalPlan(mode="l2_only", top_k=4)
    )

    plan = planner.plan(
        session_key="cli:direct",
        user_text="最近我们主要在忙什么？",
        l1_history=[],
        query_sketch=QuerySketch(
            view_hint="recent_episodic", reasoning_hint="FAST_THEN_ESCALATE"
        ),
    )

    assert plan.mode == "l2_l3"
    assert plan.metadata["planner_trigger"] == "query_sketch:recent_episodic"
