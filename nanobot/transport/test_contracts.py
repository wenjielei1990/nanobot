"""Unit tests for WebSocket transport contracts."""

from nanobot.bus.events import OutboundMessage
from nanobot.transport.contracts import TransportInboundEvent, TransportOutboundEvent


def test_inbound_user_message_converts_to_bus_message() -> None:
    event = TransportInboundEvent.model_validate(
        {
            "event_type": "user.message",
            "session_id": "ws:chat-1",
            "turn_id": "turn-1",
            "trace_id": "trace-1",
            "seq": 3,
            "payload": {
                "text": "hello",
                "sender_id": "u-1",
                "channel": "ws",
                "chat_id": "chat-1",
                "media": ["/tmp/a.png", 1, None],
                "message_id": "m-1",
            },
            "metadata": {
                "source": "ui",
                "input_mode": "voice",
                "output_mode": "audio",
            },
        }
    )

    msg = event.to_bus_message()
    assert msg.session_key == "ws:chat-1"
    assert msg.channel == "ws"
    assert msg.chat_id == "chat-1"
    assert msg.sender_id == "u-1"
    assert msg.content == "hello"
    assert msg.media == ["/tmp/a.png"]
    assert msg.metadata["source"] == "ui"
    assert msg.metadata["turn_id"] == "turn-1"
    assert msg.metadata["trace_id"] == "trace-1"
    assert msg.metadata["seq"] == 3
    assert msg.metadata["message_id"] == "m-1"
    assert msg.metadata["client_input_mode"] == "voice"
    assert msg.metadata["client_output_mode"] == "audio"


def test_inbound_session_id_no_longer_drives_the_agent_session() -> None:
    # A Telegram/voice-style client sends only session_id (its connection key).
    # The agent session must come from source_id (channel:chat_id), not the
    # connection's session_id, so implicit clients can share / be routed.
    event = TransportInboundEvent.model_validate(
        {
            "event_type": "user.message",
            "session_id": "telegram:conn-1",
            "payload": {"text": "hi", "channel": "telegram", "chat_id": "123"},
        }
    )
    msg = event.to_bus_message()
    assert msg.requested_session_id is None
    assert msg.source_id == "telegram:123"
    assert msg.session_key == "telegram:123"


def test_inbound_requested_session_id_sets_the_session() -> None:
    event = TransportInboundEvent.model_validate(
        {
            "event_type": "user.message",
            "session_id": "ws:conn-1",
            "requested_session_id": "personal:shopping",
            "payload": {"text": "hi", "channel": "ws", "chat_id": "conn-1"},
        }
    )
    msg = event.to_bus_message()
    assert msg.requested_session_id == "personal:shopping"
    assert msg.session_key == "personal:shopping"


def test_inbound_explicit_source_id_overrides_channel_chat() -> None:
    event = TransportInboundEvent.model_validate(
        {
            "event_type": "user.message",
            "session_id": "voice:conn-1",
            "source_id": "voice:main",
            "payload": {"text": "hi", "channel": "voice", "chat_id": "device-7"},
        }
    )
    msg = event.to_bus_message()
    assert msg.source_id == "voice:main"


def test_inbound_to_bus_message_requires_user_message_event() -> None:
    event = TransportInboundEvent.model_validate(
        {"event_type": "ping", "session_id": "ws:chat-1", "payload": {}}
    )

    try:
        event.to_bus_message()
    except ValueError as e:
        assert "Only user.message" in str(e)
    else:
        raise AssertionError("Expected ValueError")


def test_outbound_progress_maps_to_progress_event() -> None:
    msg = OutboundMessage(
        channel="ws",
        chat_id="chat-1",
        content="thinking",
        metadata={
            "_runtime_event_type": "progress",
            "session_id": "ws:chat-1",
            "turn_id": "turn-1",
        },
    )

    event = TransportOutboundEvent.from_bus_message(msg)
    assert event.event_type == "progress"
    assert event.session_id == "ws:chat-1"
    assert event.turn_id == "turn-1"
    assert event.payload["text"] == "thinking"


def test_outbound_final_maps_to_assistant_final_event() -> None:
    msg = OutboundMessage(channel="ws", chat_id="chat-1", content="done")
    event = TransportOutboundEvent.from_bus_message(msg)
    assert event.event_type == "assistant.final"
    assert event.session_id == "chat-1"
    assert event.payload["text"] == "done"


def test_outbound_completion_maps_to_turn_complete_event() -> None:
    msg = OutboundMessage(
        channel="ws",
        chat_id="chat-1",
        content="",
        metadata={
            "_runtime_event_type": "turn.complete",
            "session_id": "ws:chat-1",
            "turn_id": "turn-1",
        },
    )

    event = TransportOutboundEvent.from_bus_message(msg)
    assert event.event_type == "turn.complete"
    assert event.session_id == "ws:chat-1"
    assert event.turn_id == "turn-1"


def test_outbound_error_maps_from_runtime_event_type() -> None:
    msg = OutboundMessage(
        channel="ws",
        chat_id="chat-1",
        content="oops",
        metadata={"_runtime_event_type": "error"},
    )

    event = TransportOutboundEvent.from_bus_message(msg)
    assert event.event_type == "error"
    assert event.payload["text"] == "oops"
