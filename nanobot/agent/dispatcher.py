"""Command dispatcher for isolating system commands out of the main agent loop."""

import re
from typing import TYPE_CHECKING, Awaitable, Callable, Tuple

from nanobot.bus.events import InboundMessage, OutboundMessage
from nanobot.core.runtime_events import RuntimeEvent, RuntimeEventNormalizer

if TYPE_CHECKING:
    from nanobot.agent.runner import AgentRunner

# A command candidate's first token: a single leading slash, then a lowercase
# letter followed by lowercase alphanumerics/underscores. This deliberately
# excludes paths ("/etc/hosts", "/Users/foo") and anything with a second slash,
# so a natural-language message that merely starts with "/" is not mistaken for
# a command.
_COMMAND_TOKEN = re.compile(r"/[a-z][a-z0-9_]*")

_Result = Tuple[bool, "OutboundMessage | None"]
_Handler = Callable[[InboundMessage, str, str], Awaitable[_Result]]


class CommandDispatcher:
    """Parse and execute system commands (``/stop``, ``/new``, ``/help`` …).

    The handler table doubles as the command allowlist: only registered names
    are executed. An unknown *bare* command returns a short hint, while an
    unknown command trailed by natural language falls through to the agent.
    """

    def __init__(self, runner: "AgentRunner"):
        self._runner = runner
        self._handlers: dict[str, _Handler] = {
            "/stop": self._cmd_stop,
            "/new": self._cmd_new,
            "/help": self._cmd_help,
            "/session": self._cmd_session,
            "/sessions": self._cmd_sessions,
            "/switch": self._cmd_switch,
        }

    @staticmethod
    def _parse_command(content: str) -> tuple[str, str] | None:
        """Split a message into ``(name, args)`` if it is a command candidate.

        Returns ``None`` for anything that is not a command candidate (no
        leading slash, a path-like first token, etc.), which the caller passes
        straight through to the agent.
        """
        text = (content or "").strip()
        if not text.startswith("/"):
            return None
        first, _, rest = text.partition(" ")
        if not _COMMAND_TOKEN.fullmatch(first):
            return None
        return first.lower(), rest.strip()

    async def dispatch(
        self, msg: InboundMessage, session_key: str
    ) -> _Result:
        """Handle ``msg`` if it is a known command.

        ``session_key`` is the effective session the command acts on (resolved
        by the runner), which may differ from the source's own address
        (``msg.source_id``) when a source maps onto a shared session. Replies
        route back via ``msg.channel`` / ``msg.chat_id``.

        Returns ``(handled, response)``:
            * ``(False, None)`` — not a command; continue to the agent loop.
            * ``(True, OutboundMessage)`` — handled; reply to the bus.
        """
        parsed = self._parse_command(msg.content or "")
        if parsed is None:
            return False, None

        name, args = parsed
        handler = self._handlers.get(name)
        if handler is None:
            # Unknown command. A bare one is most likely a platform command or
            # a typo → short hint; one trailed by natural language is most
            # likely a path/NL ("/home 看看 …") → let the agent handle it.
            if args:
                return False, None
            return True, self._reply(msg, f"Unknown nanobot command: {name}. Try /help.")

        return await handler(msg, session_key, args)

    def _reply(self, msg: InboundMessage, content: str) -> OutboundMessage:
        """Build an assistant reply routed back to the message's channel."""
        return RuntimeEventNormalizer.to_outbound_message(
            RuntimeEvent(
                event_type="assistant.final",
                channel=msg.channel,
                chat_id=msg.chat_id,
                content=content,
            )
        )

    # ------------------------------------------------------------------
    # Handlers
    # ------------------------------------------------------------------

    async def _cmd_stop(self, msg: InboundMessage, session_key: str, args: str) -> _Result:
        total = await self._runner.cancel_session(session_key)
        text = f"⏹ Stopped {total} task(s)." if total else "No active task to stop."
        return True, self._reply(msg, text)

    async def _cmd_new(self, msg: InboundMessage, session_key: str, args: str) -> _Result:
        success = await self._runner.reset_session(session_key)
        text = (
            "New session started."
            if success
            else "Memory archival failed, session not cleared. Please try again."
        )
        return True, self._reply(msg, text)

    async def _cmd_help(self, msg: InboundMessage, session_key: str, args: str) -> _Result:
        text = (
            "🐈 nanobot commands:\n"
            "/new — Start a new conversation\n"
            "/stop — Stop the current task\n"
            "/session — Show the current session\n"
            "/sessions — List known sessions\n"
            "/switch <name> — Point this channel at another session\n"
            "/help — Show available commands"
        )
        return True, self._reply(msg, text)

    async def _cmd_session(self, msg: InboundMessage, session_key: str, args: str) -> _Result:
        return True, self._reply(msg, f"Current session: {session_key}")

    async def _cmd_sessions(self, msg: InboundMessage, session_key: str, args: str) -> _Result:
        # Always include the current session, even if no source maps to it yet.
        sessions = sorted(set(self._runner.list_sessions()) | {session_key})
        lines = ["Sessions:"]
        for name in sessions:
            marker = "  ← current" if name == session_key else ""
            lines.append(f"• {name}{marker}")
        return True, self._reply(msg, "\n".join(lines))

    async def _cmd_switch(self, msg: InboundMessage, session_key: str, args: str) -> _Result:
        if not args.strip():
            return True, self._reply(msg, "Usage: /switch <session name>")
        target = self._normalize_session(args)
        self._runner.switch_session(msg.source_id, target)
        return True, self._reply(msg, f"Switched to session: {target}")

    @staticmethod
    def _normalize_session(args: str) -> str:
        """Resolve a /switch argument to a session id.

        A bare name (``shopping``) is namespaced as ``personal:shopping``; a
        value that already carries a namespace (``work:project``) is used as-is.
        """
        token = args.split()[0]
        return token if ":" in token else f"personal:{token}"
