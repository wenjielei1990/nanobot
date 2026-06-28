"""Tests for CommandDispatcher parsing and the command allowlist.

Covers the narrow command detection (paths and natural language are not
commands), the unknown-command behavior (bare hint vs. fall-through), and that
known commands act on the effective session passed in by the runner.
"""

from __future__ import annotations

from nanobot.agent.dispatcher import CommandDispatcher
from nanobot.bus.events import InboundMessage


class _FakeRunner:
    def __init__(self) -> None:
        self.cancelled_key: str | None = None
        self.reset_key: str | None = None
        self.switched: tuple[str, str] | None = None
        self.sessions_list: list[str] = ["personal:main"]

    async def cancel_session(self, session_key: str) -> int:
        self.cancelled_key = session_key
        return 1

    async def reset_session(self, session_key: str) -> bool:
        self.reset_key = session_key
        return True

    def switch_session(self, source_id: str, session_id: str) -> None:
        self.switched = (source_id, session_id)

    def list_sessions(self) -> list[str]:
        return list(self.sessions_list)


def _msg(content: str, *, channel: str = "telegram", chat_id: str = "1") -> InboundMessage:
    return InboundMessage(
        channel=channel, sender_id="u", chat_id=chat_id, content=content
    )


async def test_known_command_is_handled() -> None:
    dispatcher = CommandDispatcher(_FakeRunner())
    handled, out = await dispatcher.dispatch(_msg("/help"), "personal:main")
    assert handled is True
    assert out is not None and "commands" in out.content.lower()


async def test_path_like_messages_are_not_commands() -> None:
    dispatcher = CommandDispatcher(_FakeRunner())
    for text in ["/etc/hosts", "/Users/foo what is this?", "/home/me/file.txt"]:
        assert await dispatcher.dispatch(_msg(text), "s") == (False, None)


async def test_unknown_bare_command_returns_hint() -> None:
    dispatcher = CommandDispatcher(_FakeRunner())
    handled, out = await dispatcher.dispatch(_msg("/settings"), "s")
    assert handled is True
    assert out is not None and "Unknown nanobot command" in out.content


async def test_unknown_command_with_trailing_text_falls_through() -> None:
    # "/home 帮我看看这个目录" reads as a path/NL question, not a command.
    dispatcher = CommandDispatcher(_FakeRunner())
    assert await dispatcher.dispatch(
        _msg("/home 帮我看看这个目录下面有什么"), "s"
    ) == (False, None)


async def test_plain_message_is_not_a_command() -> None:
    dispatcher = CommandDispatcher(_FakeRunner())
    assert await dispatcher.dispatch(_msg("hello there"), "s") == (False, None)


async def test_stop_acts_on_effective_session_and_replies_to_channel() -> None:
    runner = _FakeRunner()
    dispatcher = CommandDispatcher(runner)
    handled, out = await dispatcher.dispatch(
        _msg("/stop", channel="telegram", chat_id="555"), "personal:main"
    )
    assert handled is True
    assert runner.cancelled_key == "personal:main"
    assert out is not None and out.channel == "telegram"


async def test_new_acts_on_effective_session() -> None:
    runner = _FakeRunner()
    dispatcher = CommandDispatcher(runner)
    await dispatcher.dispatch(_msg("/new"), "personal:main")
    assert runner.reset_key == "personal:main"


async def test_command_with_trailing_args_still_dispatches() -> None:
    runner = _FakeRunner()
    dispatcher = CommandDispatcher(runner)
    handled, _ = await dispatcher.dispatch(_msg("/stop now please"), "s")
    assert handled is True
    assert runner.cancelled_key == "s"


async def test_session_shows_current() -> None:
    dispatcher = CommandDispatcher(_FakeRunner())
    handled, out = await dispatcher.dispatch(_msg("/session"), "personal:work")
    assert handled is True
    assert out is not None and "personal:work" in out.content


async def test_switch_namespaces_bare_name_via_runner() -> None:
    runner = _FakeRunner()
    dispatcher = CommandDispatcher(runner)
    handled, out = await dispatcher.dispatch(
        _msg("/switch shopping", channel="telegram", chat_id="7"), "personal:main"
    )
    assert handled is True
    assert runner.switched == ("telegram:7", "personal:shopping")
    assert out is not None and "personal:shopping" in out.content


async def test_switch_keeps_explicit_namespace() -> None:
    runner = _FakeRunner()
    dispatcher = CommandDispatcher(runner)
    await dispatcher.dispatch(_msg("/switch work:proj"), "personal:main")
    assert runner.switched == ("telegram:1", "work:proj")


async def test_switch_without_arg_shows_usage() -> None:
    runner = _FakeRunner()
    dispatcher = CommandDispatcher(runner)
    handled, out = await dispatcher.dispatch(_msg("/switch"), "personal:main")
    assert handled is True
    assert runner.switched is None
    assert out is not None and "Usage" in out.content


async def test_sessions_lists_and_marks_current() -> None:
    runner = _FakeRunner()
    runner.sessions_list = ["personal:main", "personal:shopping"]
    dispatcher = CommandDispatcher(runner)
    handled, out = await dispatcher.dispatch(_msg("/sessions"), "personal:shopping")
    assert handled is True
    assert out is not None
    assert "personal:main" in out.content
    assert "personal:shopping" in out.content
    assert "← current" in out.content
