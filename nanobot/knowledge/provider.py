"""Query-time knowledge context: pull the few facts a query needs into the prompt.

The store is not injected wholesale (brief §9). For a detected intent (V1: weather
/ location), the provider looks up a small, relevant set of facts read-only,
drops sensitive ones by default, and renders them into a ``system.knowledge``
block. Missing facts are simply skipped.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from nanobot.knowledge.current_view import KnowledgeCurrentViewResolver
from nanobot.knowledge.models import DEFAULT_USER, KnowledgeItem
from nanobot.knowledge.predicates import namespace_for
from nanobot.knowledge.resolver import EntityResolver
from nanobot.knowledge.store import KnowledgeStore

_PRIVATE = ("private", "secret")

# Intent detection (V1: only the weather / "where do I live + units" slice).
_WEATHER_KW = re.compile(
    r"weather|forecast|temperature|rain|umbrella|hot|cold|sunny|"
    r"天气|气温|温度|下雨|降雨|几度|冷|热|晴",
    re.IGNORECASE,
)

# (subject_hint, predicate) to fetch per topic. The subject is resolved read-only.
_WEATHER_FACTS = (
    ("home", "address.city"),
    ("home", "address.state"),
    ("self", "preferences.temperature_unit"),
    ("self", "profile.timezone"),
)

# Human-readable line per predicate (the agent still writes the final prose).
_RENDER = {
    "address.city": "Home city: {value}",
    "address.state": "Home state: {value}",
    "address.street": "Home street: {value}",
    "address.zip": "Home ZIP: {value}",
    "preferences.temperature_unit": "Preferred temperature unit: {value}",
    "profile.timezone": "Timezone: {value}",
    "profile.name": "Name: {value}",
}


@dataclass
class KnowledgeContextItem:
    """One injected fact (kept structured for the trace)."""

    predicate: str
    subject_entity_id: str
    value: Any
    object_entity_id: str | None
    sensitivity: str
    rendered: str


@dataclass
class KnowledgeContext:
    """The facts selected for a query + their rendered ``system.knowledge`` block."""

    items: list[KnowledgeContextItem] = field(default_factory=list)

    def render(self) -> str:
        if not self.items:
            return ""
        lines = "\n".join(f"- {item.rendered}" for item in self.items)
        return f"# Personal Knowledge\n\n{lines}"


class KnowledgeContextProvider:
    """Select + render the knowledge relevant to a query."""

    def __init__(self, store: KnowledgeStore) -> None:
        self._store = store
        self._resolver = EntityResolver(store)
        self._current_view = KnowledgeCurrentViewResolver(store)

    def get_context(
        self,
        *,
        user_text: str,
        request_user_id: str = DEFAULT_USER,
        include_sensitive: bool = False,
    ) -> KnowledgeContext:
        specs: list[tuple[str, str]] = []
        if _WEATHER_KW.search(user_text or ""):
            specs.extend(_WEATHER_FACTS)

        items: list[KnowledgeContextItem] = []
        seen: set[tuple[str, str]] = set()
        for subject_hint, predicate in specs:
            if (subject_hint, predicate) in seen:
                continue
            seen.add((subject_hint, predicate))
            item = self._fetch(subject_hint, predicate, request_user_id, include_sensitive)
            if item is not None:
                items.append(item)
        return KnowledgeContext(items=items)

    def _fetch(
        self, subject_hint: str, predicate: str, request_user_id: str, include_sensitive: bool
    ) -> KnowledgeContextItem | None:
        _, spec = self._store.resolve_predicate(predicate)
        expected = spec.subject_types[0] if spec and len(spec.subject_types) == 1 else None
        subject_id = self._resolver.resolve(
            subject_hint, request_user_id=request_user_id, expected_type=expected, create=False
        )
        if subject_id is None:  # entity doesn't exist yet — nothing to inject
            return None
        facts = self._current_view.list_items(
            subject_entity_id=subject_id,
            predicates=[predicate],
            namespace_ids=[namespace_for(predicate, request_user_id)],
            include_sensitive=True,
            limit=1,
        )
        fact = facts[0] if facts else None
        if fact is None:
            return None
        if not include_sensitive and fact.sensitivity in _PRIVATE:
            return None
        return KnowledgeContextItem(
            predicate=fact.predicate,
            subject_entity_id=subject_id,
            value=fact.value,
            object_entity_id=fact.object_entity_id,
            sensitivity=fact.sensitivity,
            rendered=self._render(fact),
        )

    @staticmethod
    def _render(fact: KnowledgeItem) -> str:
        template = _RENDER.get(fact.predicate)
        if template is not None:
            return template.format(value=fact.value)
        payload = fact.value if fact.value is not None else fact.object_entity_id
        return f"{fact.predicate}: {payload}"
