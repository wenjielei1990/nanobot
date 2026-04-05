"""Reference search planning helpers for the agent runtime."""

from __future__ import annotations

from nanobot.core.contracts import ReferenceSearchPlan, ReferenceSnippet


class DefaultReferenceSearchPlanner:
    """Minimal per-turn planner that disables reference search by default."""

    def plan(
        self,
        *,
        session_key: str,
        user_text: str,
        l1_history: list[dict[str, object]],
    ) -> ReferenceSearchPlan:
        del session_key, user_text, l1_history
        return ReferenceSearchPlan()


class DefaultReferenceSearcher:
    """No-op reference searcher used before real sources are connected."""

    def search(
        self,
        *,
        session_key: str,
        user_text: str,
        l1_history: list[dict[str, object]],
        plan: ReferenceSearchPlan,
    ) -> list[ReferenceSnippet]:
        del session_key, user_text, l1_history, plan
        return []
