"""Tests for SessionRouter and the source/session split on InboundMessage.

V1 routing is identity-preserving: an explicit requested session wins,
otherwise the source_id is used as-is — matching the legacy
``session_key_override or f"{channel}:{chat_id}"`` behavior.
"""

from __future__ import annotations

from nanobot.bus.events import InboundMessage
from nanobot.core.runtime_request import RuntimeRequest
from nanobot.core.session_registry import SessionRegistry
from nanobot.core.session_router import (
    DEFAULT_SHARED_SESSION,
    SHARED_SESSION_CHANNELS,
    SessionRouter,
)


def test_resolve_falls_back_to_source_when_no_request() -> None:
    router = SessionRouter()
    assert router.resolve("telegram:123") == "telegram:123"
    assert router.resolve("telegram:123", None) == "telegram:123"
    assert router.resolve("telegram:123", "") == "telegram:123"


def test_resolve_prefers_explicit_request() -> None:
    router = SessionRouter()
    assert router.resolve("web:browser", "personal:shopping") == "personal:shopping"


def test_empty_registry_preserves_source_fallback() -> None:
    router = SessionRouter(SessionRegistry())
    assert router.resolve("telegram:123") == "telegram:123"


def test_resolve_uses_registry_mapping() -> None:
    registry = SessionRegistry()
    registry.set("telegram:123", "personal:shopping")
    router = SessionRouter(registry)
    # Registry mapping is used when no explicit session is requested…
    assert router.resolve("telegram:123") == "personal:shopping"
    # …but an explicit request still wins over the registry.
    assert router.resolve("telegram:123", "personal:main") == "personal:main"
    # Unmapped sources still fall back to their source_id.
    assert router.resolve("voice:main") == "voice:main"


def test_registry_set_overwrites() -> None:
    registry = SessionRegistry()
    assert registry.get("telegram:123") is None
    registry.set("telegram:123", "personal:a")
    registry.set("telegram:123", "personal:b")
    assert registry.get("telegram:123") == "personal:b"


def test_registry_sessions_lists_distinct_values() -> None:
    registry = SessionRegistry()
    assert registry.sessions() == set()
    registry.set("telegram:1", "personal:a")
    registry.set("voice:main", "personal:a")
    registry.set("telegram:2", "personal:b")
    assert registry.sessions() == {"personal:a", "personal:b"}


def _shared_router(registry: SessionRegistry | None = None) -> SessionRouter:
    return SessionRouter(
        registry,
        shared_channels=SHARED_SESSION_CHANNELS,
        default_session=DEFAULT_SHARED_SESSION,
    )


def test_shared_channels_default_to_shared_session() -> None:
    router = _shared_router(SessionRegistry())
    # telegram / voice collapse onto the shared default session…
    assert router.resolve("telegram:123") == "personal:main"
    assert router.resolve("voice:main") == "personal:main"
    # …while other channels stay isolated by source_id.
    assert router.resolve("web:browser") == "web:browser"
    assert router.resolve("cli:direct") == "cli:direct"


def test_shared_default_yields_to_explicit_request() -> None:
    router = _shared_router(SessionRegistry())
    assert router.resolve("telegram:123", "personal:shopping") == "personal:shopping"


def test_registry_wins_over_shared_default() -> None:
    registry = SessionRegistry()
    registry.set("telegram:123", "personal:work")
    router = _shared_router(registry)
    assert router.resolve("telegram:123") == "personal:work"
    # An unmapped shared-channel source still gets the shared default.
    assert router.resolve("telegram:999") == "personal:main"


def test_inbound_source_and_requested_ids_default() -> None:
    msg = InboundMessage(channel="telegram", sender_id="u", chat_id="123", content="hi")
    assert msg.source_id == "telegram:123"
    assert msg.requested_session_id is None
    # Identity: routing the inbound reproduces the legacy session_key.
    assert (
        SessionRouter().resolve(msg.source_id, msg.requested_session_id)
        == msg.session_key
    )


def test_inbound_requested_from_override() -> None:
    msg = InboundMessage(
        channel="web",
        sender_id="u",
        chat_id="browser",
        content="hi",
        session_key_override="personal:shopping",
    )
    assert msg.source_id == "web:browser"
    assert msg.requested_session_id == "personal:shopping"
    assert (
        SessionRouter().resolve(msg.source_id, msg.requested_session_id)
        == "personal:shopping"
    )


def test_from_inbound_uses_effective_session_id() -> None:
    msg = InboundMessage(channel="telegram", sender_id="u", chat_id="123", content="hi")
    req = RuntimeRequest.from_inbound(msg, effective_session_id="personal:main")
    assert req.session_key == "personal:main"


def test_from_inbound_without_effective_preserves_legacy_key() -> None:
    msg = InboundMessage(channel="telegram", sender_id="u", chat_id="123", content="hi")
    req = RuntimeRequest.from_inbound(msg)
    assert req.session_key == "telegram:123"


def test_from_inbound_system_message_ignores_effective() -> None:
    # System messages carry channel:chat_id session semantics regardless of any
    # routed value; the runner does not route them.
    msg = InboundMessage(
        channel="system", sender_id="cron", chat_id="cron:job1", content="tick"
    )
    req = RuntimeRequest.from_inbound(msg, effective_session_id="personal:main")
    assert req.session_key == "cron:job1"
