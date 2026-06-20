from pathlib import Path

AUDIO_SUFFIXES: frozenset[str] = frozenset({".webm", ".mp4", ".mp3", ".wav", ".ogg", ".m4a"})


def is_audio_path(path: str) -> bool:
    """Return True if the path has an audio file extension."""
    return Path(path).suffix.lower() in AUDIO_SUFFIXES
