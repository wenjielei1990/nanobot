from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from nanobot.agent.context import DefaultContextAssembler
from nanobot.agent.loop import AgentLoop
from nanobot.agent.memory import FileMemoryBackend
from nanobot.agent.memory_coordinator import MemoryCoordinator
from nanobot.agent.memory_planner import (
    DefaultMemoryRetrievalPlanner,
    HeuristicMemoryRetrievalPlanner,
)
from nanobot.agent.query_preflight import QueryPreflightPipeline
from nanobot.agent.reference_search import (
    DefaultReferenceSearcher,
    DefaultReferenceSearchPlanner,
)
from nanobot.agent.tools.registry import ToolRegistry
from nanobot.agent.turn_persistence import TurnPersistencePipeline
from nanobot.core.contracts import (
    ConsolidationState,
    LLMOptions,
    MemoryItem,
    MemoryRetrievalPlan,
)
from nanobot.core.runtime_messages import MessageNormalizer, RuntimeMessage
from nanobot.core.runtime_request import RuntimeRequest
from nanobot.providers.base import LLMResponse, ToolCallRequest
from nanobot.session.jsonl_session_store import JsonlSessionStore
from nanobot.session.jsonl_transcript_store import JsonlTranscriptStore
from nanobot.session.recovery_loader import SessionRecoveryLoader


class _RecordingTranscriptStore:
    def __init__(self) -> None:
        self.entries_by_key: dict[str, list[dict]] = {}

    def append_user_message(
        self,
        key: str,
        *,
        message_id: str,
        content: str,
        media: list[str],
        timestamp,
    ) -> None:
        entry_content: str | list[dict] = content
        if media:
            blocks: list[dict] = []
            if content:
                blocks.append({"type": "text", "text": content})
            blocks.extend(
                {"type": "image_url", "image_url": {"url": item}} for item in media
            )
            entry_content = blocks
        self.append_entries(
            key,
            [
                {
                    "role": "user",
                    "message_id": message_id,
                    "content": entry_content,
                    "timestamp": str(timestamp),
                }
            ],
        )

    def append_entries(self, key: str, entries: list[dict]) -> None:
        self.entries_by_key.setdefault(key, []).extend(dict(entry) for entry in entries)

    def append_runtime_messages(
        self,
        key: str,
        messages: list[RuntimeMessage],
        *,
        skip: int,
    ) -> None:
        self.append_entries(
            key,
            [
                dict(entry)
                for entry in MessageNormalizer.to_message_dicts(messages[skip:])
            ],
        )

    def read_entries(self, key: str) -> list[dict]:
        return list(self.entries_by_key.get(key, []))

    def read_recent_entries(self, key: str, *, target_count: int) -> list[dict]:
        if target_count <= 0:
            return []
        return list(self.entries_by_key.get(key, []))[-target_count:]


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


class _FailingIngestMemoryBackend(FileMemoryBackend):
    async def ingest_turns(
        self, *, session_key: str, turns: list[dict[str, object]]
    ) -> None:
        del session_key, turns
        raise RuntimeError("ingest failed")


def _make_workspace(tmp_path: Path) -> Path:
    workspace = tmp_path / "workspace"
    workspace.mkdir(parents=True)
    return workspace


def _make_loop(
    *,
    workspace: Path,
    provider,
    session_store,
    transcript_store,
    memory_backend=None,
    memory_retrieval_planner=None,
    tools=None,
    memory_window: int = 100,
) -> AgentLoop:
    resolved_memory_backend = memory_backend or FileMemoryBackend(workspace)
    resolved_memory_retrieval_planner = (
        memory_retrieval_planner or DefaultMemoryRetrievalPlanner()
    )
    context_assembler = DefaultContextAssembler(workspace)
    llm_options = LLMOptions(model="test-model")
    memory_coordinator = MemoryCoordinator(
        session_store=session_store,
        memory_backend=resolved_memory_backend,
        provider=provider,
        model=llm_options.model,
        memory_window=memory_window,
    )
    return AgentLoop(
        provider=provider,
        llm_options=llm_options,
        max_iterations=40,
        context_assembler=context_assembler,
        query_preflight_pipeline=QueryPreflightPipeline(
            session_store=session_store,
            memory_retrieval_planner=resolved_memory_retrieval_planner,
            memory_backend=resolved_memory_backend,
            reference_search_planner=DefaultReferenceSearchPlanner(),
            reference_searcher=DefaultReferenceSearcher(),
            context_assembler=context_assembler,
            memory_window=memory_window,
        ),
        tools=tools or ToolRegistry(),
        memory_coordinator=memory_coordinator,
        turn_persistence_pipeline=TurnPersistencePipeline(
            session_store=session_store,
            transcript_store=transcript_store,
            memory_coordinator=memory_coordinator,
        ),
    )


