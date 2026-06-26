"""Tests for OpenAI TTS client helpers."""

from __future__ import annotations

import struct

import pytest

from nanobot.config.schema import OpenAITtsConfig
from nanobot.voice.openai_tts_client import (
    OpenAITtsClient,
    OpenAITtsOptions,
    _scale_pcm16le,
)


def _make_client(
    *, streaming: bool = True, response_format: str = "pcm"
) -> OpenAITtsClient:
    return OpenAITtsClient(
        OpenAITtsOptions(
            api_key="test-key",
            model="gpt-4o-mini-tts",
            voice="marin",
            instructions="",
            streaming=streaming,
            response_format=response_format,
            speed=1.0,
            volume=1.0,
            timeout_seconds=60.0,
        )
    )


def test_openai_tts_config_defaults_to_streaming_pcm() -> None:
    cfg = OpenAITtsConfig()

    assert cfg.streaming is True
    assert cfg.response_format == "pcm"
    assert cfg.speed == 1.0
    assert cfg.model_dump(by_alias=True)["responseFormat"] == "pcm"
    assert cfg.model_dump(by_alias=True)["speed"] == 1.0


def test_streaming_payload_uses_audio_stream_format() -> None:
    client = _make_client()

    payload = client._build_payload(
        "hello",
        response_format="pcm",
        stream_format="audio",
    )

    assert payload["response_format"] == "pcm"
    assert payload["stream_format"] == "audio"
    assert payload["speed"] == 1.0


def test_file_fallback_uses_wav_when_configured_for_pcm() -> None:
    client = _make_client(streaming=False, response_format="pcm")

    assert client._file_response_format() == "wav"


def test_scale_pcm16le_applies_volume_and_clamps() -> None:
    chunk = struct.pack("<hhhh", -1000, 0, 1000, 30000)

    scaled = _scale_pcm16le(chunk, 2.0)

    assert struct.unpack("<hhhh", scaled) == (-2000, 0, 2000, 32767)
    assert _scale_pcm16le(chunk, 0.0) == b"\x00" * len(chunk)


@pytest.mark.asyncio
async def test_openai_tts_reuses_http_client_and_closes_idempotently() -> None:
    class _Response:
        content = b"audio"

        def raise_for_status(self) -> None:
            return None

    class _HttpClient:
        def __init__(self) -> None:
            self.posts = 0
            self.closes = 0

        async def post(self, *args, **kwargs) -> _Response:
            del args, kwargs
            self.posts += 1
            return _Response()

        async def aclose(self) -> None:
            self.closes += 1

    client = _make_client(streaming=False, response_format="wav")
    http = _HttpClient()
    client._http_client = http

    assert await client._generate_audio("hello", response_format="wav") == b"audio"
    assert await client._generate_audio("again", response_format="wav") == b"audio"
    assert http.posts == 2

    await client.close()
    await client.close()

    assert http.closes == 1
    assert client._http_client is None


def _make_cached_client(tmp_path) -> OpenAITtsClient:
    return OpenAITtsClient(
        OpenAITtsOptions(
            api_key="test-key",
            model="gpt-4o-mini-tts",
            voice="marin",
            instructions="",
            streaming=True,
            response_format="pcm",
            speed=1.0,
            volume=1.0,
            timeout_seconds=60.0,
            cache_enabled=True,
            cache_dir=str(tmp_path),
        )
    )


def test_cache_key_only_for_time_answers(tmp_path) -> None:
    client = _make_cached_client(tmp_path)
    assert client._cache_key("现在是下午5点43分") is not None
    assert client._cache_key("今天是星期四") is None
    assert client._cache_key("现在天气怎么样") is None


def test_cache_disabled_yields_no_key() -> None:
    client = _make_client()  # cache_enabled defaults to False
    assert client._audio_cache is None
    assert client._cache_key("现在是下午5点43分") is None


@pytest.mark.asyncio
async def test_speak_plays_cached_audio_without_network(monkeypatch, tmp_path) -> None:
    written: list[bytes] = []

    class _FakeOutput:
        def __init__(self, *, volume: float) -> None:
            del volume

        def write(self, chunk: bytes) -> None:
            written.append(chunk)

        def close(self) -> None:
            return None

    monkeypatch.setattr(
        "nanobot.voice.openai_tts_client._PcmAudioOutput", _FakeOutput
    )

    client = _make_cached_client(tmp_path)
    text = "现在是下午5点43分"
    key = client._cache_key(text)
    assert key is not None
    client._audio_cache.put(key, b"CACHED-PCM")

    timing = await client.speak(text)

    assert timing.provider == "openai_cached"
    assert b"".join(written) == b"CACHED-PCM"
    # A cache hit must not open any network client.
    assert client._http_client is None
