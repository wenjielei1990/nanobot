import asyncio

import pytest

from nanobot.providers.base import LLMProvider, LLMResponse


class StubProvider(LLMProvider):
    def __init__(self, responses):
        super().__init__()
        self._responses = list(responses)
        self.calls = 0

    async def chat(self, *args, **kwargs) -> LLMResponse:
        self.calls += 1
        response = self._responses.pop(0)
        if isinstance(response, BaseException):
            raise response
        return response

    def get_default_model(self) -> str:
        return "test-model"


@pytest.mark.asyncio
async def test_chat_with_retry_retries_transient_errors(monkeypatch) -> None:
    async def _no_sleep(_: float) -> None:
        return None

    monkeypatch.setattr(asyncio, "sleep", _no_sleep)
    provider = StubProvider(
        [
            LLMResponse(content="429 rate limit", finish_reason="error"),
            LLMResponse(content="success"),
        ]
    )

    response = await provider.chat_with_retry(
        messages=[{"role": "user", "content": "hi"}]
    )

    assert response.content == "success"
    assert provider.calls == 2


@pytest.mark.asyncio
async def test_chat_with_retry_does_not_retry_non_transient_errors(monkeypatch) -> None:
    async def _no_sleep(_: float) -> None:
        return None

    monkeypatch.setattr(asyncio, "sleep", _no_sleep)
    provider = StubProvider(
        [
            LLMResponse(content="400 bad request", finish_reason="error"),
        ]
    )

    response = await provider.chat_with_retry(
        messages=[{"role": "user", "content": "hi"}]
    )

    assert response.content == "400 bad request"
    assert provider.calls == 1


@pytest.mark.asyncio
async def test_chat_with_retry_returns_last_error_after_retries(monkeypatch) -> None:
    async def _no_sleep(_: float) -> None:
        return None

    monkeypatch.setattr(asyncio, "sleep", _no_sleep)
    provider = StubProvider(
        [
            LLMResponse(content="503 server error", finish_reason="error"),
            LLMResponse(content="503 server error", finish_reason="error"),
            LLMResponse(content="503 server error", finish_reason="error"),
            LLMResponse(content="503 server error", finish_reason="error"),
        ]
    )

    response = await provider.chat_with_retry(
        messages=[{"role": "user", "content": "hi"}]
    )

    assert response.finish_reason == "error"
    assert "503" in (response.content or "")
    assert provider.calls == 4


@pytest.mark.asyncio
async def test_chat_with_retry_preserves_cancelled_error(monkeypatch) -> None:
    async def _no_sleep(_: float) -> None:
        return None

    monkeypatch.setattr(asyncio, "sleep", _no_sleep)
    provider = StubProvider([asyncio.CancelledError()])

    with pytest.raises(asyncio.CancelledError):
        await provider.chat_with_retry(messages=[{"role": "user", "content": "hi"}])
