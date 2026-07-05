"""Agent tools for writing to the personal knowledge store.

``remember_fact`` records a durable personal/household fact; sensitive facts come
back needing confirmation, which ``confirm_fact`` finalizes. The tool description
is intentionally minimal (the full predicate guide is loaded on demand, not kept
in every prompt); the server resolves/normalizes/validates.
"""

from __future__ import annotations

from typing import Any

from nanobot.agent.context_vars import ctx_message_id, ctx_request_user_id
from nanobot.agent.tools.base import Tool
from nanobot.knowledge.writer import KnowledgeWriter, WriteResult

_REMEMBER_DESC = (
    "Record a durable personal or household fact the user explicitly states "
    "(home location, a preference, a family member, a contact). "
    "Use subject/key/value, e.g. subject='home' key='address.city' value='Santa Clara', "
    "or subject='self' key='preferences.temperature_unit' value='celsius'. "
    "Prefer existing dotted keys. Do NOT call for current weather, current time, "
    "traffic, transient locations, or anything you are guessing. "
    "If a fact is sensitive it will need confirmation — ask the user, then call confirm_fact. "
    "If you're unsure which key to use or how to model a relationship (address, "
    "residence, work, family), read the 'knowledge-facts' skill first."
)


def _describe(result: WriteResult) -> str:
    if result.status == "written":
        return f"Saved: {result.predicate} = {result.value}."
    if result.status == "needs_confirmation":
        return (
            f"'{result.predicate}' looks sensitive and needs the user's OK. "
            "Ask the user to confirm; if they agree, call confirm_fact with "
            f'confirmation_id="{result.pending_id}".'
        )
    if result.status == "needs_clarification":
        return f"Couldn't save that: {result.message}"
    return result.message or "Nothing to do."


class RememberFactTool(Tool):
    """Write a typed fact to the knowledge store."""

    def __init__(self, writer: KnowledgeWriter) -> None:
        self._writer = writer

    @property
    def name(self) -> str:
        return "remember_fact"

    @property
    def description(self) -> str:
        return _REMEMBER_DESC

    @property
    def parameters(self) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "subject": {
                    "type": "string",
                    "description": "Whose/what the fact is about: 'self', 'home', a "
                    "person's name, or an existing entity.",
                },
                "key": {
                    "type": "string",
                    "description": "The dotted fact key, e.g. address.city, "
                    "preferences.temperature_unit, residence.place.",
                },
                "value": {
                    "type": "string",
                    "description": "The value; for relationship keys, the target "
                    "entity's name (e.g. a place or person).",
                },
            },
            "required": ["subject", "key", "value"],
        }

    async def execute(self, **kwargs: Any) -> str:
        result = self._writer.remember_fact(
            subject=str(kwargs.get("subject", "")),
            key=str(kwargs.get("key", "")),
            value=kwargs.get("value"),
            request_user_id=ctx_request_user_id.get(),
            # message_id is always present; turn_id is trace-only, so leave it None.
            source_item_id=ctx_message_id.get(),
        )
        return _describe(result)


class ConfirmFactTool(Tool):
    """Finalize a fact that ``remember_fact`` flagged as needing confirmation."""

    def __init__(self, writer: KnowledgeWriter) -> None:
        self._writer = writer

    @property
    def name(self) -> str:
        return "confirm_fact"

    @property
    def description(self) -> str:
        return (
            "Confirm and save a sensitive fact that remember_fact returned as "
            "needing confirmation. Only call after the user has agreed."
        )

    @property
    def parameters(self) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "confirmation_id": {
                    "type": "string",
                    "description": "The confirmation_id from the remember_fact result.",
                }
            },
            "required": ["confirmation_id"],
        }

    async def execute(self, **kwargs: Any) -> str:
        result = self._writer.confirm_pending_fact(
            str(kwargs.get("confirmation_id", "")),
            request_user_id=ctx_request_user_id.get(),
        )
        if result.status == "written":
            return f"Saved (confirmed): {result.predicate} = {result.value}."
        return result.message or "No pending fact with that id."