def test_session_store_contract_supports_append_history_and_reset(
    tmp_path: Path,
) -> None:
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


def test_transcript_store_contract_appends_exact_entries(tmp_path: Path) -> None:
    workspace = _make_workspace(tmp_path)
    transcript_store = JsonlTranscriptStore(workspace)
    transcript_store.append_user_message(
        "cli:direct",
        message_id="msg-1",
        content="hello transcript",
        media=[],
        timestamp="2026-03-27T10:00:00",
    )
    transcript_store.append_entries(
        "cli:direct",
        [
            {
                "role": "assistant",
                "content": "hi there",
                "timestamp": "2026-03-27T10:00:01",
            },
        ],
    )

    assert [
        entry["content"] for entry in transcript_store.read_entries("cli:direct")
    ] == [
        "hello transcript",
        "hi there",
    ]
    assert transcript_store.read_entries("cli:direct")[0]["message_id"] == "msg-1"


def test_transcript_store_contract_shards_by_day_and_reads_recent_entries(
    tmp_path: Path,
) -> None:
    workspace = _make_workspace(tmp_path)
    transcript_store = JsonlTranscriptStore(workspace)

    transcript_store.append_user_message(
        "cli:direct",
        message_id="msg-1",
        content="day one",
        media=[],
        timestamp="2026-03-27T10:00:00",
    )
    transcript_store.append_entries(
        "cli:direct",
        [
            {
                "role": "assistant",
                "content": "reply one",
                "timestamp": "2026-03-27T10:00:01",
            },
            {
                "role": "user",
                "message_id": "msg-2",
                "content": "day two",
                "timestamp": "2026-03-28T09:00:00",
            },
        ],
    )

    session_dir = workspace / "transcripts" / "cli_direct"
    assert (session_dir / "2026-03-27.jsonl").exists()
    assert (session_dir / "2026-03-28.jsonl").exists()

    assert [
        entry["content"] for entry in transcript_store.read_entries("cli:direct")
    ] == [
        "day one",
        "reply one",
        "day two",
    ]
    assert [
        entry["content"]
        for entry in transcript_store.read_recent_entries("cli:direct", target_count=2)
    ] == [
        "reply one",
        "day two",
    ]


def test_transcript_store_contract_normalizes_timestamps_to_utc_for_sharding(
    tmp_path: Path,
) -> None:
    workspace = _make_workspace(tmp_path)
    transcript_store = JsonlTranscriptStore(workspace)

    transcript_store.append_entries(
        "cli:direct",
        [
            {
                "role": "assistant",
                "content": "late local",
                "timestamp": "2026-03-27T23:30:00-07:00",
            },
        ],
    )

    session_dir = workspace / "transcripts" / "cli_direct"
    assert (session_dir / "2026-03-28.jsonl").exists()

    entries = transcript_store.read_entries("cli:direct")
    assert entries[0]["timestamp"] == "2026-03-28T06:30:00+00:00"


def test_session_recovery_loader_recovers_checkpoint_from_transcript(
    tmp_path: Path,
) -> None:
    workspace = _make_workspace(tmp_path)
    session_store = JsonlSessionStore(workspace)
    transcript_store = JsonlTranscriptStore(workspace)
    loader = SessionRecoveryLoader(
        session_store=session_store,
        transcript_store=transcript_store,
        recovery_max_messages=10,
    )

    transcript_store.append_entries(
        "cli:direct",
        [
            {
                "role": "user",
                "message_id": "msg-1",
                "content": "hello from transcript",
                "timestamp": "2026-03-27T10:00:00+00:00",
            },
            {
                "role": "assistant",
                "content": "recovered reply",
                "timestamp": "2026-03-27T10:00:01+00:00",
            },
        ],
    )

    session = session_store.get_or_create("cli:direct")
    loader.maybe_recover(session)

    assert [entry["content"] for entry in session.messages] == [
        "hello from transcript",
        "recovered reply",
    ]
    assert session.last_consolidated == 0

    reloaded = JsonlSessionStore(workspace).get_or_create("cli:direct")
    assert [entry["content"] for entry in reloaded.messages] == [
        "hello from transcript",
        "recovered reply",
    ]


