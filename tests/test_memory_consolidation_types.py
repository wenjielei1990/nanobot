"""Test FileMemoryBackend.consolidate() handles non-string tool call arguments.

Regression test for https://github.com/HKUDS/nanobot/issues/1042
When memory consolidation receives dict values instead of strings from the LLM
tool call response, it should serialize them to JSON instead of raising TypeError.
"""

import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from nanobot.agent.memory import FileMemoryBackend
from nanobot.providers.base import LLMResponse, ToolCallRequest


def _make_session(message_count: int = 30, memory_window: int = 50):
    """Create a mock session with messages."""
    session = MagicMock()
    session.messages = [
        {"role": "user", "content": f"msg{i}", "timestamp": "2026-01-01 00:00"}
        for i in range(message_count)
    ]
    session.last_consolidated = 0
    return session


def _make_tool_response(history_entry, memory_update):
    """Create an LLMResponse with a save_memory tool call."""
    return LLMResponse(
        content=None,
        tool_calls=[
            ToolCallRequest(
                id="call_1",
                name="save_memory",
                arguments={
                    "history_entry": history_entry,
                    "memory_update": memory_update,
                },
            )
        ],
    )


def _make_provider(response):
    provider = AsyncMock()
    provider.chat = AsyncMock(return_value=response)
    provider.chat_with_retry = AsyncMock(return_value=response)
    return provider


