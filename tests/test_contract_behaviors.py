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


class _RecordingTranscriptStore:
    def __init__(self) -> None:
        self.entries_by_key: dict[str, list[dict]] = {}

    def append_entries(self, key: str, entries: list[dict]) -> None:
        self.entries_by_key.setdefault(key, []).extend(dict(entry) for entry in entries)

    def read_entries(self, key: str) -> list[dict]:
        return list(self.entries_by_key.get(key, []))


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
    transcript_entries = store.transcript_store.read_entries(key)
    assert [entry["content"] for entry in transcript_entries] == [
        "Track my insurance claim.",
        "I will keep that in mind.",
    ]

    store.reset(session)

    reloaded = store.get_or_create(key)
    assert store.get_history(reloaded, max_messages=10) == []
    assert store.get_unconsolidated_count(reloaded) == 0


def test_session_store_contract_allows_injected_transcript_store(tmp_path: Path) -> None:
    workspace = _make_workspace(tmp_path)
    transcript_store = _RecordingTranscriptStore()
    store = JsonlSessionStore(workspace, transcript_store=transcript_store)
    session = store.get_or_create("cli:direct")

    store.append_entries(
        session,
        [
            {
                "role": "user",
                "content": "hello transcript",
                "timestamp": "2026-03-27T10:00:00",
            }
        ],
    )

    assert [entry["content"] for entry in transcript_store.read_entries("cli:direct")] == [
        "hello transcript"
    ]


def test_session_store_contract_physically_compacts_after_consolidation(tmp_path: Path) -> None:
    workspace = _make_workspace(tmp_path)
    store = JsonlSessionStore(workspace)
    session = store.get_or_create("cli:direct")

    entries = [
        {
            "role": "user",
            "content": f"msg{i}",
            "timestamp": f"2026-03-27T10:{i:02d}:00",
        }
        for i in range(60)
    ]
    store.append_entries(session, entries)
    store.save(session)

    state = ConsolidationState(
        key=session.key,
        messages=list(session.messages),
        last_consolidated=35,
    )
    store.apply_consolidation_result(session, state)

    assert session.last_consolidated == 0
    assert len(session.messages) == 25
    assert session.messages[0]["content"] == "msg35"
    assert session.messages[-1]["content"] == "msg59"
    transcript_entries = store.transcript_store.read_entries("cli:direct")
    assert len(transcript_entries) == 60
    assert transcript_entries[0]["content"] == "msg0"
    assert transcript_entries[-1]["content"] == "msg59"

    store.invalidate("cli:direct")
    reloaded = store.get_or_create("cli:direct")
    assert reloaded.last_consolidated == 0
    assert len(reloaded.messages) == 25
    assert reloaded.messages[0]["content"] == "msg35"
    assert reloaded.messages[-1]["content"] == "msg59"


def test_session_store_contract_preserves_history_view_across_physical_compaction(
    tmp_path: Path,
) -> None:
    workspace = _make_workspace(tmp_path)
    store = JsonlSessionStore(workspace)
    session = store.get_or_create("cli:direct")

    store.append_entries(
        session,
        [
            {
                "role": "user",
                "content": f"msg{i}",
                "timestamp": f"2026-03-27T10:{i:02d}:00",
            }
            for i in range(60)
        ],
    )

    session.last_consolidated = 35
    history_before = store.get_history(session, max_messages=50)

    state = ConsolidationState(
        key=session.key,
        messages=list(session.messages),
        last_consolidated=35,
    )
    store.apply_consolidation_result(session, state)
    history_after = store.get_history(session, max_messages=50)

    assert history_before == history_after


def test_session_store_contract_archive_all_writes_full_tail_to_transcript(tmp_path: Path) -> None:
    workspace = _make_workspace(tmp_path)
    store = JsonlSessionStore(workspace)
    session = store.get_or_create("cli:direct")
    store.append_entries(
        session,
        [
            {
                "role": "user",
                "content": f"tail{i}",
                "timestamp": f"2026-03-27T11:{i:02d}:00",
            }
            for i in range(4)
        ],
    )
    snapshot = store.snapshot_unconsolidated(session)

    state = ConsolidationState(
        key=snapshot.key,
        messages=list(snapshot.messages),
        last_consolidated=0,
    )
    store.apply_consolidation_result(snapshot, state, archive_all=True)

    transcript_entries = store.transcript_store.read_entries("cli:direct")
    assert [entry["content"] for entry in transcript_entries] == [
        "tail0",
        "tail1",
        "tail2",
        "tail3",
    ]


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
    transcript_entries = store.transcript_store.read_entries("cli:direct")
    assert len(transcript_entries) == 1
    assert transcript_entries[0]["role"] == "user"
    assert transcript_entries[0]["content"] == [{"type": "text", "text": "[image]"}]
    assert "timestamp" in transcript_entries[0]


def test_session_store_contract_backfills_existing_active_history_before_new_transcript_append(
    tmp_path: Path,
) -> None:
    workspace = _make_workspace(tmp_path)
    store = JsonlSessionStore(workspace)
    session = store.get_or_create("cli:direct")

    session.messages = [
        {
            "role": "user",
            "content": "older-turn",
            "timestamp": "2026-03-27T09:00:00",
        }
    ]
    session.transcript_synced_count = 0
    store.save(session)
    store.invalidate("cli:direct")

    reloaded = store.get_or_create("cli:direct")
    store.append_entries(
        reloaded,
        [
            {
                "role": "assistant",
                "content": "new-turn",
                "timestamp": "2026-03-27T09:00:01",
            }
        ],
    )

    transcript_entries = store.transcript_store.read_entries("cli:direct")
    assert [entry["content"] for entry in transcript_entries] == ["older-turn", "new-turn"]


def test_session_store_contract_does_not_duplicate_eagerly_recorded_user_message(
    tmp_path: Path,
) -> None:
    workspace = _make_workspace(tmp_path)
    store = JsonlSessionStore(workspace)
    session = store.get_or_create("cli:direct")

    store.record_accepted_user_message(
        session,
        content="hello",
        media=[],
        timestamp="2026-03-27T09:00:00",
    )
    store.append_entries(
        session,
        [
            {
                "role": "user",
                "content": "hello",
                "timestamp": "2026-03-27T09:00:00",
            },
            {
                "role": "assistant",
                "content": "hi there",
                "timestamp": "2026-03-27T09:00:01",
            },
        ],
    )

    transcript_entries = store.transcript_store.read_entries("cli:direct")
    assert [(entry["role"], entry["content"]) for entry in transcript_entries] == [
        ("user", "hello"),
        ("assistant", "hi there"),
    ]
    assert session.accepted_transcript_only_count == 0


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