def test_session_recovery_loader_rebuilds_stale_checkpoint_from_transcript(
    tmp_path: Path,
) -> None:
    workspace = _make_workspace(tmp_path)
    session_store = JsonlSessionStore(workspace)
    transcript_store = JsonlTranscriptStore(workspace)
    loader = SessionRecoveryLoader(
        session_store=session_store,
        transcript_store=transcript_store,
        recovery_max_messages=10,
    )

    session = session_store.get_or_create("cli:direct")
    session.messages = [
        {
            "role": "user",
            "message_id": "msg-1",
            "content": "stale user",
            "timestamp": "2026-03-27T10:00:00+00:00",
        }
    ]
    session_store.save(session)

    transcript_store.append_entries(
        "cli:direct",
        [
            {
                "role": "user",
                "message_id": "msg-1",
                "content": "fresh user",
                "timestamp": "2026-03-27T10:00:00+00:00",
            },
            {
                "role": "assistant",
                "content": "fresh assistant",
                "timestamp": "2026-03-27T10:00:01+00:00",
            },
        ],
    )

    session_store.invalidate("cli:direct")
    recovered = session_store.get_or_create("cli:direct")
    loader.maybe_recover(recovered)

    assert [entry["content"] for entry in recovered.messages] == [
        "fresh user",
        "fresh assistant",
    ]


def test_session_recovery_loader_recovers_recent_user_turn_across_daily_shards(
    tmp_path: Path,
) -> None:
    workspace = _make_workspace(tmp_path)
    session_store = JsonlSessionStore(workspace)
    transcript_store = JsonlTranscriptStore(workspace)
    loader = SessionRecoveryLoader(
        session_store=session_store,
        transcript_store=transcript_store,
        recovery_max_messages=3,
    )

    session = session_store.get_or_create("cli:direct")
    session.messages = [
        {
            "role": "user",
            "message_id": "msg-old",
            "content": "old checkpoint user",
            "timestamp": "2026-03-27T23:58:00+00:00",
        },
        {
            "role": "assistant",
            "content": "old checkpoint assistant",
            "timestamp": "2026-03-27T23:58:05+00:00",
        },
    ]
    session_store.save(session)

    transcript_store.append_entries(
        "cli:direct",
        [
            {
                "role": "user",
                "message_id": "msg-1",
                "content": "day one user",
                "timestamp": "2026-03-27T23:58:00+00:00",
            },
            {
                "role": "assistant",
                "content": "day one assistant",
                "timestamp": "2026-03-27T23:58:05+00:00",
            },
            {
                "role": "user",
                "message_id": "msg-2",
                "content": "day two user",
                "timestamp": "2026-03-28T00:01:00+00:00",
            },
            {
                "role": "assistant",
                "content": "day two assistant",
                "timestamp": "2026-03-28T00:01:03+00:00",
            },
        ],
    )

    session_store.invalidate("cli:direct")
    recovered = session_store.get_or_create("cli:direct")
    loader.maybe_recover(recovered)

    assert [entry["content"] for entry in recovered.messages] == [
        "day two user",
        "day two assistant",
    ]
    assert recovered.last_consolidated == 0


def test_session_store_contract_physically_compacts_after_consolidation(
    tmp_path: Path,
) -> None:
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

    store.invalidate("cli:direct")
    reloaded = store.get_or_create("cli:direct")
    assert reloaded.last_consolidated == 0
    assert len(reloaded.messages) == 25
    assert reloaded.messages[0]["content"] == "msg35"
    assert reloaded.messages[-1]["content"] == "msg59"


def test_session_store_contract_saves_bounded_tail_checkpoint(tmp_path: Path) -> None:
    workspace = _make_workspace(tmp_path)
    store = JsonlSessionStore(workspace, checkpoint_max_messages=8)
    session = store.get_or_create("cli:direct")

    store.append_entries(
        session,
        [
            {
                "role": "user",
                "content": f"msg{i}",
                "timestamp": f"2026-03-27T10:{i:02d}:00",
            }
            for i in range(20)
        ],
    )
    session.last_consolidated = 15
    store.save(session)

    store.invalidate("cli:direct")
    reloaded = store.get_or_create("cli:direct")

    assert len(reloaded.messages) == 8
    assert [entry["content"] for entry in reloaded.messages] == [
        "msg12",
        "msg13",
        "msg14",
        "msg15",
        "msg16",
        "msg17",
        "msg18",
        "msg19",
    ]
    assert reloaded.last_consolidated == 3
    assert [
        entry["content"] for entry in store.get_history(reloaded, max_messages=20)
    ] == [
        "msg15",
        "msg16",
        "msg17",
        "msg18",
        "msg19",
    ]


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


