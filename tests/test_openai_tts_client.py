"""Tests for OpenAI TTS client helpers."""

from __future__ import annotations

import struct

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
            volume=1.0,
            timeout_seconds=60.0,
        )
    )


def test_openai_tts_config_defaults_to_streaming_pcm() -> None:
    cfg = OpenAITtsConfig()

    assert cfg.streaming is True
    assert cfg.response_format == "pcm"
    assert cfg.model_dump(by_alias=True)["responseFormat"] == "pcm"


def test_streaming_payload_uses_audio_stream_format() -> None:
    client = _make_client()

    payload = client._build_payload(
        "hello",
        response_format="pcm",
        stream_format="audio",
    )

    assert payload["response_format"] == "pcm"
    assert payload["stream_format"] == "audio"


def test_file_fallback_uses_wav_when_configured_for_pcm() -> None:
    client = _make_client(streaming=False, response_format="pcm")

    assert client._file_response_format() == "wav"


def test_scale_pcm16le_applies_volume_and_clamps() -> None:
    chunk = struct.pack("<hhhh", -1000, 0, 1000, 30000)

    scaled = _scale_pcm16le(chunk, 2.0)

    assert struct.unpack("<hhhh", scaled) == (-2000, 0, 2000, 32767)
    assert _scale_pcm16le(chunk, 0.0) == b"\x00" * len(chunk)
