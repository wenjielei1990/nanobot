"""Context variables for dependency-free stateless execution."""

from contextvars import ContextVar
from typing import Optional

# Core routing variables required for sending messages and dispatching
ctx_channel: ContextVar[str] = ContextVar("ctx_channel", default="cli")
ctx_chat_id: ContextVar[str] = ContextVar("ctx_chat_id", default="direct")

# Turn-level tracking (used by MessageTool to suppress final agent response if tool was used)
ctx_msg_sent_in_turn: ContextVar[bool] = ContextVar(
    "ctx_msg_sent_in_turn", default=False
)

# Optional metadata reference for thread reply mapping
ctx_message_id: ContextVar[Optional[str]] = ContextVar("ctx_message_id", default=None)

