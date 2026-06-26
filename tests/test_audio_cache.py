"""Tests for the voice audio cache and time-answer recognizer."""

from __future__ import annotations

from datetime import datetime, timezone

from nanobot.agent.direct_local import (
    _render_date,
    _render_time,
    _render_weekday,
)
from nanobot.voice.audio_cache import VoiceAudioCache, is_time_answer


def test_recognizer_matches_every_rendered_minute() -> None:
    # Every minute of the day, in both languages, must be recognized as cacheable.
    for hour in range(24):
        for minute in range(60):
            dt = datetime(2026, 6, 25, hour, minute, tzinfo=timezone.utc)
            assert is_time_answer(_render_time(dt, "zh")), _render_time(dt, "zh")
            assert is_time_answer(_render_time(dt, "en")), _render_time(dt, "en")


def test_recognizer_rejects_date_and_weekday() -> None:
    dt = datetime(2026, 6, 25, 17, 43, tzinfo=timezone.utc)
    for lang in ("zh", "en"):
        assert not is_time_answer(_render_date(dt, lang))
        assert not is_time_answer(_render_weekday(dt, lang))


def test_recognizer_rejects_arbitrary_text() -> None:
    for text in ["", "现在天气怎么样", "It's sunny.", "现在是下午5点43", "好的"]:
        assert not is_time_answer(text)


def test_cache_put_get_roundtrip(tmp_path) -> None:
    cache = VoiceAudioCache(tmp_path)
    assert cache.get("k1") is None
    cache.put("k1", b"PCM-DATA")
    assert cache.get("k1") == b"PCM-DATA"


def test_cache_ignores_empty_payload(tmp_path) -> None:
    cache = VoiceAudioCache(tmp_path)
    cache.put("k1", b"")
    assert cache.get("k1") is None


def test_cache_evicts_oldest_past_max(tmp_path) -> None:
    import os
    import time

    cache = VoiceAudioCache(tmp_path, max_entries=3)

    # Fill to the cap (no eviction yet) and stamp distinct increasing mtimes.
    base = time.time() - 100
    for i in range(3):
        key = f"k{i}"
        cache.put(key, f"data{i}".encode())
        os.utime(cache._path_for(key), (base + i, base + i))

    # One more put exceeds the cap and evicts the oldest (k0).
    cache.put("k3", b"data3")

    remaining = list(tmp_path.glob("*.pcm"))
    assert len(remaining) == 3
    assert cache.get("k0") is None  # evicted
    assert cache.get("k1") == b"data1"
    assert cache.get("k2") == b"data2"
    assert cache.get("k3") == b"data3"
