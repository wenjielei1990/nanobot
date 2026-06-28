"""Unit tests for WebSocket gateway behavior."""

from __future__ import annotations

import asyncio
import json
from typing import Any
from unittest.mock import MagicMock

from nanobot.bus.events import OutboundMessage
from nanobot.bus.queue import MessageBus
from nanobot.transport.ws_gateway import WebSocketGateway


class _FakeWebSocket:
    def __init__(self):
        self.sent: list[dict[str, Any]] = []
        self.closed = False

    async def send(self, payload: str) -> None:
        self.sent.append(json.loads(payload))

    async def close(self) -> None:
        self.closed = True


async def test_handle_frame_ping_returns_pong() -> None:
    gateway = WebSocketGateway(bus=MessageBus())
    ws = _FakeWebSocket()

    await gateway._handle_frame(
        ws,
        json.dumps({"event_type": "ping", "session_id": "ws:chat-1"}),
    )

    assert ws.sent[-1]["event_type"] == "pong"
    assert ws.sent[-1]["session_id"] == "ws:chat-1"


async def test_handle_frame_invalid_json_returns_error() -> None:
    gateway = WebSocketGateway(bus=MessageBus())
    ws = _FakeWebSocket()

    await gateway._handle_frame(ws, "invalid-json")

    assert ws.sent[-1]["event_type"] == "error"
    assert ws.sent[-1]["payload"]["code"] == "invalid_json"


async def test_handle_frame_session_start_acks_without_binding() -> None:
    gateway = WebSocketGateway(bus=MessageBus())
    ws = _FakeWebSocket()
    gateway._clients.add(ws)

    await gateway._handle_frame(
        ws,
        json.dumps({"event_type": "session.start", "session_id": "ws:chat-9"}),
    )

    # session.start only acknowledges; reply routing binds on inbound messages.
    assert ws.sent[-1]["event_type"] == "session.ack"
    assert ws.sent[-1]["payload"]["message"] == "session_bound"
    assert gateway._connection_clients == {}


async def test_handle_frame_user_message_binds_source_connection() -> None:
    gateway = WebSocketGateway(bus=MessageBus())
    ws = _FakeWebSocket()
    gateway._clients.add(ws)

    await gateway._handle_frame(
        ws,
        json.dumps(
            {
                "event_type": "user.message",
                "session_id": "telegram:conn-1",
                "payload": {"text": "hi", "channel": "telegram", "chat_id": "123"},
            }
        ),
    )

    # The connection is bound to the message's source_id for reply routing.
    assert ws in gateway._connection_clients["telegram:123"]
    assert ws.sent[-1]["event_type"] == "message.accepted"


async def test_handle_frame_user_message_publishes_to_bus_and_acks() -> None:
    bus = MessageBus()
    gateway = WebSocketGateway(bus=bus)
    ws = _FakeWebSocket()
    gateway._clients.add(ws)

    await gateway._handle_frame(
        ws,
        json.dumps(
            {
                "event_type": "user.message",
                "session_id": "ws:chat-1",
                "turn_id": "turn-1",
                "payload": {
                    "text": "hello",
                    "sender_id": "alice",
                    "channel": "ws",
                    "chat_id": "chat-1",
                },
            }
        ),
    )

    inbound = await bus.consume_inbound()
    assert inbound.content == "hello"
    assert inbound.sender_id == "alice"
    assert inbound.session_key == "ws:chat-1"
    assert ws.sent[-1]["event_type"] == "message.accepted"


async def test_handle_frame_user_message_preserves_explicit_debug_mode_false() -> None:
    bus = MessageBus()
    gateway = WebSocketGateway(bus=bus)
    ws = _FakeWebSocket()
    gateway._clients.add(ws)

    await gateway._handle_frame(
        ws,
        json.dumps(
            {
                "event_type": "user.message",
                "session_id": "ws:chat-1",
                "payload": {
                    "text": "hello",
                    "sender_id": "alice",
                    "channel": "ws",
                    "chat_id": "chat-1",
                },
                "metadata": {
                    "source": "local-web-ui",
                    "debug_mode": False,
                },
            }
        ),
    )

    inbound = await bus.consume_inbound()
    assert inbound.metadata["debug_mode"] is False


