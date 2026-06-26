"""OpenAI text-to-speech client."""

from __future__ import annotations

import array
import asyncio
import os
import shutil
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from loguru import logger

from nanobot.voice.audio_cache import VoiceAudioCache, is_time_answer
from nanobot.voice.tts import TtsTiming

_OPENAI_SPEECH_URL = "https://api.openai.com/v1/audio/speech"
_PCM_SAMPLE_RATE = 24_000
_PCM_CHANNELS = 1
_PCM_FRAMES_PER_BUFFER = 1024


@dataclass(frozen=True)
class OpenAITtsOptions:
    """Options needed to construct the OpenAI TTS client."""

    api_key: str
    model: str
    voice: str
    instructions: str
    streaming: bool
    response_format: str
    speed: float
    volume: float
    timeout_seconds: float
    cache_enabled: bool = False
    cache_dir: str = ""


class OpenAITtsClient:
    """Generate assistant speech with OpenAI and play it locally."""

    def __init__(self, options: OpenAITtsOptions) -> None:
        self._api_key = options.api_key
        self._model = options.model
        self._voice = options.voice
        self._instructions = options.instructions
        self._streaming = options.streaming
        self._response_format = options.response_format
        self._speed = options.speed
        self._volume = options.volume
        self._timeout_seconds = options.timeout_seconds
        self._http_client = None
        # Audio caching only applies to the streaming PCM path, whose bytes the
        # cache stores and replays directly. See nanobot/voice/audio_cache.py.
        self._audio_cache: VoiceAudioCache | None = None
        if options.cache_enabled and options.streaming:
            cache_dir = options.cache_dir or "~/.nanobot/voice-cache"
            self._audio_cache = VoiceAudioCache(cache_dir)

    async def speak(self, text: str) -> TtsTiming:
        """Generate speech for ``text`` and wait until local playback completes."""
        started_at = time.monotonic()
        text = text.strip()
        if not text:
            return TtsTiming(provider="openai")

        cache_key = self._cache_key(text)
        if cache_key is not None and self._audio_cache is not None:
            cached = self._audio_cache.get(cache_key)
            if cached is not None:
                logger.info("Voice audio cache hit for spoken answer: {!r}", text)
                return self._play_cached_pcm(cached, started_at=started_at)

        if self._streaming:
            return await self._stream_audio(
                text, started_at=started_at, cache_key=cache_key
            )

        response_format = self._file_response_format()
        audio = await self._generate_audio(text, response_format=response_format)
        audio_ready_at = time.monotonic()
        playback_started_at, playback_completed_at = await self._play_audio(
            audio,
            response_format=response_format,
        )
        return TtsTiming(
            provider="openai",
            generate_seconds=audio_ready_at - started_at,
            playback_start_delay_seconds=playback_started_at - audio_ready_at,
            playback_seconds=playback_completed_at - playback_started_at,
        )

    async def _stream_audio(
        self, text: str, *, started_at: float, cache_key: str | None = None
    ) -> TtsTiming:
        """Stream PCM audio from OpenAI directly into a PyAudio output stream.

        When ``cache_key`` is set, the raw PCM is accumulated and written to the
        audio cache after a clean playback so the next identical answer is a hit.
        """
        api_key = self._resolve_api_key()
        payload = self._build_payload(
            text,
            response_format="pcm",
            stream_format="audio",
        )

        logger.info(
            "Streaming assistant speech with OpenAI TTS (model={}, voice={}, speed={}, volume={})",
            self._model,
            self._voice,
            self._speed,
            self._volume,
        )
        audio_output = _PcmAudioOutput(volume=self._volume)
        captured: list[bytes] | None = (
            [] if cache_key is not None and self._audio_cache is not None else None
        )
        first_chunk_at: float | None = None
        playback_started_at: float | None = None
        playback_completed_at = started_at
        completed = False
        try:
            client = self._get_http_client()
            async with client.stream(
                "POST",
                _OPENAI_SPEECH_URL,
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                },
                json=payload,
            ) as resp:
                await self._raise_for_status(resp)
                async for chunk in resp.aiter_bytes():
                    if not chunk:
                        continue
                    if first_chunk_at is None:
                        first_chunk_at = time.monotonic()
                    if playback_started_at is None:
                        playback_started_at = time.monotonic()
                    if captured is not None:
                        captured.append(chunk)
                    audio_output.write(chunk)
            playback_completed_at = time.monotonic()
            completed = True
        finally:
            audio_output.close()

        # Only cache fully-streamed audio so a truncated stream is never stored.
        if completed and captured and cache_key is not None and self._audio_cache:
            self._audio_cache.put(cache_key, b"".join(captured))

        first_chunk_at = first_chunk_at or playback_completed_at
        playback_started_at = playback_started_at or first_chunk_at
        return TtsTiming(
            provider="openai_streaming",
            generate_seconds=first_chunk_at - started_at,
            playback_start_delay_seconds=playback_started_at - first_chunk_at,
            playback_seconds=playback_completed_at - playback_started_at,
        )

    def _play_cached_pcm(self, pcm: bytes, *, started_at: float) -> TtsTiming:
        """Play cached raw PCM bytes through the local output, no network."""
        audio_output = _PcmAudioOutput(volume=self._volume)
        playback_started_at = time.monotonic()
        try:
            audio_output.write(pcm)
        finally:
            audio_output.close()
        playback_completed_at = time.monotonic()
        return TtsTiming(
            provider="openai_cached",
            generate_seconds=0.0,
            playback_start_delay_seconds=playback_started_at - started_at,
            playback_seconds=playback_completed_at - playback_started_at,
        )

    def _cache_key(self, text: str) -> str | None:
        """Build the audio cache key for ``text``, or None if not cacheable.

        Only deterministic time answers are cached (V1). The key binds every
        input that changes the synthesized audio so a config change can't replay
        stale audio.
        """
        if self._audio_cache is None or not is_time_answer(text):
            return None
        return "|".join(
            (
                "v1",
                self._model,
                self._voice,
                f"{self._speed:g}",
                "pcm",
                self._instructions,
                text,
            )
        )

    async def _generate_audio(self, text: str, *, response_format: str) -> bytes:
        """Call OpenAI's speech endpoint and return encoded audio bytes."""
        api_key = self._resolve_api_key()
        payload = self._build_payload(text, response_format=response_format)

        logger.info(
            "Generating assistant speech with OpenAI TTS (model={}, voice={}, format={})",
            self._model,
            self._voice,
            response_format,
        )
        client = self._get_http_client()
        resp = await client.post(
            _OPENAI_SPEECH_URL,
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            json=payload,
        )
        resp.raise_for_status()
        return resp.content

    async def _play_audio(
        self,
        audio: bytes,
        *,
        response_format: str,
    ) -> tuple[float, float]:
        """Play generated audio with ``afplay`` using the configured volume."""
        if not audio:
            now = time.monotonic()
            return now, now

        afplay_bin = shutil.which("afplay")
        if not afplay_bin:
            raise RuntimeError("macOS 'afplay' command is not available on this system")

        suffix = f".{response_format}"
        path = self._write_temp_audio(audio, suffix=suffix)
        try:
            cmd = [afplay_bin, "-v", str(max(self._volume, 0.0)), str(path)]
            logger.info(
                "Playing OpenAI TTS audio with afplay (volume={})", self._volume
            )
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.PIPE,
            )
            playback_started_at = time.monotonic()
            _, stderr = await proc.communicate()
            playback_completed_at = time.monotonic()
            if proc.returncode != 0:
                detail = stderr.decode(errors="replace").strip()
                raise RuntimeError(
                    detail or f"afplay exited with code {proc.returncode}"
                )
            return playback_started_at, playback_completed_at
        finally:
            try:
                path.unlink()
            except FileNotFoundError:
                pass

    def _resolve_api_key(self) -> str:
        """Return the configured API key or raise a user-actionable error."""
        api_key = self._api_key or os.environ.get("OPENAI_API_KEY", "")
        if not api_key:
            raise RuntimeError(
                "OpenAI API key is required for voice TTS. Set providers.openai.apiKey, "
                "voice.tts.openai.apiKey, or OPENAI_API_KEY."
            )
        return api_key

    def _get_http_client(self):
        """Return the reusable HTTP client for OpenAI TTS requests."""
        if self._http_client is None:
            import httpx

            self._http_client = httpx.AsyncClient(timeout=self._timeout_seconds)
        return self._http_client

    async def close(self) -> None:
        """Close the reusable OpenAI HTTP client, if it was created."""
        client = self._http_client
        if client is None:
            return
        self._http_client = None
        await client.aclose()

    def _build_payload(
        self,
        text: str,
        *,
        response_format: str,
        stream_format: str | None = None,
    ) -> dict[str, object]:
        """Build an OpenAI speech request payload."""
        payload: dict[str, object] = {
            "model": self._model,
            "voice": self._voice,
            "input": text,
            "response_format": response_format,
            "speed": self._speed,
        }
        if stream_format:
            payload["stream_format"] = stream_format
        if self._instructions:
            payload["instructions"] = self._instructions
        return payload

    def _file_response_format(self) -> str:
        """Return an ``afplay``-compatible format for non-streaming playback."""
        if self._response_format == "pcm":
            logger.warning(
                "OpenAI TTS response_format='pcm' is only supported by streaming "
                "playback; using 'wav' for afplay fallback"
            )
            return "wav"
        return self._response_format

    @staticmethod
    async def _raise_for_status(resp: object) -> None:
        """Raise a concise error for failed streaming HTTP responses."""
        status_code = getattr(resp, "status_code", 200)
        if status_code < 400:
            return
        body = await resp.aread()
        detail = body.decode(errors="replace").strip()
        raise RuntimeError(
            f"OpenAI TTS request failed ({status_code}): {detail or 'empty response'}"
        )

    @staticmethod
    def _write_temp_audio(audio: bytes, *, suffix: str) -> Path:
        """Write audio bytes to a temporary file that ``afplay`` can open."""
        with tempfile.NamedTemporaryFile(
            prefix="nanobot-openai-tts-", suffix=suffix, delete=False
        ) as f:
            f.write(audio)
            return Path(f.name)


