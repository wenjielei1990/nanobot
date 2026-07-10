"""Memory search tool — lets the agent query L2 semantic memories mid-loop."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from nanobot.agent.tools.base import Tool

if TYPE_CHECKING:
    from memstore.protocol import MemStoreProtocol


class SearchMemoryTool(Tool):
    """Search long-term semantic memories stored in memstore."""

    def __init__(self, store: "MemStoreProtocol", user_id: str = "local") -> None:
        self._store = store
        self._user_id = user_id

    @property
    def name(self) -> str:
        return "search_memory"

    @property
    def description(self) -> str:
        return (
            "Search long-term episodic memories from prior conversations. Use this "
            "for past events, decisions, discussion history, reasons, unresolved "
            "threads, or nuanced context, especially when the user asks about what "
            "happened or was discussed before. Do not use it as the authority for a "
            "current structured personal fact such as an address, contact, family "
            "relationship, or durable preference; use search_knowledge for those. "
            "Do not call this when the relevant context is already visible. If results "
            "are insufficient, refine the query or use search_knowledge when the "
            "missing information may be a structured fact."
        )

    @property
    def parameters(self) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Natural-language search query.",
                    "minLength": 1,
                },
                "top_k": {
                    "type": "integer",
                    "description": "Maximum number of results to return (default 5).",
                    "minimum": 1,
                    "maximum": 20,
                },
            },
            "required": ["query"],
        }

    async def execute(self, query: str, top_k: int = 5, **_: Any) -> str:
        try:
            results = self._store.search_memory(
                user_id=self._user_id,
                query=query,
                top_k=top_k,
                search_mode="hybrid",
            )
        except Exception as exc:
            return f"Error: memory search failed: {exc}"

        if not results:
            return "No memories found."

        lines = [f"Found {len(results)} memor{'y' if len(results) == 1 else 'ies'}:\n"]
        for i, r in enumerate(results, 1):
            score = f"{r.score:.2f}" if r.score is not None else "?"
            date = ""
            if r.item.created_at:
                date = f" [{r.item.created_at[:10]}]"
            lines.append(f"[{i}] (score: {score}){date} {r.item.text}")
        return "\n".join(lines)
