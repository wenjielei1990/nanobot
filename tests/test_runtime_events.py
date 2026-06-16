from __future__ import annotations

from nanobot.bus.events import OutboundMessage
from nanobot.core.runtime_events import RuntimeEvent, RuntimeEventNormalizer


def test_runtime_event_to_outbound_message_only_emits_canonical_event_type() -> None:
    message = RuntimeEventNormalizer.to_outbound_message(
        RuntimeEvent(
            event_type="turn.complete",
            channel="cli",
            chat_id="chat-1",
            metadata={"trace_id": "trace-1"},
        )
    )

    assert message.metadata["_runtime_event_type"] == "turn.complete"
    assert "_completion" not in message.metadata
    assert "_progress" not in message.metadata
    assert "_error" not in message.metadata


def test_runtime_event_from_outbound_message_requires_canonical_event_type_for_non_final() -> (
    None
):
    event = RuntimeEventNormalizer.from_outbound_message(
        OutboundMessage(
            channel="ws",
            chat_id="chat-1",
            content="thinking",
            metadata={"_runtime_event_type": "progress"},
        )
    )

    assert event.event_type == "progress"

    fallback = RuntimeEventNormalizer.from_outbound_message(
        OutboundMessage(
            channel="ws",
            chat_id="chat-1",
            content="thinking",
            metadata={},
        )
    )

    assert fallback.event_type == "assistant.final"
