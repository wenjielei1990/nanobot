"""Text-to-speech backend protocol for nanobot voice output."""

from __future__ import annotations

from typing import Protocol


class VoiceTtsClient(Protocol):
    """Common async TTS interface used by the voice daemon."""

    async def speak(self, text: str) -> None:
        """Speak ``text`` and return after playback completes."""
        ...
