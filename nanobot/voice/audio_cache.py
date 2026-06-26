"""File-backed audio cache for deterministic spoken answers (dual-thinking V1).

The voice daemon re-speaks a small, bounded set of fully deterministic answers —
notably ``DIRECT_LOCAL current_time``, whose spoken form has at most 1440 distinct
values per minute. Caching the synthesized audio lets a repeat answer play from a
local file instead of paying OpenAI TTS first-chunk latency.

Only time answers are cached in V1 (see design §13). The cache stores raw 24kHz
16-bit mono PCM — the same bytes the streaming playback path consumes — so a hit
plays with no decoding and no network.
"""

from __future__ import annotations

import hashlib
import re
import time
from pathlib import Path

from loguru import logger

# Matches the rendered forms in ``nanobot/agent/direct_local.py``. Kept in sync
# by ``tests/test_audio_cache.py``, which renders every minute and asserts a match.
_ZH_TIME = re.compile(r"^现在是(凌晨|上午|中午|下午|晚上)([1-9]|1[0-2])点(([1-9]|[1-5][0-9])分)?$")
_EN_TIME = re.compile(r"^It's ([1-9]|1[0-2]):[0-5][0-9] (AM|PM)\.$")


def is_time_answer(text: str) -> bool:
    """Return whether ``text`` is a deterministic clock-time answer.

    Only these are eligible for audio caching in V1 — date and weekday answers,
    and anything else, are intentionally excluded.
    """
    text = text.strip()
    return bool(_ZH_TIME.match(text) or _EN_TIME.match(text))


class VoiceAudioCache:
    """A tiny file-backed LRU cache mapping a key string to raw audio bytes."""

    def __init__(self, cache_dir: Path | str, *, max_entries: int = 3000) -> None:
        self._dir = Path(cache_dir).expanduser()
        self._max_entries = max(1, max_entries)

    def get(self, key: str) -> bytes | None:
        """Return cached bytes for ``key``, or ``None`` on a miss.

        A hit refreshes the file mtime so eviction approximates LRU.
        """
        path = self._path_for(key)
        try:
            data = path.read_bytes()
        except (FileNotFoundError, OSError):
            return None
        try:
            path.touch()
        except OSError:
            pass
        return data or None

    def put(self, key: str, data: bytes) -> None:
        """Store ``data`` for ``key``, evicting the oldest entries past the cap."""
        if not data:
            return
        try:
            self._dir.mkdir(parents=True, exist_ok=True)
            tmp = self._path_for(key).with_suffix(".tmp")
            tmp.write_bytes(data)
            tmp.replace(self._path_for(key))
            self._evict_if_needed()
        except OSError:
            logger.exception("Failed to write voice audio cache entry")

    def _path_for(self, key: str) -> Path:
        digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:32]
        return self._dir / f"{digest}.pcm"

    def _evict_if_needed(self) -> None:
        entries = list(self._dir.glob("*.pcm"))
        if len(entries) <= self._max_entries:
            return
        entries.sort(key=lambda p: _safe_mtime(p))
        for path in entries[: len(entries) - self._max_entries]:
            try:
                path.unlink()
            except OSError:
                pass


def _safe_mtime(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:
        return time.time()
