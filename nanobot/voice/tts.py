"""Text-to-speech backend protocol for nanobot voice output."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class TtsTiming:
    """Latency breakdown for one text-to-speech playback."""

    provider: str
    generate_seconds: float = 0.0
    playback_start_delay_seconds: float = 0.0
    playback_seconds: float = 0.0

    @property
    def first_audio_seconds(self) -> float:
        """Seconds from TTS start until local playback process/stream starts."""
        return self.generate_seconds + self.playback_start_delay_seconds

    @property
    def total_seconds(self) -> float:
        """Total seconds spent generating and playing this response."""
        return self.first_audio_seconds + self.playback_seconds


class VoiceTtsClient(Protocol):
    """Common async TTS interface used by the voice daemon."""

    async def speak(self, text: str) -> TtsTiming:
        """Speak ``text`` and return timing after playback completes."""
        ...

    async def close(self) -> None:
        """Release any long-lived network resources held by the client."""
        ...
