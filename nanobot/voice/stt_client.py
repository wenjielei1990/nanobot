"""Speech-to-text client protocol and factory."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Protocol

from nanobot.voice.deepgram_streaming_client import DeepgramStreamingClient
from nanobot.voice.openai_file_stt_client import OpenAIFileSttClient


class VoiceSttClient(Protocol):
    """Common queue-based STT interface used by the voice daemon."""

    async def transcribe(self, audio_queue: asyncio.Queue[bytes | None]) -> str:
        """Consume raw PCM chunks from ``audio_queue`` and return final text."""
        ...

    async def close(self) -> None:
        """Release any long-lived network resources held by the client."""
        ...


@dataclass(frozen=True)
class DeepgramClientOptions:
    """Options needed to construct the Deepgram streaming STT client."""

    api_key: str
    model: str
    language: str
    endpointing_ms: int


@dataclass(frozen=True)
class OpenAIFileClientOptions:
    """Options needed to construct the OpenAI file-based STT client."""

    api_key: str
    model: str
    language: str
    prompt: str
    temperature: float
    sample_rate: int
    speech_rms_threshold: float
    speech_start_timeout_seconds: float
    speech_min_active_seconds: float
    speech_end_silence_seconds: float
    speech_min_record_seconds: float
    speech_max_record_seconds: float
    adaptive_endpointing: bool
    short_speech_seconds: float
    short_end_silence_seconds: float
    medium_speech_seconds: float
    long_end_silence_seconds: float
    very_long_speech_seconds: float
    very_long_end_silence_seconds: float
    ignore_initial_seconds: float


def build_stt_client(
    *,
    provider: str,
    deepgram: DeepgramClientOptions,
    openai: OpenAIFileClientOptions,
) -> VoiceSttClient:
    """Create the configured wake-word STT client."""
    normalized = provider.strip().lower()
    if normalized == "deepgram":
        return DeepgramStreamingClient(
            api_key=deepgram.api_key,
            model=deepgram.model,
            language=deepgram.language,
            endpointing_ms=deepgram.endpointing_ms,
        )
    if normalized == "openai":
        return OpenAIFileSttClient(
            api_key=openai.api_key,
            model=openai.model,
            language=openai.language,
            prompt=openai.prompt,
            temperature=openai.temperature,
            sample_rate=openai.sample_rate,
            speech_rms_threshold=openai.speech_rms_threshold,
            speech_start_timeout_seconds=openai.speech_start_timeout_seconds,
            speech_min_active_seconds=openai.speech_min_active_seconds,
            speech_end_silence_seconds=openai.speech_end_silence_seconds,
            speech_min_record_seconds=openai.speech_min_record_seconds,
            speech_max_record_seconds=openai.speech_max_record_seconds,
            adaptive_endpointing=openai.adaptive_endpointing,
            short_speech_seconds=openai.short_speech_seconds,
            short_end_silence_seconds=openai.short_end_silence_seconds,
            medium_speech_seconds=openai.medium_speech_seconds,
            long_end_silence_seconds=openai.long_end_silence_seconds,
            very_long_speech_seconds=openai.very_long_speech_seconds,
            very_long_end_silence_seconds=openai.very_long_end_silence_seconds,
            ignore_initial_seconds=openai.ignore_initial_seconds,
        )
    raise ValueError(
        f"Unknown voice STT provider: {provider!r}. Use 'deepgram' or 'openai'."
    )
