"""Entity resolution + cold-start auto-create for the write path.

Entities are household-scoped shared nodes. Resolution matches an LLM-supplied
hint ("self" / "home" / "dad" / an existing alias or id) to an entity, creating
one on first mention. ``self`` is a keyword, never a stored id: it always
resolves to the person whose ``account.user_id`` is the current request user.
"""

from __future__ import annotations

from nanobot.knowledge.models import DEFAULT_NAMESPACE, Entity, KnowledgeItem
from nanobot.knowledge.store import KnowledgeStore

# Keywords that mean "the current request user".
_SELF_ALIASES = {"self", "me", "i", "my", "myself", "我", "我的", "本人"}
# Well-known place aliases for the household home.
_HOME_ALIASES = {"home", "家", "我家", "家里"}


class EntityResolver:
    """Resolve subject/object hints to entity ids, creating entities on demand."""

    def __init__(self, store: KnowledgeStore, *, namespace: str = DEFAULT_NAMESPACE) -> None:
        self._store = store
        self._ns = namespace  # entities live in the household namespace

    def resolve_self(self, request_user_id: str, *, create: bool = True) -> str | None:
        """The person for the current request user.

        Created (with its account.user_id) if new — unless ``create=False`` (reads),
        in which case a missing self returns None.
        """
        for fact in self._store.search_items(
            predicates=["account.user_id"], include_sensitive=True, namespace_ids=[self._ns]
        ):
            if fact.value == request_user_id:
                return fact.subject_entity_id
        if not create:
            return None
        person = self._store.upsert_entity(
            Entity(id="", entity_type="person", namespace_id=self._ns, aliases=["self", "我"])
        )
        self._store.upsert_item(
            KnowledgeItem(
                subject_entity_id=person.id, predicate="account.user_id",
                value=request_user_id, value_type="string", sensitivity="private",
                namespace_id=self._ns, owner_user_id=request_user_id,
            )
        )
        return person.id

    def resolve(
        self,
        hint: str,
        *,
        request_user_id: str,
        expected_type: str | None = None,
        create: bool = True,
    ) -> str | None:
        """Map a hint to an entity id. Returns None only when create=False and no match."""
        text = (hint or "").strip()
        low = text.lower()
        if not text or low in _SELF_ALIASES:
            return self.resolve_self(request_user_id, create=create)
        if ":" in text and self._store.get_entity(text):  # an entity id was passed
            return text
        match = self._match(low, expected_type)
        if match is None and expected_type is not None:
            # Fall back to any type: surface an existing wrong-type entity so the
            # caller's subject/object type check can reject it, instead of
            # silently creating a duplicate of the expected type.
            match = self._match(low, None)
        if match is not None:
            return match.id
        if not create:
            return None
        return self._create(text, low, expected_type, request_user_id)

    def _match(self, low: str, expected_type: str | None) -> Entity | None:
        for entity in self._store.search_entities(
            entity_type=expected_type, namespace_id=self._ns, limit=500
        ):
            names = [entity.canonical_name.lower(), *(a.lower() for a in entity.aliases)]
            if low in names:
                return entity
        return None

    def _create(
        self, text: str, low: str, expected_type: str | None, request_user_id: str
    ) -> str | None:
        if low in _HOME_ALIASES and expected_type not in (None, "place"):
            return None
        entity_type = expected_type or ("place" if low in _HOME_ALIASES else "person")
        canonical, aliases = text, [text]
        if entity_type == "place" and low in _HOME_ALIASES:
            canonical, aliases = "Home", ["home", "家", "我家"]
        entity = self._store.upsert_entity(
            Entity(
                id="", entity_type=entity_type,
                canonical_name=canonical if entity_type != "place" else canonical,
                aliases=aliases, namespace_id=self._ns, owner_user_id=request_user_id,
            )
        )
        return entity.id