class TestMemoryConsolidationTypeHandling:
    """Test that consolidation handles various argument types correctly."""

    @pytest.mark.asyncio
    async def test_string_arguments_work(self, tmp_path: Path) -> None:
        """Normal case: LLM returns string arguments."""
        store = FileMemoryBackend(tmp_path)
        provider = _make_provider(
            _make_tool_response(
                "[2026-01-01] User discussed testing.",
                "# Memory\nUser likes testing.",
            )
        )
        session = _make_session(message_count=60)

        result = await store.consolidate(
            session, provider, "test-model", memory_window=50
        )

        assert result is True
        assert store.history_file.exists()
        assert "[2026-01-01] User discussed testing." in store.history_file.read_text()
        assert "User likes testing." in store.memory_file.read_text()

    @pytest.mark.asyncio
    async def test_dict_arguments_serialized_to_json(self, tmp_path: Path) -> None:
        """Issue #1042: LLM returns dict instead of string — must not raise TypeError."""
        store = FileMemoryBackend(tmp_path)
        provider = _make_provider(
            _make_tool_response(
                {"timestamp": "2026-01-01", "summary": "User discussed testing."},
                {"facts": ["User likes testing"], "topics": ["testing"]},
            )
        )
        session = _make_session(message_count=60)

        result = await store.consolidate(
            session, provider, "test-model", memory_window=50
        )

        assert result is True
        assert store.history_file.exists()
        history_content = store.history_file.read_text()
        parsed = json.loads(history_content.strip())
        assert parsed["summary"] == "User discussed testing."

        memory_content = store.memory_file.read_text()
        parsed_mem = json.loads(memory_content)
        assert "User likes testing" in parsed_mem["facts"]

    @pytest.mark.asyncio
    async def test_string_arguments_as_raw_json(self, tmp_path: Path) -> None:
        """Some providers return arguments as a JSON string instead of parsed dict."""
        store = FileMemoryBackend(tmp_path)

        # Simulate arguments being a JSON string (not yet parsed)
        response = LLMResponse(
            content=None,
            tool_calls=[
                ToolCallRequest(
                    id="call_1",
                    name="save_memory",
                    arguments=json.dumps(
                        {
                            "history_entry": "[2026-01-01] User discussed testing.",
                            "memory_update": "# Memory\nUser likes testing.",
                        }
                    ),
                )
            ],
        )
        provider = _make_provider(response)
        session = _make_session(message_count=60)

        result = await store.consolidate(
            session, provider, "test-model", memory_window=50
        )

        assert result is True
        assert "User discussed testing." in store.history_file.read_text()

    @pytest.mark.asyncio
    async def test_no_tool_call_returns_false(self, tmp_path: Path) -> None:
        """When LLM doesn't use the save_memory tool, return False."""
        store = FileMemoryBackend(tmp_path)
        provider = _make_provider(
            LLMResponse(content="I summarized the conversation.", tool_calls=[])
        )
        session = _make_session(message_count=60)

        result = await store.consolidate(
            session, provider, "test-model", memory_window=50
        )

        assert result is False
        assert not store.history_file.exists()

    @pytest.mark.asyncio
    async def test_skips_when_few_messages(self, tmp_path: Path) -> None:
        """Consolidation should be a no-op when messages < keep_count."""
        store = FileMemoryBackend(tmp_path)
        provider = AsyncMock()
        provider.chat_with_retry = AsyncMock()
        session = _make_session(message_count=10)

        result = await store.consolidate(
            session, provider, "test-model", memory_window=50
        )

        assert result is True
        provider.chat_with_retry.assert_not_called()

    @pytest.mark.asyncio
    async def test_list_arguments_extracts_first_dict(self, tmp_path: Path) -> None:
        """Some providers return arguments as a list - extract first element if it's a dict."""
        store = FileMemoryBackend(tmp_path)

        # Simulate arguments being a list containing a dict
        response = LLMResponse(
            content=None,
            tool_calls=[
                ToolCallRequest(
                    id="call_1",
                    name="save_memory",
                    arguments=[
                        {
                            "history_entry": "[2026-01-01] User discussed testing.",
                            "memory_update": "# Memory\nUser likes testing.",
                        }
                    ],
                )
            ],
        )
        provider = _make_provider(response)
        session = _make_session(message_count=60)

        result = await store.consolidate(
            session, provider, "test-model", memory_window=50
        )

        assert result is True
        assert "User discussed testing." in store.history_file.read_text()
        assert "User likes testing." in store.memory_file.read_text()

    @pytest.mark.asyncio
    async def test_list_arguments_empty_list_returns_false(
        self, tmp_path: Path
    ) -> None:
        """Empty list arguments should return False."""
        store = FileMemoryBackend(tmp_path)

        response = LLMResponse(
            content=None,
            tool_calls=[
                ToolCallRequest(
                    id="call_1",
                    name="save_memory",
                    arguments=[],
                )
            ],
        )
        provider = _make_provider(response)
        session = _make_session(message_count=60)

        result = await store.consolidate(
            session, provider, "test-model", memory_window=50
        )

        assert result is False

    @pytest.mark.asyncio
    async def test_list_arguments_non_dict_content_returns_false(
        self, tmp_path: Path
    ) -> None:
        """List with non-dict content should return False."""
        store = FileMemoryBackend(tmp_path)

        response = LLMResponse(
            content=None,
            tool_calls=[
                ToolCallRequest(
                    id="call_1",
                    name="save_memory",
                    arguments=["string", "content"],
                )
            ],
        )
        provider = _make_provider(response)
        session = _make_session(message_count=60)

        result = await store.consolidate(
            session, provider, "test-model", memory_window=50
        )

        assert result is False

    @pytest.mark.asyncio
    async def test_missing_required_fields_returns_false(self, tmp_path: Path) -> None:
        store = FileMemoryBackend(tmp_path)
        provider = _make_provider(
            LLMResponse(
                content=None,
                tool_calls=[
                    ToolCallRequest(
                        id="call_1",
                        name="save_memory",
                        arguments={"history_entry": "[2026-01-01] Missing update."},
                    )
                ],
            )
        )
        session = _make_session(message_count=60)

        result = await store.consolidate(
            session, provider, "test-model", memory_window=50
        )

        assert result is False
        assert not store.history_file.exists()

    @pytest.mark.asyncio
    async def test_null_required_field_returns_false(self, tmp_path: Path) -> None:
        store = FileMemoryBackend(tmp_path)
        provider = _make_provider(_make_tool_response(None, "# Memory\nValue"))
        session = _make_session(message_count=60)

        result = await store.consolidate(
            session, provider, "test-model", memory_window=50
        )

        assert result is False
        assert not store.history_file.exists()

    @pytest.mark.asyncio
    async def test_empty_history_entry_returns_false(self, tmp_path: Path) -> None:
        store = FileMemoryBackend(tmp_path)
        provider = _make_provider(_make_tool_response("   ", "# Memory\nValue"))
        session = _make_session(message_count=60)

        result = await store.consolidate(
            session, provider, "test-model", memory_window=50
        )

        assert result is False
        assert not store.history_file.exists()

    @pytest.mark.asyncio
    async def test_empty_memory_update_returns_false(self, tmp_path: Path) -> None:
        store = FileMemoryBackend(tmp_path)
        provider = _make_provider(_make_tool_response("[2026-01-01] Valid", " \n\t "))
        session = _make_session(message_count=60)

        result = await store.consolidate(
            session, provider, "test-model", memory_window=50
        )

        assert result is False
        assert not store.history_file.exists()

    @pytest.mark.asyncio
    async def test_tool_choice_fallback_retries_with_auto(self, tmp_path: Path) -> None:
        store = FileMemoryBackend(tmp_path)
        provider = AsyncMock()
        provider.chat_with_retry = AsyncMock(
            side_effect=[
                LLMResponse(
                    content='tool_choice should be ["none", "auto"]',
                    finish_reason="error",
                ),
                _make_tool_response(
                    "[2026-01-01] User discussed testing.",
                    "# Memory\nUser likes testing.",
                ),
            ]
        )
        session = _make_session(message_count=60)

        result = await store.consolidate(
            session, provider, "test-model", memory_window=50
        )

        assert result is True
        assert provider.chat_with_retry.await_count == 2
        first_call = provider.chat_with_retry.await_args_list[0]
        second_call = provider.chat_with_retry.await_args_list[1]
        assert first_call.kwargs["tool_choice"] == {
            "type": "function",
            "function": {"name": "save_memory"},
        }
        assert second_call.kwargs["tool_choice"] == "auto"
