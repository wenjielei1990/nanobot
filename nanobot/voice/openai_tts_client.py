"""OpenAI text-to-speech client."""

from __future__ import annotations

import asyncio
import os
import shutil
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from loguru import logger

from nanobot.voice.tts import TtsTiming

_OPENAI_SPEECH_URL = "https://api.openai.com/v1/audio/speech"


@dataclass(frozen=True)
class OpenAITtsOptions:
    """Options needed to construct the OpenAI TTS client."""

    api_key: str
    model: str
    voice: str
    instructions: str
    response_format: str
    volume: float
    timeout_seconds: float


class OpenAITtsClient:
    """Generate assistant speech with OpenAI and play it locally on macOS."""

    def __init__(self, options: OpenAITtsOptions) -> None:
        self._api_key = options.api_key
        self._model = options.model
        self._voice = options.voice
        self._instructions = options.instructions
        self._response_format = options.response_format
        self._volume = options.volume
        self._timeout_seconds = options.timeout_seconds

    async def speak(self, text: str) -> TtsTiming:
        """Generate speech for ``text`` and wait until local playback completes."""
        started_at = time.monotonic()
        text = text.strip()
        if not text:
            return TtsTiming(provider="openai")

        audio = await self._generate_audio(text)
        audio_ready_at = time.monotonic()
        playback_started_at, playback_completed_at = await self._play_audio(audio)
        return TtsTiming(
            provider="openai",
            generate_seconds=audio_ready_at - started_at,
            playback_start_delay_seconds=playback_started_at - audio_ready_at,
            playback_seconds=playback_completed_at - playback_started_at,
        )

    async def _generate_audio(self, text: str) -> bytes:
        """Call OpenAI's speech endpoint and return encoded audio bytes."""
        api_key = self._api_key or os.environ.get("OPENAI_API_KEY", "")
        if not api_key:
            raise RuntimeError(
                "OpenAI API key is required for voice TTS. Set providers.openai.apiKey, "
                "voice.tts.openai.apiKey, or OPENAI_API_KEY."
            )

        payload = {
            "model": self._model,
            "voice": self._voice,
            "input": text,
            "response_format": self._response_format,
        }
        if self._instructions:
            payload["instructions"] = self._instructions

        import httpx

        logger.info(
            "Generating assistant speech with OpenAI TTS (model={}, voice={})",
            self._model,
            self._voice,
        )
        async with httpx.AsyncClient(timeout=self._timeout_seconds) as client:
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

    async def _play_audio(self, audio: bytes) -> tuple[float, float]:
        """Play generated audio with ``afplay`` using the configured volume."""
        if not audio:
            now = time.monotonic()
            return now, now

        afplay_bin = shutil.which("afplay")
        if not afplay_bin:
            raise RuntimeError("macOS 'afplay' command is not available on this system")

        suffix = f".{self._response_format}"
        path = self._write_temp_audio(audio, suffix=suffix)
        try:
            cmd = [afplay_bin, "-v", str(max(self._volume, 0.0)), str(path)]
            logger.info("Playing OpenAI TTS audio with afplay (volume={})", self._volume)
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
                raise RuntimeError(detail or f"afplay exited with code {proc.returncode}")
            return playback_started_at, playback_completed_at
        finally:
            try:
                path.unlink()
            except FileNotFoundError:
                pass

    @staticmethod
    def _write_temp_audio(audio: bytes, *, suffix: str) -> Path:
        """Write audio bytes to a temporary file that ``afplay`` can open."""
        with tempfile.NamedTemporaryFile(
            prefix="nanobot-openai-tts-", suffix=suffix, delete=False
        ) as f:
            f.write(audio)
            return Path(f.name)
