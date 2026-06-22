"""Speech-to-text client protocol and factory."""

from __future__ import annotations

import asyncio
from typing import Protocol

from nanobot.voice.deepgram_streaming_client import DeepgramStreamingClient
from nanobot.voice.openai_file_stt_client import OpenAIFileSttClient


class VoiceSttClient(Protocol):
    """Common queue-based STT interface used by the voice daemon."""

    async def transcribe(self, audio_queue: asyncio.Queue[bytes | None]) -> str:
        """Consume raw PCM chunks from ``audio_queue`` and return final text."""
        ...


def build_stt_client(
    *,
    provider: str,
    deepgram_api_key: str,
    deepgram_model: str,
    deepgram_language: str,
    deepgram_endpointing_ms: int,
    openai_api_key: str,
    openai_model: str,
    openai_language: str,
    openai_prompt: str,
    openai_temperature: float,
    sample_rate: int,
    speech_rms_threshold: float,
    speech_start_timeout_seconds: float,
    speech_min_active_seconds: float,
    speech_end_silence_seconds: float,
    speech_min_record_seconds: float,
    speech_max_record_seconds: float,
    ignore_initial_seconds: float,
) -> VoiceSttClient:
    """Create the configured wake-word STT client."""
    normalized = provider.strip().lower()
    if normalized == "deepgram":
        return DeepgramStreamingClient(
            api_key=deepgram_api_key,
            model=deepgram_model,
            language=deepgram_language,
            endpointing_ms=deepgram_endpointing_ms,
        )
    if normalized == "openai":
        return OpenAIFileSttClient(
            api_key=openai_api_key,
            model=openai_model,
            language=openai_language,
            prompt=openai_prompt,
            temperature=openai_temperature,
            sample_rate=sample_rate,
            speech_rms_threshold=speech_rms_threshold,
            speech_start_timeout_seconds=speech_start_timeout_seconds,
            speech_min_active_seconds=speech_min_active_seconds,
            speech_end_silence_seconds=speech_end_silence_seconds,
            speech_min_record_seconds=speech_min_record_seconds,
            speech_max_record_seconds=speech_max_record_seconds,
            ignore_initial_seconds=ignore_initial_seconds,
        )
    raise ValueError(
        f"Unknown voice STT provider: {provider!r}. Use 'deepgram' or 'openai'."
    )
