"""Text-to-speech client factory for the voice daemon."""

from __future__ import annotations

from nanobot.voice.macos_say_tts_client import MacOSSayTtsClient, MacOSSayTtsOptions
from nanobot.voice.openai_tts_client import OpenAITtsClient, OpenAITtsOptions
from nanobot.voice.tts import VoiceTtsClient


def build_tts_client(
    *,
    provider: str,
    macos_say: MacOSSayTtsOptions,
    openai: OpenAITtsOptions,
) -> VoiceTtsClient:
    """Create the configured text-to-speech client."""
    normalized = provider.strip().lower()
    if normalized == "macos_say":
        return MacOSSayTtsClient(macos_say)
    if normalized == "openai":
        return OpenAITtsClient(openai)
    raise ValueError(
        f"Unknown voice TTS provider: {provider!r}. Use 'macos_say' or 'openai'."
    )