async def test_handle_frame_debug_trace_get_returns_trace_detail() -> None:
    bus = MessageBus()
    trace_source = MagicMock()
    trace_source.get_trace.return_value = MagicMock(
        to_dict=MagicMock(
            return_value={"trace_id": "trace-1", "request": {"content": "hello"}}
        )
    )
    gateway = WebSocketGateway(bus=bus, trace_source=trace_source)
    ws = _FakeWebSocket()

    await gateway._handle_frame(
        ws,
        json.dumps(
            {
                "event_type": "debug.trace.get",
                "session_id": "ws:chat-1",
                "payload": {
                    "trace_id": "trace-1",
                    "request_id": "req-1",
                },
            }
        ),
    )

    trace_source.get_trace.assert_called_once_with("ws:chat-1", "trace-1")
    assert ws.sent[-1]["event_type"] == "debug.trace.detail"
    assert ws.sent[-1]["trace_id"] == "trace-1"
    assert ws.sent[-1]["payload"]["request_id"] == "req-1"
    assert ws.sent[-1]["payload"]["found"] is True
    assert ws.sent[-1]["payload"]["trace"]["trace_id"] == "trace-1"


async def test_handle_frame_debug_trace_get_requires_session_id() -> None:
    bus = MessageBus()
    trace_source = MagicMock()
    gateway = WebSocketGateway(bus=bus, trace_source=trace_source)
    ws = _FakeWebSocket()

    await gateway._handle_frame(
        ws,
        json.dumps(
            {
                "event_type": "debug.trace.get",
                "payload": {
                    "trace_id": "trace-1",
                    "request_id": "req-1",
                },
            }
        ),
    )

    trace_source.get_trace.assert_not_called()
    assert ws.sent[-1]["event_type"] == "error"
    assert ws.sent[-1]["payload"]["code"] == "missing_session"


async def test_dispatch_outbound_routes_to_source_connection_only() -> None:
    bus = MessageBus()
    gateway = WebSocketGateway(bus=bus)
    ws_a = _FakeWebSocket()
    ws_b = _FakeWebSocket()
    gateway._clients = {ws_a, ws_b}
    # Each connection is bound to the source it handles (learned from inbound).
    gateway._connection_clients = {"ws:chat-a": {ws_a}, "ws:chat-b": {ws_b}}
    gateway._running = True

    task = asyncio.create_task(gateway._dispatch_outbound())
    try:
        await bus.publish_outbound(
            OutboundMessage(channel="ws", chat_id="chat-a", content="hi-a")
        )

        for _ in range(30):
            if ws_a.sent:
                break
            await asyncio.sleep(0.01)

        assert len(ws_a.sent) == 1
        assert ws_a.sent[0]["payload"]["text"] == "hi-a"
        assert ws_b.sent == []  # not broadcast to the other source's connection
    finally:
        gateway._running = False
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass


async def test_dispatch_outbound_does_not_cross_talk_between_channels() -> None:
    # Telegram and voice connected at once: a telegram reply must reach only the
    # telegram connection, never leak to the voice daemon (the old broadcast bug).
    bus = MessageBus()
    gateway = WebSocketGateway(bus=bus)
    tg = _FakeWebSocket()
    voice = _FakeWebSocket()
    gateway._clients = {tg, voice}
    gateway._connection_clients = {"telegram:123": {tg}, "voice:main": {voice}}
    gateway._running = True

    task = asyncio.create_task(gateway._dispatch_outbound())
    try:
        await bus.publish_outbound(
            OutboundMessage(channel="telegram", chat_id="123", content="3pm")
        )

        for _ in range(30):
            if tg.sent:
                break
            await asyncio.sleep(0.01)

        assert len(tg.sent) == 1
        assert voice.sent == []  # no cross-talk to the voice connection
    finally:
        gateway._running = False
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
