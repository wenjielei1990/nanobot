"""Tests for OpenAI file STT local endpointing."""

from __future__ import annotations

import asyncio
import struct

import pytest

from nanobot.config.schema import OpenAISttConfig
from nanobot.voice.openai_file_stt_client import OpenAIFileSttClient


def _make_client() -> OpenAIFileSttClient:
    return OpenAIFileSttClient(
        api_key="test-key",
        model="gpt-4o-mini-transcribe-2025-12-15",
        language="zh",
        prompt="",
        temperature=0.0,
        sample_rate=100,
        speech_rms_threshold=100.0,
        speech_start_timeout_seconds=1.0,
        speech_min_active_seconds=0.1,
        speech_end_silence_seconds=0.9,
        speech_min_record_seconds=0.1,
        speech_max_record_seconds=20.0,
        adaptive_endpointing=True,
        short_speech_seconds=2.5,
        short_end_silence_seconds=0.5,
        medium_speech_seconds=6.0,
        long_end_silence_seconds=1.8,
        very_long_speech_seconds=12.0,
        very_long_end_silence_seconds=3.5,
    )


def _pcm_chunk(*, amplitude: int, seconds: float = 0.1) -> bytes:
    sample_count = int(100 * seconds)
    return struct.pack("<" + ("h" * sample_count), *([amplitude] * sample_count))


async def _record(frames: list[bytes]) -> tuple[OpenAIFileSttClient, list[bytes]]:
    client = _make_client()
    queue: asyncio.Queue[bytes | None] = asyncio.Queue()
    for frame in frames:
        queue.put_nowait(frame)
    queue.put_nowait(None)
    chunks = await client._record_until_silence(queue)
    return client, chunks


def test_openai_stt_config_defaults_to_adaptive_endpointing() -> None:
    cfg = OpenAISttConfig()

    assert cfg.adaptive_endpointing is True
    assert cfg.speech_max_record_seconds == 20.0
    assert cfg.short_speech_seconds == 2.5
    assert cfg.short_end_silence_seconds == 0.5
    assert cfg.medium_speech_seconds == 6.0
    assert cfg.long_end_silence_seconds == 1.8
    assert cfg.very_long_speech_seconds == 12.0
    assert cfg.very_long_end_silence_seconds == 3.5


def test_adaptive_end_silence_thresholds() -> None:
    client = _make_client()

    assert client._adaptive_end_silence_seconds(1.0) == 0.5
    assert client._adaptive_end_silence_seconds(4.0) == 0.9
    assert client._adaptive_end_silence_seconds(8.0) == 1.8
    assert client._adaptive_end_silence_seconds(13.0) == 3.5


@pytest.mark.asyncio
async def test_short_utterance_stops_after_short_silence() -> None:
    speech = [_pcm_chunk(amplitude=1000) for _ in range(10)]
    silence = [_pcm_chunk(amplitude=0) for _ in range(5)]
    next_phrase = [_pcm_chunk(amplitude=1000)]

    client, chunks = await _record(speech + silence + next_phrase)

    assert len(chunks) == len(speech) + len(silence)
    assert client._last_speech_span_seconds == pytest.approx(1.0)
    assert client._last_endpoint_silence_seconds == pytest.approx(0.5)
    assert client._last_trailing_silence_seconds == pytest.approx(0.5)


@pytest.mark.asyncio
async def test_long_utterance_waits_past_base_silence() -> None:
    speech = [_pcm_chunk(amplitude=1000) for _ in range(70)]
    short_pause = [_pcm_chunk(amplitude=0) for _ in range(9)]
    next_phrase = [_pcm_chunk(amplitude=1000)]
    final_silence = [_pcm_chunk(amplitude=0) for _ in range(18)]

    client, chunks = await _record(speech + short_pause + next_phrase + final_silence)

    assert len(chunks) == len(speech) + len(short_pause) + len(next_phrase) + len(
        final_silence
    )
    assert client._last_speech_span_seconds == pytest.approx(8.0)
    assert client._last_endpoint_silence_seconds == pytest.approx(1.8)
    assert client._last_trailing_silence_seconds == pytest.approx(1.8)


@pytest.mark.asyncio
async def test_transcription_reuses_http_client_and_closes_idempotently() -> None:
    class _Response:
        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict[str, str]:
            return {"text": "现在几点钟"}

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

    client = _make_client()
    http = _HttpClient()
    client._http_client = http

    assert await client._transcribe_raw_pcm(_pcm_chunk(amplitude=1000)) == "现在几点钟"
    assert await client._transcribe_raw_pcm(_pcm_chunk(amplitude=1000)) == "现在几点钟"
    assert http.posts == 2

    await client.close()
    await client.close()

    assert http.closes == 1
    assert client._http_client is None
