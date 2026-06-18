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
            "Search long-term semantic memories. "
            "Use this when you need to recall a specific fact that may not have been "
            "included in the context already loaded at the start of this turn — for "
            "example, a detail tied to a different keyword than the user's current message. "
            "Do not call this if the relevant memory is already visible in your context."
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