def test_session_store_contract_archive_all_does_not_mutate_active_state(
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

    assert [entry["content"] for entry in snapshot.messages] == [
        "tail0",
        "tail1",
        "tail2",
        "tail3",
    ]
    assert snapshot.last_consolidated == 0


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
                    {
                        "type": "image_url",
                        "image_url": {"url": "data:image/png;base64,abc"},
                    },
                ],
            }
        ],
        skip=0,
        runtime_context_tag=DefaultContextAssembler._RUNTIME_CONTEXT_TAG,
        tool_result_max_chars=500,
    )

    history = store.get_history(session, max_messages=10)
    assert history == [
        {"role": "user", "content": [{"type": "text", "text": "[image]"}]}
    ]


@pytest.mark.asyncio
async def test_agent_loop_records_exact_transcript_separately_from_session_checkpoint(
    tmp_path: Path,
) -> None:
    workspace = _make_workspace(tmp_path)
    session_store = JsonlSessionStore(workspace)
    transcript_store = _RecordingTranscriptStore()
    provider = MagicMock()
    provider.get_default_model.return_value = "test-model"
    provider.chat_with_retry = AsyncMock(
        return_value=LLMResponse(content="done", tool_calls=[])
    )
    loop = _make_loop(
        workspace=workspace,
        provider=provider,
        session_store=session_store,
        transcript_store=transcript_store,
    )

    request = RuntimeRequest(
        session_key="cli:direct",
        channel="cli",
        sender_id="user",
        chat_id="direct",
        message_id="",
        content="hello",
        timestamp=session_store.get_or_create("cli:direct").updated_at,
    )
    session = session_store.get_or_create(request.session_key)
    SessionRecoveryLoader(
        session_store=session_store,
        transcript_store=transcript_store,
    ).maybe_recover(session)
    transcript_store.append_user_message(
        request.session_key,
        message_id=request.message_id,
        content=request.content,
        media=list(request.media),
        timestamp=request.timestamp,
    )
    response = await loop._process_message(
        request,
        session,
    )

    assert response is not None
    assert response.content == "done"
    transcript_entries = transcript_store.read_entries("cli:direct")
    assert [(entry["role"], entry["content"]) for entry in transcript_entries] == [
        ("user", "hello"),
        ("assistant", "done"),
    ]
    assert isinstance(transcript_entries[0]["message_id"], str)
    session = session_store.get_or_create("cli:direct")
    history = session_store.get_history(session, max_messages=10)
    assert [(entry["role"], entry["content"]) for entry in history] == [
        ("user", "hello"),
        ("assistant", "done"),
    ]
    assert transcript_entries[0]["message_id"] == history[0]["message_id"]


@pytest.mark.asyncio
async def test_agent_loop_keeps_main_flow_alive_when_turn_ingest_fails(
    tmp_path: Path,
) -> None:
    workspace = _make_workspace(tmp_path)
    session_store = JsonlSessionStore(workspace)
    transcript_store = _RecordingTranscriptStore()
    provider = MagicMock()
    provider.get_default_model.return_value = "test-model"
    provider.chat_with_retry = AsyncMock(
        return_value=LLMResponse(content="done", tool_calls=[])
    )
    backend = _FailingIngestMemoryBackend(workspace)
    loop = _make_loop(
        workspace=workspace,
        provider=provider,
        session_store=session_store,
        transcript_store=transcript_store,
        memory_backend=backend,
    )

    request = RuntimeRequest(
        session_key="cli:direct",
        channel="cli",
        sender_id="user",
        chat_id="direct",
        message_id="",
        content="hello",
        timestamp=session_store.get_or_create("cli:direct").updated_at,
    )
    session = session_store.get_or_create(request.session_key)
    SessionRecoveryLoader(
        session_store=session_store,
        transcript_store=transcript_store,
    ).maybe_recover(session)
    transcript_store.append_user_message(
        request.session_key,
        message_id=request.message_id,
        content=request.content,
        media=list(request.media),
        timestamp=request.timestamp,
    )
    response = await loop._process_message(
        request,
        session,
    )

    assert response is not None
    assert response.content == "done"
    await asyncio.sleep(0)

    transcript_entries = transcript_store.read_entries("cli:direct")
    assert [(entry["role"], entry["content"]) for entry in transcript_entries] == [
        ("user", "hello"),
        ("assistant", "done"),
    ]
    history = session_store.get_history(
        session_store.get_or_create("cli:direct"), max_messages=10
    )
    assert [(entry["role"], entry["content"]) for entry in history] == [
        ("user", "hello"),
        ("assistant", "done"),
    ]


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
    assert "Discussed insurance claim status." in backend.history_file.read_text(
        encoding="utf-8"
    )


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
