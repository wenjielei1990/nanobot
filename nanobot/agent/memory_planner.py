"""Memory retrieval planning helpers for the agent runtime."""

from __future__ import annotations

import re

from nanobot.core.contracts import MemoryRetrievalPlan, QuerySketch


class DefaultMemoryRetrievalPlanner:
    """Minimal per-turn planner that returns the configured default plan."""

    def __init__(self, default_plan: MemoryRetrievalPlan | None = None):
        self.default_plan = default_plan or MemoryRetrievalPlan()

    def plan(
        self,
        *,
        session_key: str,
        user_text: str,
        l1_history: list[dict[str, object]],
        query_sketch: QuerySketch | None = None,
    ) -> MemoryRetrievalPlan:
        del session_key, user_text, l1_history, query_sketch
        return MemoryRetrievalPlan(
            mode=self.default_plan.mode,
            top_k=self.default_plan.top_k,
            metadata=dict(self.default_plan.metadata),
        )


class HeuristicMemoryRetrievalPlanner(DefaultMemoryRetrievalPlanner):
    """Cue-based planner that selectively expands retrieval scope."""

    _HARD_RECALL_CUES = (
        "last week",
        "last month",
        "months ago",
        "earlier",
        "before",
        "previously",
        "history",
        "past",
        "上次",
        "上周",
        "上个月",
        "前几天",
        "以前",
        "之前",
    )

    _SOFT_RECALL_CUES = (
        "remember",
        "remind me",
        "recall",
        "what did i say",
        "what was",
        "did we discuss",
        "have we talked",
        "i mentioned",
        "you mentioned",
        "we talked",
        "we discussed",
        "still remember",
        "do you remember",
        "记得",
        "还记得",
        "你还记得",
        "提过",
        "说过",
        "聊过",
        "讨论过",
    )

    _REFERENTIAL_CUES = (
        "the one",
        "that plan",
        "that project",
        "that issue",
        "that thing",
        "那个",
        "那个计划",
        "那个项目",
        "那件事",
        "那次",
    )

    _TERM_PATTERN = re.compile(r"[a-z0-9]{4,}|[\u4e00-\u9fff]{2,}")
    _STOP_TERMS = {
        "remember",
        "recall",
        "history",
        "past",
        "before",
        "earlier",
        "previously",
        "mentioned",
        "discussed",
        "talked",
        "about",
        "what",
        "said",
        "last",
        "week",
        "month",
        "time",
        "still",
        "plan",
        "project",
        "issue",
        "thing",
        "记得",
        "之前",
        "上次",
        "上周",
        "上个月",
        "以前",
        "提过",
        "说过",
        "聊过",
        "讨论过",
        "那个",
        "那次",
        "那件事",
    }

    @classmethod
    def _normalize(cls, text: str) -> str:
        return re.sub(r"\s+", " ", text.strip().lower())

    @classmethod
    def _contains_any(cls, text: str, cues: tuple[str, ...]) -> bool:
        return any(cue in text for cue in cues)

    @classmethod
    def _content_to_text(cls, content: object) -> str:
        if isinstance(content, str):
            return content
        if isinstance(content, list):
            parts: list[str] = []
            for item in content:
                if isinstance(item, dict):
                    if item.get("type") == "text" and isinstance(item.get("text"), str):
                        parts.append(item["text"])
                    elif isinstance(item.get("content"), str):
                        parts.append(item["content"])
            return " ".join(parts)
        return ""

    @classmethod
    def _extract_terms(cls, text: str) -> set[str]:
        normalized = cls._normalize(text)
        return {
            term
            for term in cls._TERM_PATTERN.findall(normalized)
            if term not in cls._STOP_TERMS
        }

    @classmethod
    def _recent_history_text(
        cls, l1_history: list[dict[str, object]], *, limit: int = 8
    ) -> str:
        recent = l1_history[-limit:]
        return cls._normalize(
            " ".join(cls._content_to_text(item.get("content")) for item in recent)
        )

    def plan(
        self,
        *,
        session_key: str,
        user_text: str,
        l1_history: list[dict[str, object]],
        query_sketch: QuerySketch | None = None,
    ) -> MemoryRetrievalPlan:
        """Return a per-turn retrieval plan using conservative recall heuristics.

        Most turns stay on the default plan. We only expand to `l2_l3` when the
        user explicitly signals recall, prior discussion, or longer-range
        temporal lookup.
        """
        del session_key
        base_plan = super().plan(session_key="", user_text="", l1_history=[])
        metadata = dict(base_plan.metadata)
        normalized = self._normalize(user_text)
        history_text = self._recent_history_text(l1_history)
        overlap_terms = self._extract_terms(user_text) & self._extract_terms(
            history_text
        )

        mode = base_plan.mode
        if mode != "l2_l3" and query_sketch is not None:
            if query_sketch.view_hint in {"recent_episodic", "historical"}:
                mode = "l2_l3"
                metadata["planner"] = "heuristic_memory_retrieval_planner"
                metadata["planner_trigger"] = f"query_sketch:{query_sketch.view_hint}"
            elif query_sketch.internal_resolution_required:
                mode = "l2_l3"
                metadata["planner"] = "heuristic_memory_retrieval_planner"
                metadata["planner_trigger"] = (
                    "query_sketch:internal_resolution_required"
                )

        if mode != "l2_l3" and self._contains_any(normalized, self._HARD_RECALL_CUES):
            mode = "l2_l3"
            metadata["planner"] = "heuristic_memory_retrieval_planner"
            metadata["planner_trigger"] = "hard_recall_cue"
        elif (
            mode != "l2_l3"
            and self._contains_any(normalized, self._SOFT_RECALL_CUES)
            and not overlap_terms
        ):
            mode = "l2_l3"
            metadata["planner"] = "heuristic_memory_retrieval_planner"
            metadata["planner_trigger"] = "soft_recall_without_l1_match"
        elif (
            mode != "l2_l3"
            and self._contains_any(normalized, self._REFERENTIAL_CUES)
            and not overlap_terms
        ):
            mode = "l2_l3"
            metadata["planner"] = "heuristic_memory_retrieval_planner"
            metadata["planner_trigger"] = "unresolved_reference"

        return MemoryRetrievalPlan(
            mode=mode,
            top_k=base_plan.top_k,
            metadata=metadata,
        )
