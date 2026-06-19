"""Speech-to-text backends for nanobot voice input."""

from __future__ import annotations

from pathlib import Path


def transcribe_openai(audio_path: Path, *, api_key: str, language: str | None = None) -> str:
    """Transcribe audio using the OpenAI Whisper API."""
    import httpx

    with audio_path.open("rb") as f:
        audio_bytes = f.read()

    files = {"file": (audio_path.name, audio_bytes, "application/octet-stream")}
    data = {"model": "whisper-1"}
    if language:
        data["language"] = language

    resp = httpx.post(
        "https://api.openai.com/v1/audio/transcriptions",
        headers={"Authorization": f"Bearer {api_key}"},
        files=files,
        data=data,
        timeout=60,
    )
    resp.raise_for_status()
    return resp.json()["text"].strip()


def transcribe_local(
    audio_path: Path,
    *,
    model_size: str = "base",
    language: str | None = None,
) -> str:
    """Transcribe audio using faster-whisper (local, no API key needed)."""
    try:
        from faster_whisper import WhisperModel
    except ImportError as e:
        raise RuntimeError(
            "faster-whisper is not installed. Run: pip install faster-whisper"
        ) from e

    model = WhisperModel(model_size, device="cpu", compute_type="int8")
    segments, _ = model.transcribe(str(audio_path), language=language)
    return " ".join(seg.text.strip() for seg in segments).strip()


def transcribe(
    audio_path: Path,
    *,
    provider: str = "openai",
    api_key: str = "",
    model_size: str = "base",
    language: str | None = None,
) -> str:
    """Transcribe an audio file using the specified provider."""
    if provider == "openai":
        if not api_key:
            raise RuntimeError(
                "OpenAI API key is required for STT. Set providers.openai.api_key in config "
                "or export OPENAI_API_KEY."
            )
        return transcribe_openai(audio_path, api_key=api_key, language=language)
    elif provider == "local":
        return transcribe_local(audio_path, model_size=model_size, language=language)
    else:
        raise ValueError(f"Unknown STT provider: {provider!r}. Use 'openai' or 'local'.")
