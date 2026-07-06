"""Legacy context variables for dependency-free stateless execution.

This module is a compatibility bridge for older tools that still need implicit
turn metadata. Avoid adding new values here; prefer explicit runtime/tool
context objects passed through normal function calls. Long term, this module
should shrink and eventually disappear.
"""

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

# Account-level identity for knowledge-store writes (set by AgentRunner):
# "<channel>:<sender_id>". Provenance reuses ctx_message_id (always populated;
# turn_id is trace-only). request_user_id defaults to the single-user id.
ctx_request_user_id: ContextVar[str] = ContextVar("ctx_request_user_id", default="default")
