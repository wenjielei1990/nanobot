from __future__ import annotations

from pathlib import Path

import pytest

from nanobot.agent.context import DefaultContextAssembler
from nanobot.agent.memory import FileMemoryBackend
from nanobot.agent.memory_planner import DefaultMemoryQueryPlanner, HeuristicMemoryQueryPlanner
from nanobot.core.contracts import ConsolidationState, MemoryItem, MemoryQuery
from nanobot.core.runtime_messages import RuntimeMessage
from nanobot.providers.base import LLMResponse, ToolCallRequest
from nanobot.session.jsonl_session_store import JsonlSessionStore


class _FakeConsolidationProvider:
    async def chat_with_retry(self, **kwargs) -> LLMResponse:
        del kwargs
        return LLMResponse(
            content=None,
            tool_calls=[
                ToolCallRequest(
                    id="call_1",
                    name="save_memory",
                    arguments={
                        "history_entry": "[2026-03-27 10:00] Discussed insurance claim status.",
                        "memory_update": "- User is tracking an insurance claim.\n",
                    },
                )
            ],
        )


def _make_workspace(tmp_path: Path) -> Path:
    workspace = tmp_path / "workspace"
    workspace.mkdir(parents=True)
    return workspace


def test_session_store_contract_supports_append_history_and_reset(tmp_path: Path) -> None:
    workspace = _make_workspace(tmp_path)
    store = JsonlSessionStore(workspace)
    key = "cli:direct"
    session = store.get_or_create(key)

    store.append_entries(
        session,
        [
            {
                "role": "user",
                "content": "Track my insurance claim.",
                "timestamp": "2026-03-27T10:00:00",
            },
            {
                "role": "assistant",
                "content": "I will keep that in mind.",
                "timestamp": "2026-03-27T10:00:01",
            },
        ],
    )

    history = store.get_history(session, max_messages=10)
    assert [entry["role"] for entry in history] == ["user", "assistant"]
    assert history[0]["content"] == "Track my insurance claim."
    assert store.get_unconsolidated_count(session) == 2

    store.reset(session)

    reloaded = store.get_or_create(key)
    assert store.get_history(reloaded, max_messages=10) == []
    assert store.get_unconsolidated_count(reloaded) == 0


def test_session_store_contract_persists_turn_messages_with_runtime_context_stripped(
    tmp_path: Path,
) -> None:
    workspace = _make_workspace(tmp_path)
    store = JsonlSessionStore(workspace)
    session = store.get_or_create("cli:direct")

    store.persist_turn_messages(
        session,
        [
            {
                "role": "user",
                "content": [
                    {
                        "type": "text",
                        "text": DefaultContextAssembler._RUNTIME_CONTEXT_TAG
                        + "\nCurrent Time: now (UTC)",
                    },
                    {"type": "image_url", "image_url": {"url": "data:image/png;base64,abc"}},
                ],
            }
        ],
        skip=0,
        runtime_context_tag=DefaultContextAssembler._RUNTIME_CONTEXT_TAG,
        tool_result_max_chars=500,
    )

    history = store.get_history(session, max_messages=10)
    assert history == [{"role": "user", "content": [{"type": "text", "text": "[image]"}]}]


@pytest.mark.asyncio
async def test_memory_backend_contract_consolidates_from_consolidation_state(
    tmp_path: Path,
) -> None:
    workspace = _make_workspace(tmp_path)
    backend = FileMemoryBackend(workspace)
    provider = _FakeConsolidationProvider()
    state = ConsolidationState(
        key="cli:direct",
        messages=[
            {
                "role": "user",
                "content": "Please remember that I have an insurance claim in progress.",
                "timestamp": "2026-03-27T10:00:00",
            },
            {
                "role": "assistant",
                "content": "Understood, I will track the insurance claim context.",
                "timestamp": "2026-03-27T10:00:01",
            },
        ],
        last_consolidated=0,
    )

    result = await backend.consolidate(
        state,
        provider,
        "test-model",
        archive_all=True,
        memory_window=50,
    )

    assert result is True
    assert "insurance claim" in backend.read_long_term().lower()
    assert "Discussed insurance claim status." in backend.history_file.read_text(encoding="utf-8")


def test_memory_query_planner_contract_uses_l1_history_before_expanding_scope() -> None:
    planner = HeuristicMemoryQueryPlanner(MemoryQuery(mode="l2_only", top_k=4))

    matching = planner.plan(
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
    unresolved = planner.plan(
        session_key="cli:direct",
        user_text="Can you summarize that plan again?",
        l1_history=[
            {"role": "user", "content": "Let's talk about dinner options for tonight."},
            {"role": "assistant", "content": "We can try the new ramen place downtown."},
        ],
    )

    assert matching.mode == "l2_only"
    assert unresolved.mode == "l2_l3"
    assert unresolved.metadata["planner_trigger"] == "unresolved_reference"


def test_default_memory_query_planner_contract_is_plain_passthrough() -> None:
    planner = DefaultMemoryQueryPlanner(
        MemoryQuery(mode="l2_only", top_k=2, metadata={"source": "default"})
    )

    query = planner.plan(
        session_key="cli:direct",
        user_text="Do you remember our earlier conversation?",
        l1_history=[{"role": "user", "content": "We discussed the insurance claim."}],
    )

    assert query.mode == "l2_only"
    assert query.top_k == 2
    assert query.metadata == {"source": "default"}


def test_context_assembler_contract_only_uses_external_memory_inputs(tmp_path: Path) -> None:
    workspace = _make_workspace(tmp_path)
    (workspace / "memory").mkdir(parents=True)
    (workspace / "memory" / "MEMORY.md").write_text("file-memory sentinel", encoding="utf-8")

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
