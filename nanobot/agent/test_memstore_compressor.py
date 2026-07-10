"""Tests for MemstoreCompressor, _extract_text, _parse_memory_items, _build_compress_prompt."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest
from memstore.types import AddMemoryResult
from memstore.types import MemoryItem as StoreMemoryItem

from nanobot.agent.memstore_compressor import (
    MemstoreCompressor,
    _build_compress_prompt,
    _classify_memory_candidate,
    _extract_text,
    _parse_memory_items,
)
from nanobot.agent.memstore_memory_backend import ChatTurnEntry
from nanobot.providers.base import LLMResponse

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_compressor(
    *, require_current_citation: bool = False, require_any_citation: bool = False
) -> tuple[MemstoreCompressor, MagicMock]:
    store = MagicMock()
    store.add_memory_items.return_value = AddMemoryResult(
        items=[], inserted_count=0, lineage_edge_count=0
    )
    provider = MagicMock()
    compressor = MemstoreCompressor(
        store,
        provider,
        "test-model",
        "u1",
        require_current_citation=require_current_citation,
        require_any_citation=require_any_citation,
    )
    return compressor, store


def _make_entry(
    messages: list[dict], *, source_item_id: str = "x", compressed: bool = False
) -> ChatTurnEntry:
    return ChatTurnEntry(
        messages=messages, source_item_id=source_item_id, compressed=compressed
    )


def _user_msg(text: str) -> dict:
    return {"role": "user", "content": text}


def _assistant_msg(text: str) -> dict:
    return {"role": "assistant", "content": text}


def _make_l2_item(text: str, id_: str) -> StoreMemoryItem:
    item = StoreMemoryItem(
        user_id="u1", source_item_id="s", memory_kind="conversation", text=text
    )
    item.id = id_
    return item


# ---------------------------------------------------------------------------
# _extract_text
# ---------------------------------------------------------------------------


def test_extract_text_string():
    assert _extract_text("hello world", 100) == "hello world"


def test_extract_text_truncates():
    assert _extract_text("abcde", 3) == "abc"


def test_extract_text_list_of_blocks():
    blocks = [{"type": "text", "text": "hello"}, {"type": "text", "text": "world"}]
    assert _extract_text(blocks, 100) == "hello world"


def test_extract_text_none():
    assert _extract_text(None) == ""


# ---------------------------------------------------------------------------
# _parse_memory_items
# ---------------------------------------------------------------------------


def test_parse_memory_items_object_format():
    raw = '[{"text": "fact one", "citations": ["T1", "M2"]}, {"text": "fact two", "citations": []}]'
    result = _parse_memory_items(raw)
    assert result == [("fact one", ["T1", "M2"]), ("fact two", [])]


def test_parse_memory_items_plain_string_fallback():
    result = _parse_memory_items('["fact one", "fact two"]')
    assert result == [("fact one", []), ("fact two", [])]


def test_parse_memory_items_embedded_in_prose():
    raw = 'Sure!\n[{"text": "mem a", "citations": ["T1"]}]\nDone.'
    result = _parse_memory_items(raw)
    assert result == [("mem a", ["T1"])]


def test_parse_memory_items_empty_array():
    assert _parse_memory_items("[]") == []


def test_parse_memory_items_no_array():
    assert _parse_memory_items("Nothing useful here.") == []


def test_parse_memory_items_skips_missing_text():
    raw = '[{"citations": ["T1"]}, {"text": "good", "citations": []}]'
    result = _parse_memory_items(raw)
    assert result == [("good", [])]


# ---------------------------------------------------------------------------
# _classify_memory_candidate
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ("圣克拉拉现在是晴天，气温80华氏度。", "current_weather"),
        ("现在是下午2点50分。", "current_time_or_date"),
        ("The user requested the weather for Example City.", "low_value_request_meta"),
        ("用户问过现在几点钟。", "low_value_request_meta"),
        (
            "The assistant can use the weather skill to obtain current weather.",
            "assistant_tool_process",
        ),
    ],
)
def test_classify_memory_candidate_drops_volatile_or_process_items(
    text: str, reason: str
):
    assert _classify_memory_candidate(text) == reason


@pytest.mark.parametrize(
    "text",
    [
        "User prefers concise spoken answers for simple questions.",
        "用户希望 daily briefing 包含每小时降水概率。",
        "用户住在 Example City, EX。",
        # Regression: "am"/"pm" as English verb / role, not a clock — a nearby
        # current cue must not drop these durable facts.
        "I am now living in Seattle.",
        "I am currently a graduate student.",
        "The user is currently a project manager, also known as PM.",
        # Regression: standing routines / preferences that mention weather/date
        # are durable; the durability override must keep them.
        "The user asked to be reminded of the weather every morning.",
        "The user requested that meetings never be scheduled on the anniversary date.",
    ],
)
def test_classify_memory_candidate_keeps_stable_preferences_and_facts(text: str):
    assert _classify_memory_candidate(text) is None


# ---------------------------------------------------------------------------
# _build_compress_prompt
# ---------------------------------------------------------------------------


def test_build_compress_prompt_labels_target_turns():
    from memstore.types import NodeType

    target = [
        _make_entry([_user_msg("hello"), _assistant_msg("hi")], source_item_id="src-c1")
    ]
    prompt, citation_map = _build_compress_prompt([], target, [])
    assert "[C1]" in prompt
    assert citation_map["C1"].id == "src-c1"
    assert citation_map["C1"].node_type == NodeType.SOURCE_ITEM


def test_build_compress_prompt_labels_multiple_target_turns():
    target = [
        _make_entry([_user_msg("q1")], source_item_id="src-c1"),
        _make_entry([_user_msg("q2")], source_item_id="src-c2"),
    ]
    prompt, citation_map = _build_compress_prompt([], target, [])
    assert "[C1]" in prompt
    assert "[C2]" in prompt
    assert citation_map["C1"].id == "src-c1"
    assert citation_map["C2"].id == "src-c2"


def test_build_compress_prompt_labels_prev_turns():
    from memstore.types import NodeType

    prev = [_make_entry([_user_msg("old")], source_item_id="src-t1")]
    target = [_make_entry([_user_msg("new")])]
    prompt, citation_map = _build_compress_prompt(prev, target, [])
    assert "[T1]" in prompt
    assert citation_map["T1"].id == "src-t1"
    assert citation_map["T1"].node_type == NodeType.SOURCE_ITEM
    assert "context only" in prompt


def test_build_compress_prompt_labels_l2_memories():
    from memstore.types import NodeType

    mem = _make_l2_item("a fact", "mem-1")
    target = [_make_entry([_user_msg("q")])]
    prompt, citation_map = _build_compress_prompt([], target, [mem])
    assert "[M1]" in prompt
    assert citation_map["M1"].id == "mem-1"
    assert citation_map["M1"].node_type == NodeType.MEMORY_ITEM


def test_build_compress_prompt_no_context_sections_when_empty():
    target = [_make_entry([_user_msg("q")])]
    prompt, _ = _build_compress_prompt([], target, [])
    assert "Previous turns" not in prompt
    assert "Recent memories" not in prompt
    assert "Target conversation" in prompt


# ---------------------------------------------------------------------------
# MemstoreCompressor.compress
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_compress_calls_llm_and_writes_l2_items():
    compressor, store = _make_compressor()
    compressor._provider.chat_with_retry = AsyncMock(
        return_value=LLMResponse(
            content='[{"text": "User prefers dark mode.", "citations": []}, '
            '{"text": "Project uses Python 3.13.", "citations": []}]',
            tool_calls=[],
        )
    )
    target = [
        _make_entry([_user_msg("q"), _assistant_msg("a")], source_item_id="src-1")
    ]

    result = await compressor.compress("s1", [], target, [], session_id="uuid-s1")

    assert result.success is True
    store.add_memory_items.assert_called_once()
    items = store.add_memory_items.call_args.kwargs["items"]
    assert len(items) == 2
    assert items[0].text == "User prefers dark mode."
    assert items[0].memory_kind == "conversation"
    assert items[0].memory_level == "L1"
    assert items[0].session_id == "uuid-s1"
    assert items[0].source_item_id == "src-1"  # target_entries[-1]


@pytest.mark.asyncio
async def test_compress_filters_volatile_memory_candidates_before_writing():
    compressor, store = _make_compressor()
    compressor._provider.chat_with_retry = AsyncMock(
        return_value=LLMResponse(
            content=(
                "["
                '{"text": "圣克拉拉现在是晴天，气温80华氏度。", "citations": ["C1"]},'
                '{"text": "现在是下午2点50分。", "citations": ["C1"]},'
                '{"text": "The user requested the weather for Example City.", "citations": ["C1"]},'
                '{"text": "User prefers concise spoken answers for simple questions.", "citations": ["C1"]}'
                "]"
            ),
            tool_calls=[],
        )
    )
    target = [
        _make_entry([_user_msg("天气怎么样"), _assistant_msg("现在是晴天。")], source_item_id="src-1")
    ]

    result = await compressor.compress("s1", [], target, [])

    assert result.success is True
    assert result.produced_items == [
        {
            "text": "User prefers concise spoken answers for simple questions.",
            "citations": ["C1"],
        }
    ]
    assert result.filtered_items == [
        {
            "text": "圣克拉拉现在是晴天，气温80华氏度。",
            "citations": ["C1"],
            "drop_reason": "current_weather",
        },
        {
            "text": "现在是下午2点50分。",
            "citations": ["C1"],
            "drop_reason": "current_time_or_date",
        },
        {
            "text": "The user requested the weather for Example City.",
            "citations": ["C1"],
            "drop_reason": "low_value_request_meta",
        },
    ]
    store.add_memory_items.assert_called_once()
    items = store.add_memory_items.call_args.kwargs["items"]
    assert [item.text for item in items] == [
        "User prefers concise spoken answers for simple questions."
    ]


@pytest.mark.asyncio
async def test_compress_citations_resolved_into_contributing_items():
    compressor, store = _make_compressor()
    compressor._provider.chat_with_retry = AsyncMock(
        return_value=LLMResponse(
            content='[{"text": "fact", "citations": ["T1", "M1", "C1"]}]',
            tool_calls=[],
        )
    )
    from memstore.types import NodeType

    prev = [_make_entry([_user_msg("old")], source_item_id="src-prev")]
    target = [_make_entry([_user_msg("new")], source_item_id="src-target")]
    l2_mem = _make_l2_item("old memory", "mem-1")

    await compressor.compress("s1", prev, target, [l2_mem])

    items = store.add_memory_items.call_args.kwargs["items"]
    contrib = {(r.node_type, r.id) for r in items[0].contributing_items}
    assert (NodeType.SOURCE_ITEM, "src-target") in contrib  # base + [C1]
    assert (NodeType.SOURCE_ITEM, "src-prev") in contrib  # [T1]
    assert (NodeType.MEMORY_ITEM, "mem-1") in contrib  # [M1]


@pytest.mark.asyncio
async def test_compress_empty_llm_response_returns_true_without_writing():
    compressor, store = _make_compressor()
    compressor._provider.chat_with_retry = AsyncMock(
        return_value=LLMResponse(content="[]", tool_calls=[])
    )
    target = [_make_entry([_user_msg("q")], source_item_id="src-1")]

    result = await compressor.compress("s1", [], target, [])

    assert result.success is True
    store.add_memory_items.assert_not_called()


@pytest.mark.asyncio
async def test_compress_llm_failure_returns_false():
    compressor, store = _make_compressor()
    compressor._provider.chat_with_retry = AsyncMock(
        side_effect=RuntimeError("LLM down")
    )
    target = [_make_entry([_user_msg("q")], source_item_id="src-1")]

    result = await compressor.compress("s1", [], target, [])

    assert result.success is False
    store.add_memory_items.assert_not_called()


@pytest.mark.asyncio
async def test_compress_filter_drops_memories_without_current_citation():
    compressor, store = _make_compressor(require_current_citation=True)
    compressor._provider.chat_with_retry = AsyncMock(
        return_value=LLMResponse(
            content='[{"text": "from target", "citations": ["C1"]}, '
            '{"text": "from context only", "citations": ["T1"]}]',
            tool_calls=[],
        )
    )
    target = [_make_entry([_user_msg("q")], source_item_id="src-1")]

    await compressor.compress("s1", [], target, [])

    items = store.add_memory_items.call_args.kwargs["items"]
    assert len(items) == 1
    assert items[0].text == "from target"


@pytest.mark.asyncio
async def test_compress_filter_disabled_by_default():
    compressor, store = _make_compressor()  # require_current_citation=False
    compressor._provider.chat_with_retry = AsyncMock(
        return_value=LLMResponse(
            content='[{"text": "no citation", "citations": []}, '
            '{"text": "context only", "citations": ["T1"]}]',
            tool_calls=[],
        )
    )
    target = [_make_entry([_user_msg("q")], source_item_id="src-1")]

    await compressor.compress("s1", [], target, [])

    items = store.add_memory_items.call_args.kwargs["items"]
    assert len(items) == 2


@pytest.mark.asyncio
async def test_compress_require_any_citation_drops_empty_citations():
    compressor, store = _make_compressor(require_any_citation=True)
    compressor._provider.chat_with_retry = AsyncMock(
        return_value=LLMResponse(
            content='[{"text": "has citation", "citations": ["C1"]}, '
            '{"text": "no citation", "citations": []}]',
            tool_calls=[],
        )
    )
    target = [_make_entry([_user_msg("q")], source_item_id="src-1")]

    await compressor.compress("s1", [], target, [])

    items = store.add_memory_items.call_args.kwargs["items"]
    assert len(items) == 1
    assert items[0].text == "has citation"


@pytest.mark.asyncio
async def test_compress_require_any_citation_disabled_by_default():
    compressor, store = _make_compressor()
    compressor._provider.chat_with_retry = AsyncMock(
        return_value=LLMResponse(
            content='[{"text": "no citation", "citations": []}]',
            tool_calls=[],
        )
    )
    target = [_make_entry([_user_msg("q")], source_item_id="src-1")]

    await compressor.compress("s1", [], target, [])

    items = store.add_memory_items.call_args.kwargs["items"]
    assert len(items) == 1


@pytest.mark.asyncio
async def test_compress_store_failure_returns_false():
    compressor, store = _make_compressor()
    compressor._provider.chat_with_retry = AsyncMock(
        return_value=LLMResponse(
            content='[{"text": "fact", "citations": []}]', tool_calls=[]
        )
    )
    store.add_memory_items.side_effect = RuntimeError("db error")
    target = [_make_entry([_user_msg("q")], source_item_id="src-1")]

    result = await compressor.compress("s1", [], target, [])

    assert result.success is False
