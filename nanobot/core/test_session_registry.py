"""Tests for SessionRegistry: in-memory mapping plus optional persistence."""

from __future__ import annotations

from nanobot.core.session_registry import SessionRegistry


def test_set_overwrites() -> None:
    registry = SessionRegistry()
    assert registry.get("telegram:123") is None
    registry.set("telegram:123", "personal:a")
    registry.set("telegram:123", "personal:b")
    assert registry.get("telegram:123") == "personal:b"


def test_sessions_lists_distinct_values() -> None:
    registry = SessionRegistry()
    assert registry.sessions() == set()
    registry.set("telegram:1", "personal:a")
    registry.set("voice:main", "personal:a")
    registry.set("telegram:2", "personal:b")
    assert registry.sessions() == {"personal:a", "personal:b"}


def test_persists_and_reloads(tmp_path) -> None:
    path = tmp_path / "session_registry.json"
    registry = SessionRegistry(path=path)
    registry.set("telegram:7", "personal:shopping")
    assert path.exists()
    # A fresh registry over the same path loads the persisted mapping.
    reloaded = SessionRegistry(path=path)
    assert reloaded.get("telegram:7") == "personal:shopping"
    assert reloaded.sessions() == {"personal:shopping"}


def test_atomic_write_leaves_no_temp(tmp_path) -> None:
    path = tmp_path / "session_registry.json"
    SessionRegistry(path=path).set("a:1", "personal:x")
    # The temp file is renamed into place, not left behind.
    assert not (tmp_path / "session_registry.json.tmp").exists()
    assert list(tmp_path.iterdir()) == [path]


def test_tolerates_corrupt_file(tmp_path) -> None:
    path = tmp_path / "session_registry.json"
    path.write_text("{not valid json", encoding="utf-8")
    registry = SessionRegistry(path=path)  # starts empty rather than raising
    assert registry.sessions() == set()
    # …and can still write over the bad file.
    registry.set("a:1", "personal:x")
    assert SessionRegistry(path=path).get("a:1") == "personal:x"


def test_without_path_stays_in_memory(tmp_path) -> None:
    registry = SessionRegistry()
    registry.set("a:1", "personal:x")
    assert registry.get("a:1") == "personal:x"
    assert list(tmp_path.iterdir()) == []  # nothing written anywhere
