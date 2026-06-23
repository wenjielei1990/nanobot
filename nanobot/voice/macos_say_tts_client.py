"""macOS say text-to-speech client."""

from __future__ import annotations

import asyncio
import shutil
import time
from dataclasses import dataclass

from loguru import logger

from nanobot.voice.tts import TtsTiming


@dataclass(frozen=True)
class MacOSSayTtsOptions:
    """Options needed to construct the macOS ``say`` TTS client."""

    voice: str = ""
    rate: int | None = None


class MacOSSayTtsClient:
    """Speak assistant responses using the local macOS ``say`` command."""

    def __init__(self, options: MacOSSayTtsOptions) -> None:
        self._voice = options.voice.strip()
        self._rate = options.rate

    async def speak(self, text: str) -> TtsTiming:
        """Invoke ``say`` with the configured voice/rate and wait for playback."""
        started_at = time.monotonic()
        text = text.strip()
        if not text:
            return TtsTiming(provider="macos_say")

        say_bin = shutil.which("say")
        if not say_bin:
            raise RuntimeError("macOS 'say' command is not available on this system")

        cmd = [say_bin]
        if self._voice:
            cmd += ["-v", self._voice]
        if self._rate is not None:
            cmd += ["-r", str(self._rate)]
        cmd.append(text)

        logger.info("Speaking assistant response with macOS say")
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
        )
        playback_started_at = time.monotonic()
        _, stderr = await proc.communicate()
        completed_at = time.monotonic()
        if proc.returncode != 0:
            detail = stderr.decode(errors="replace").strip()
            raise RuntimeError(detail or f"say exited with code {proc.returncode}")
        return TtsTiming(
            provider="macos_say",
            playback_start_delay_seconds=playback_started_at - started_at,
            playback_seconds=completed_at - playback_started_at,
        )

    async def close(self) -> None:
        """Release long-lived resources held by this client."""
        return None
