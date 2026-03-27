"""Memory retrieval planning helpers for the agent runtime."""

from __future__ import annotations

import re

from nanobot.core.contracts import MemoryQuery


class DefaultMemoryQueryPlanner:
    """Compatibility-first per-turn planner for external memory reads."""

    _RECALL_CUES = (
        "remember",
        "remind me",
        "recall",
        "what did i say",
        "what was",
        "did we discuss",
        "have we talked",
        "last time",
        "last week",
        "last month",
        "months ago",
        "earlier",
        "before",
        "previously",
        "i mentioned",
        "you mentioned",
        "we talked",
        "we discussed",
        "history",
        "past",
        "still remember",
        "do you remember",
        "记得",
        "还记得",
        "你还记得",
        "之前",
        "上次",
        "上周",
        "上个月",
        "前几天",
        "以前",
        "提过",
        "说过",
        "聊过",
        "讨论过",
    )

    def __init__(self, default_query: MemoryQuery | None = None):
        self.default_query = default_query or MemoryQuery()

    @classmethod
    def _normalize(cls, text: str) -> str:
        return re.sub(r"\s+", " ", text.strip().lower())

    @classmethod
    def _needs_deep_retrieval(cls, user_text: str) -> bool:
        normalized = cls._normalize(user_text)
        return any(cue in normalized for cue in cls._RECALL_CUES)

    def plan(
        self,
        *,
        session_key: str,
        user_text: str,
        l1_history: list[dict[str, object]],
    ) -> MemoryQuery:
        """Return a per-turn retrieval query using conservative recall heuristics.

        Most turns stay on the default query. We only expand to `l2_l3` when the
        user explicitly signals recall, prior discussion, or longer-range
        temporal lookup.
        """
        del session_key, l1_history
        metadata = dict(self.default_query.metadata)

        mode = self.default_query.mode
        if mode != "l2_l3" and self._needs_deep_retrieval(user_text):
            mode = "l2_l3"
            metadata["planner"] = "default_memory_query_planner"
            metadata["planner_trigger"] = "recall_cue"

        return MemoryQuery(
            mode=mode,
            top_k=self.default_query.top_k,
            metadata=metadata,
        )