class _PcmAudioOutput:
    """Small PyAudio wrapper for OpenAI's raw 24kHz 16-bit PCM stream."""

    def __init__(self, *, volume: float) -> None:
        try:
            import pyaudio
        except ImportError as exc:
            raise RuntimeError(
                "pyaudio is required for streaming OpenAI TTS playback. "
                "Install with: brew install portaudio && uv add pyaudio"
            ) from exc

        self._pyaudio = pyaudio
        self._volume = max(volume, 0.0)
        self._pending = b""
        self._pa = pyaudio.PyAudio()
        self._stream = self._pa.open(
            format=pyaudio.paInt16,
            channels=_PCM_CHANNELS,
            rate=_PCM_SAMPLE_RATE,
            output=True,
            frames_per_buffer=_PCM_FRAMES_PER_BUFFER,
        )

    def write(self, chunk: bytes) -> None:
        """Write a raw PCM chunk to the output stream."""
        chunk = self._pending + chunk
        if len(chunk) % 2:
            self._pending = chunk[-1:]
            chunk = chunk[:-1]
        else:
            self._pending = b""
        if not chunk:
            return

        chunk = _scale_pcm16le(chunk, self._volume)
        try:
            self._stream.write(chunk, exception_on_underflow=False)
        except TypeError:
            self._stream.write(chunk)

    def close(self) -> None:
        """Close PyAudio resources even if streaming fails halfway."""
        try:
            if self._stream.is_active():
                self._stream.stop_stream()
        finally:
            self._stream.close()
            self._pa.terminate()


def _scale_pcm16le(chunk: bytes, volume: float) -> bytes:
    """Scale little-endian signed 16-bit PCM samples by ``volume``."""
    if not chunk or volume == 1.0:
        return chunk
    if volume <= 0.0:
        return b"\x00" * len(chunk)

    samples = array.array("h")
    samples.frombytes(chunk)
    if sys.byteorder != "little":
        samples.byteswap()
    for i, sample in enumerate(samples):
        scaled = int(sample * volume)
        samples[i] = max(-32768, min(32767, scaled))
    if sys.byteorder != "little":
        samples.byteswap()
    return samples.tobytes()
