from __future__ import annotations

from pathlib import Path
from nanobot.agent.context import DefaultContextAssembler
from nanobot.agent.memory_planner import (
    DefaultMemoryRetrievalPlanner,
    HeuristicMemoryRetrievalPlanner,
)
from nanobot.core.contracts import (
    MemoryItem,
    MemoryRetrievalPlan,
)
from nanobot.core.runtime_messages import RuntimeMessage


def _make_workspace(tmp_path: Path) -> Path:
    workspace = tmp_path / "workspace"
    workspace.mkdir(parents=True)
    return workspace


def test_memory_retrieval_planner_contract_uses_l1_history_before_expanding_scope() -> (
    None
):
    planner = HeuristicMemoryRetrievalPlanner(
        MemoryRetrievalPlan(mode="l2_only", top_k=4)
    )

    matching = planner.plan(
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
    unresolved = planner.plan(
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

    assert matching.mode == "l2_only"
    assert unresolved.mode == "l2_l3"
    assert unresolved.metadata["planner_trigger"] == "unresolved_reference"


def test_default_memory_retrieval_planner_contract_is_plain_passthrough() -> None:
    planner = DefaultMemoryRetrievalPlanner(
        MemoryRetrievalPlan(mode="l2_only", top_k=2, metadata={"source": "default"})
    )

    plan = planner.plan(
        session_key="cli:direct",
        user_text="Do you remember our earlier conversation?",
        l1_history=[{"role": "user", "content": "We discussed the insurance claim."}],
    )

    assert plan.mode == "l2_only"
    assert plan.top_k == 2
    assert plan.metadata == {"source": "default"}


def test_context_assembler_contract_only_uses_external_memory_inputs(
    tmp_path: Path,
) -> None:
    workspace = _make_workspace(tmp_path)
    (workspace / "memory").mkdir(parents=True)
    (workspace / "memory" / "MEMORY.md").write_text(
        "file-memory sentinel", encoding="utf-8"
    )

    assembler = DefaultContextAssembler(workspace)
    messages = assembler.build_runtime_messages(
        history=[],
        current_message="hello",
        external_memory=[MemoryItem(text="## Long-term Memory\nexternal sentinel")],
    )

    system_prompt = messages[0].content
    assert "external sentinel" in system_prompt
    assert "file-memory sentinel" not in system_prompt


def test_context_assembler_contract_builds_runtime_messages(tmp_path: Path) -> None:
    workspace = _make_workspace(tmp_path)
    assembler = DefaultContextAssembler(workspace)

    messages = assembler.build_runtime_messages(
        history=[{"role": "assistant", "content": "previous"}],
        current_message="hello",
        channel="cli",
        chat_id="direct",
    )

    assert isinstance(messages[0], RuntimeMessage)
    assert messages[0].role == "system"
    assert messages[-1].role == "user"
