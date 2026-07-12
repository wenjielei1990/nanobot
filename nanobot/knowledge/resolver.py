"""Read-side entity resolution plus reserved self identity handling.

Entities are household-scoped shared nodes. Resolution matches an LLM-supplied
hint ("self" / "home" / "dad" / an existing alias or id) only when the match is
unique. ``self`` is a keyword, never a stored id: it resolves to the person whose
``account.user_id`` is the current request user and may be created explicitly by
the write path.
"""

from __future__ import annotations

from nanobot.knowledge.models import DEFAULT_NAMESPACE, Entity, KnowledgeItem
from nanobot.knowledge.store import KnowledgeStore

# Keywords that mean "the current request user".
_SELF_ALIASES = {"self", "me", "i", "my", "myself", "我", "我的", "本人"}


class EntityResolver:
    """Resolve read-side entity hints and the reserved self identity."""

    def __init__(
        self, store: KnowledgeStore, *, namespace: str = DEFAULT_NAMESPACE
    ) -> None:
        self._store = store
        self._ns = namespace  # entities live in the household namespace

    def resolve_self(self, request_user_id: str, *, create: bool = True) -> str | None:
        """The person for the current request user.

        Created (with its account.user_id) if new — unless ``create=False`` (reads),
        in which case a missing self returns None.
        """
        for fact in self._store.search_items(
            predicates=["account.user_id"],
            include_sensitive=True,
            namespace_ids=[self._ns],
        ):
            if fact.value == request_user_id:
                return fact.subject_entity_id
        if not create:
            return None
        person = self._store.upsert_entity(
            Entity(
                id="",
                entity_type="person",
                namespace_id=self._ns,
                aliases=["self", "我"],
            )
        )
        self._store.upsert_item(
            KnowledgeItem(
                subject_entity_id=person.id,
                predicate="account.user_id",
                value=request_user_id,
                value_type="string",
                sensitivity="private",
                namespace_id=self._ns,
                owner_user_id=request_user_id,
            )
        )
        return person.id

    def resolve(
        self,
        hint: str,
        *,
        request_user_id: str,
        create: bool = False,
    ) -> str | None:
        """Map a unique existing hint to an entity id; only self may be created."""
        text = (hint or "").strip()
        low = text.lower()
        if not text or low in _SELF_ALIASES:
            return self.resolve_self(request_user_id, create=create)
        if ":" in text and self._store.get_entity(text):  # an entity id was passed
            return text
        matches = self._matches(low)
        return matches[0].id if len(matches) == 1 else None

    def _matches(self, low: str) -> list[Entity]:
        matches: list[Entity] = []
        for entity in self._store.search_entities(namespace_id=self._ns, limit=500):
            names = [
                entity.canonical_name.lower(),
                *(a.lower() for a in entity.aliases),
            ]
            if low in names:
                matches.append(entity)
        return matches
