"""Command dispatcher for isolating system commands out of the main agent loop."""

from typing import TYPE_CHECKING, Tuple

from nanobot.bus.events import InboundMessage, OutboundMessage
from nanobot.core.runtime_events import RuntimeEvent, RuntimeEventNormalizer

if TYPE_CHECKING:
    from nanobot.agent.runner import AgentRunner


class CommandDispatcher:
    """Handles parsing and executing system commands (e.g. /stop, /new, /help)."""

    def __init__(self, runner: "AgentRunner"):
        self._runner = runner

    async def dispatch(
        self, msg: InboundMessage, session_key: str
    ) -> Tuple[bool, OutboundMessage | None]:
        """
        Check if the message is a system command. If it is, execute it entirely within
        this method.

        ``session_key`` is the effective session the command acts on (resolved by
        the runner), which may differ from ``msg.session_key`` when a source maps
        onto a shared session. Replies still route back via ``msg.channel`` /
        ``msg.chat_id``.

        Returns:
            Tuple[bool, OutboundMessage | None]:
                bool: True if the message was handled as a command, False if it was passed through.
                OutboundMessage | None: Optionally, the message to respond back to the bus.
        """
        content = msg.content.strip() if msg.content else ""
        if not content.startswith("/"):
            return False, None

        cmd = content.lower()

        if cmd == "/stop":
            total = await self._runner.cancel_session(session_key)
            out_content = (
                f"⏹ Stopped {total} task(s)." if total else "No active task to stop."
            )
            return True, RuntimeEventNormalizer.to_outbound_message(
                RuntimeEvent(
                    event_type="assistant.final",
                    channel=msg.channel,
                    chat_id=msg.chat_id,
                    content=out_content,
                )
            )

        if cmd == "/new":
            success = await self._runner.reset_session(session_key)
            if success:
                out_content = "New session started."
            else:
                out_content = (
                    "Memory archival failed, session not cleared. Please try again."
                )

            return True, RuntimeEventNormalizer.to_outbound_message(
                RuntimeEvent(
                    event_type="assistant.final",
                    channel=msg.channel,
                    chat_id=msg.chat_id,
                    content=out_content,
                )
            )

        if cmd == "/help":
            out_content = (
                "🐈 nanobot commands:\n"
                "/new — Start a new conversation\n"
                "/stop — Stop the current task\n"
                "/help — Show available commands"
            )
            return True, RuntimeEventNormalizer.to_outbound_message(
                RuntimeEvent(
                    event_type="assistant.final",
                    channel=msg.channel,
                    chat_id=msg.chat_id,
                    content=out_content,
                )
            )

        # Let unknown commands fall through to be processed by LLM.
        return False, None
