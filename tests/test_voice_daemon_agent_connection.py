"""Tests for the voice daemon's persistent agent WebSocket connection."""

from __future__ import annotations

import json

import pytest

from nanobot.voice.daemon import VoiceDaemon


def _make_daemon() -> VoiceDaemon:
    """Build a VoiceDaemon without running the heavy __init__ (config/mic/model)."""
    daemon = object.__new__(VoiceDaemon)
    daemon._agent_ws = None
    daemon._session_key = "voice:main"
    daemon._nanobot_ws_url = "ws://test"
    daemon._tts = None
    daemon._debug_mode = False
    daemon._client_timezone = None
    daemon._client_location = ""
    return daemon


class _FakeWs:
    def __init__(self) -> None:
        self.sent: list[str] = []
        self._acks = [
            json.dumps({"event_type": "session.ack"}),
            json.dumps({"event_type": "session.ack"}),
        ]
        self.closes = 0

    async def recv(self) -> str:
        return self._acks.pop(0)

    async def send(self, message: str) -> None:
        self.sent.append(message)

    async def close(self) -> None:
        self.closes += 1

    def __aiter__(self):
        async def _gen():
            yield json.dumps(
                {"event_type": "assistant.final", "payload": {"text": "ok"}}
            )

        return _gen()


@pytest.mark.asyncio
async def test_agent_connection_is_reused_across_turns(monkeypatch) -> None:
    fake = _FakeWs()
    connect_calls = 0

    async def _fake_connect(url):
        nonlocal connect_calls
        connect_calls += 1
        assert url == "ws://test"
        return fake

    monkeypatch.setattr("websockets.connect", _fake_connect)

    daemon = _make_daemon()
    assert await daemon._send_to_agent("hi") == "ok"
    assert await daemon._send_to_agent("again") == "ok"

    # Connected and bound the session exactly once across two turns.
    assert connect_calls == 1
    session_starts = [m for m in fake.sent if "session.start" in m]
    user_messages = [m for m in fake.sent if "user.message" in m]
    assert len(session_starts) == 1
    assert len(user_messages) == 2
    assert daemon._agent_ws is fake


@pytest.mark.asyncio
async def test_stale_connection_reconnects_once_and_resends(monkeypatch) -> None:
    first = _FakeWs()
    second = _FakeWs()
    connect_calls = 0

    async def _fake_connect(url):
        nonlocal connect_calls
        connect_calls += 1
        return second

    monkeypatch.setattr("websockets.connect", _fake_connect)

    # The user-message send fails as if the server dropped the idle connection
    # between turns. The handshake on `first` already happened on a prior turn.
    async def _raise_send(_message: str) -> None:
        raise ConnectionError("connection closed")

    first.send = _raise_send  # type: ignore[method-assign]

    daemon = _make_daemon()
    daemon._agent_ws = first  # cached, session already bound on a prior turn

    assert await daemon._send_to_agent("hi") == "ok"

    # Reconnected exactly once and the live message landed on the fresh socket.
    assert connect_calls == 1
    assert first.closes == 1
    assert any("user.message" in m for m in second.sent)
    assert daemon._agent_ws is second
