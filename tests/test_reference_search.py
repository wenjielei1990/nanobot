from __future__ import annotations

from pathlib import Path

from nanobot.agent.context import DefaultContextAssembler
from nanobot.agent.query_sketch import DefaultQuerySketcher
from nanobot.agent.reference_search import (
    DefaultReferenceSearcher,
    DefaultReferenceSearchPlanner,
    enrich_reference_search_plan_from_memory,
)
from nanobot.core.contracts import (
    MemoryItem,
    MemoryRetrievalPlan,
    ReferenceSearchPlan,
    ReferenceSnippet,
)


def _make_workspace(tmp_path: Path) -> Path:
    workspace = tmp_path / "workspace"
    workspace.mkdir(parents=True)
    return workspace


def test_reference_search_planner_marks_internal_exact_queries_as_hard() -> None:
    planner = DefaultReferenceSearchPlanner()

    plan = planner.plan(
        session_key="cli:direct",
        user_text="我上个月和谁一起吃饭？",
        l1_history=[],
    )

    assert plan.level == "hard"
    assert plan.knowledge_scope == "internal"
    assert "transcript" in plan.source_types
    assert plan.metadata["route_kind"] == "internal-only"


def test_reference_search_planner_marks_mixed_queries_as_hybrid() -> None:
    planner = DefaultReferenceSearchPlanner()
    sketcher = DefaultQuerySketcher()

    plan = planner.plan(
        session_key="cli:direct",
        user_text="我上次提到的那家餐厅现在几点关门？",
        l1_history=[],
        query_sketch=sketcher.sketch(
            user_text="我上次提到的那家餐厅现在几点关门？",
            l1_history=[],
        ),
    )

    assert plan.knowledge_scope == "mixed"
    assert plan.level in {"soft", "hard"}
    assert "transcript" in plan.source_types
    assert plan.metadata["route_kind"] == "hybrid"
    assert plan.metadata["query_sketch_present"] is True


def test_query_sketcher_marks_mixed_recent_queries_as_slow() -> None:
    sketcher = DefaultQuerySketcher()

    sketch = sketcher.sketch(
        user_text="我上次提到的那家餐厅现在几点关门？",
        l1_history=[],
    )

    assert sketch.knowledge_scope == "mixed"
    assert sketch.evidence_mode == "exact"
    assert sketch.reasoning_hint == "SLOW_REQUIRED"
    assert sketch.entity_kind == "restaurant"
    assert sketch.internal_resolution_required is True


def test_reference_plan_can_be_enriched_from_memory_hints() -> None:
    enriched = enrich_reference_search_plan_from_memory(
        ReferenceSearchPlan(
            level="soft", knowledge_scope="internal", source_types=["transcript"]
        ),
        memory_retrieval_plan=MemoryRetrievalPlan(mode="l2_l3"),
        external_memory=[MemoryItem(text="remember", source="file_memory")],
    )

    assert enriched.level == "soft"
    assert enriched.knowledge_scope == "internal"
    assert enriched.metadata["memory_plan_mode"] == "l2_l3"
    assert enriched.metadata["abstract_memory_present"] is True
    assert enriched.metadata["memory_hint_sources"] == ["file_memory"]


def test_default_reference_searcher_can_search_workspace_files(tmp_path: Path) -> None:
    workspace = _make_workspace(tmp_path)
    app = workspace / "app.py"
    app.write_text(
        "API_NAME = 'nanobot'\nDEFAULT_MODEL = 'test-model'\n", encoding="utf-8"
    )
    searcher = DefaultReferenceSearcher(workspace=workspace)

    snippets = searcher.search(
        session_key="cli:direct",
        user_text="app.py 里的 DEFAULT_MODEL 是什么？",
        l1_history=[],
        plan=ReferenceSearchPlan(
            level="hard",
            knowledge_scope="internal",
            source_types=["workspace"],
            query_text="app.py DEFAULT_MODEL",
            query_mode="workspace",
        ),
    )

    assert snippets
    assert snippets[0].source_type == "workspace"
    assert snippets[0].source_ref == "app.py"
    assert "DEFAULT_MODEL" in snippets[0].text


def test_context_assembler_separates_abstract_memory_and_reference(
    tmp_path: Path,
) -> None:
    workspace = _make_workspace(tmp_path)
    assembler = DefaultContextAssembler(workspace)

    messages = assembler.build_runtime_messages(
        history=[],
        current_message="hello",
        external_memory=[
            MemoryItem(text="## Long-term Memory\nprefers concise answers")
        ],
        reference_search_plan=ReferenceSearchPlan(
            level="hard", knowledge_scope="internal"
        ),
        reference_snippets=[
            ReferenceSnippet(
                text="昨天你和 Example Friend 一起吃了晚饭。",
                source_type="transcript",
                source_ref="u1",
                title="user",
            )
        ],
    )

    system_prompt = messages[0].content
    assert "# Abstract Memory" in system_prompt
    assert "# Reference" in system_prompt
    assert "prefers concise answers" in system_prompt
    assert "Example Friend" in system_prompt


def test_context_assembler_warns_when_hard_reference_is_missing(tmp_path: Path) -> None:
    workspace = _make_workspace(tmp_path)
    assembler = DefaultContextAssembler(workspace)

    system_prompt = assembler.build_system_prompt(
        external_memory=[],
        reference_search_plan=ReferenceSearchPlan(
            level="hard", knowledge_scope="internal"
        ),
        reference_snippets=[],
    )

    assert "# Reference Status" in system_prompt
