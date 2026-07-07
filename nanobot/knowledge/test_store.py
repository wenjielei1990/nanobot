"""Tests for the knowledge store substrate: entities, facts, supersede,
slot-key cardinality, sensitivity filtering, and predicate resolution."""

from __future__ import annotations

import pytest

from nanobot.knowledge.models import Entity, Fact
from nanobot.knowledge.predicates import derive_slot_key, resolve_predicate
from nanobot.knowledge.store import KnowledgeStore


@pytest.fixture
def store(tmp_path):
    s = KnowledgeStore(tmp_path / "knowledge.db")
    yield s
    s.close()


def _fact(subject, predicate, value=None, **kw):
    return Fact(subject_entity_id=subject, predicate=predicate, value=value, **kw)


def _entity_type_for_id(entity_id: str) -> str:
    entity_type = entity_id.split(":", 1)[0]
    return entity_type if entity_type in {"person", "place", "organization", "custom"} else "custom"


def _ensure_entities(store: KnowledgeStore, *entity_ids: str | None) -> None:
    for entity_id in entity_ids:
        if entity_id and store.get_entity(entity_id) is None:
            store.upsert_entity(Entity(id=entity_id, entity_type=_entity_type_for_id(entity_id)))


def _upsert_fact(store: KnowledgeStore, subject, predicate, value=None, **kw):
    fact = _fact(subject, predicate, value, **kw)
    _ensure_entities(store, fact.subject_entity_id, fact.object_entity_id)
    return store.upsert_fact(fact)


# --- entities ---------------------------------------------------------------


def test_upsert_generates_id_and_get_roundtrips(store):
    e = store.upsert_entity(
        Entity(id="", entity_type="place", canonical_name="Home", aliases=["home", "家"])
    )
    assert e.id.startswith("place:")
    got = store.get_entity(e.id)
    assert got.canonical_name == "Home"
    assert "家" in got.aliases


def test_search_entities_by_type_and_alias(store):
    store.upsert_entity(Entity(id="", entity_type="place", canonical_name="Home", aliases=["家"]))
    store.upsert_entity(Entity(id="", entity_type="person", canonical_name="Example Friend"))

    assert len(store.search_entities(entity_type="place")) == 1
    by_alias = store.search_entities(text="家")
    assert by_alias and by_alias[0].canonical_name == "Home"


def test_search_entities_defaults_to_namespace_visibility_not_owner(store):
    store.upsert_entity(
        Entity(
            id="person:p1",
            entity_type="person",
            canonical_name="Example Parent",
            owner_user_id="user_a",
        )
    )

    assert store.search_entities(text="Example Parent")
    assert store.search_entities(text="Example Parent", owner_user_id="user_a")
    assert not store.search_entities(text="Example Parent", owner_user_id="user_b")


# --- facts: single-valued + supersede ---------------------------------------


def test_upsert_fact_and_get(store):
    f = _upsert_fact(store, "place:home", "address.city", "Example City", value_type="address")
    assert f.id and f.slot_key == "address.city" and f.status == "active"
    got = store.get_fact(subject_entity_id="place:home", predicate="address.city")
    assert got.value == "Example City"


def test_upsert_fact_requires_existing_subject_entity(store):
    with pytest.raises(ValueError, match="subject_entity_id"):
        store.upsert_fact(_fact("Baby Example", "profile.nickname", "Baby Example"))


def test_upsert_fact_requires_existing_object_entity(store):
    _ensure_entities(store, "person:p1")
    with pytest.raises(ValueError, match="object_entity_id"):
        store.upsert_fact(
            _fact("person:p1", "family.child", value_type="entity_ref", object_entity_id="Baby Example")
        )


def test_update_supersedes_prior_active(store):
    f1 = _upsert_fact(store, "place:home", "address.city", "Example City")
    f2 = _upsert_fact(store, "place:home", "address.city", "Previous Example City")

    assert f2.supersedes_fact_id == f1.id
    assert store.get_fact(subject_entity_id="place:home", predicate="address.city").value == "Previous Example City"

    hist = store.history(subject_entity_id="place:home", predicate="address.city")
    assert [h.value for h in hist] == ["Previous Example City", "Example City"]
    assert sum(1 for h in hist if h.status == "active") == 1  # at most one active


def test_idempotent_write_is_noop(store):
    f1 = _upsert_fact(store, "place:home", "address.city", "Example City")
    f2 = _upsert_fact(store, "place:home", "address.city", "Example City")
    assert f2.id == f1.id
    assert len(store.history(subject_entity_id="place:home", predicate="address.city")) == 1


# --- facts: cardinality -----------------------------------------------------


def test_multi_edge_facts_coexist(store):
    c1 = _upsert_fact(
        store, "person:p1", "family.child", value_type="entity_ref", object_entity_id="person:c1"
    )
    c2 = _upsert_fact(
        store, "person:p1", "family.child", value_type="entity_ref", object_entity_id="person:c2"
    )
    assert c1.slot_key == "family.child:person:c1"
    assert c2.slot_key == "family.child:person:c2"

    facts = store.search_facts(subject_entity_id="person:p1", predicates=["family.child"])
    assert {f.object_entity_id for f in facts} == {"person:c1", "person:c2"}


def test_multi_literal_facts_coexist(store):
    n1 = _upsert_fact(store, "person:p1", "profile.nickname", "Baby Example")
    n2 = _upsert_fact(store, "person:p1", "profile.nickname", "Baby Ex")

    assert n1.slot_key == "profile.nickname:baby example"
    assert n2.slot_key == "profile.nickname:baby ex"

    facts = store.search_facts(subject_entity_id="person:p1", predicates=["profile.nickname"])
    assert {f.value for f in facts} == {"Baby Example", "Baby Ex"}


def test_single_edge_supersedes(store):
    a = _upsert_fact(
        store, "person:mom", "work.place", value_type="entity_ref", object_entity_id="place:w1"
    )
    b = _upsert_fact(
        store, "person:mom", "work.place", value_type="entity_ref", object_entity_id="place:w2"
    )
    assert b.supersedes_fact_id == a.id
    facts = store.search_facts(subject_entity_id="person:mom", predicates=["work.place"])
    assert len(facts) == 1 and facts[0].object_entity_id == "place:w2"


# --- delete + sensitivity ---------------------------------------------------


def test_delete_frees_slot(store):
    f = _upsert_fact(store, "place:home", "address.city", "Example City")
    store.delete_fact(f.id)
    assert store.get_fact(subject_entity_id="place:home", predicate="address.city") is None
    # slot is free again
    f2 = _upsert_fact(store, "place:home", "address.city", "Previous Example City")
    assert f2.value == "Previous Example City"


def test_store_migrates_legacy_baby_dob_to_profile_birth_date(tmp_path):
    store = KnowledgeStore(tmp_path / "knowledge.db")
    legacy = _upsert_fact(
        store,
        "person:baby",
        "baby.dob",
        "2026-09-18",
        sensitivity="normal",
        value_type="string",
    )
    store.close()

    store = KnowledgeStore(tmp_path / "knowledge.db")
    try:
        migrated = store.get_fact(
            subject_entity_id="person:baby",
            predicate="profile.birth_date",
        )
        assert migrated is not None
        assert migrated.id == legacy.id
        assert migrated.slot_key == "profile.birth_date"
        assert migrated.value == "2026-09-18"
        assert migrated.value_type == "date"
        assert migrated.sensitivity == "private"
        assert store.get_fact(subject_entity_id="person:baby", predicate="baby.dob") is None
    finally:
        store.close()


def test_hard_delete_fact_removes_history_row(store):
    f = _upsert_fact(store, "place:home", "address.city", "Example City")

    assert store.hard_delete_fact(f.id) is True

    assert store.get_fact(subject_entity_id="place:home", predicate="address.city") is None
    assert store.history(subject_entity_id="place:home", predicate="address.city") == []
    assert store.hard_delete_fact(f.id) is False


def test_hard_delete_entity_removes_attached_facts(store):
    home = store.upsert_entity(Entity(id="", entity_type="place", canonical_name="Home"))
    child = store.upsert_entity(Entity(id="", entity_type="person", canonical_name="Baby Example"))
    other = store.upsert_entity(Entity(id="", entity_type="person", canonical_name="Example Friend"))
    outgoing = store.upsert_fact(_fact(home.id, "address.city", "Example City"))
    incoming = store.upsert_fact(
        _fact(
            other.id,
            "family.child",
            value_type="entity_ref",
            object_entity_id=child.id,
        )
    )
    untouched = store.upsert_fact(_fact(other.id, "profile.name", "Example Friend"))
    store.upsert_fact(_fact(child.id, "profile.name", "Baby Example"))

    home_counts = store.hard_delete_entity(home.id)
    child_counts = store.hard_delete_entity(child.id)

    assert home_counts == {"entities": 1, "facts": 1}
    assert child_counts == {"entities": 1, "facts": 2}
    assert store.get_entity(home.id) is None
    assert store.get_entity(child.id) is None
    assert {f.id for f in store.search_facts(include_sensitive=True)} == {untouched.id}
    assert outgoing.id not in {f.id for f in store.search_facts(include_sensitive=True)}
    assert incoming.id not in {f.id for f in store.search_facts(include_sensitive=True)}
    assert store.get_entity(other.id) is not None


def test_search_excludes_sensitive_by_default(store):
    _upsert_fact(store, "place:home", "address.city", "Example City", sensitivity="normal")
    _upsert_fact(store, "place:home", "address.street", "1 Main St", sensitivity="private")

    public = store.search_facts(subject_entity_id="place:home")
    assert {f.predicate for f in public} == {"address.city"}
    full = store.search_facts(subject_entity_id="place:home", include_sensitive=True)
    assert {f.predicate for f in full} == {"address.city", "address.street"}


def test_search_facts_defaults_to_namespace_visibility_not_owner(store):
    _upsert_fact(
        store,
        "person:p1",
        "account.user_id",
        "user_a",
        sensitivity="private",
        owner_user_id="user_a",
    )

    facts = store.search_facts(
        predicates=["account.user_id"],
        namespace_ids=["household:default"],
        include_sensitive=True,
    )
    assert [(f.subject_entity_id, f.value, f.owner_user_id) for f in facts] == [
        ("person:p1", "user_a", "user_a")
    ]
    assert not store.search_facts(
        predicates=["account.user_id"],
        namespace_ids=["household:default"],
        include_sensitive=True,
        owner_user_id="user_b",
    )


def test_list_value_roundtrips(store):
    _upsert_fact(
        store,
        "person:p1",
        "favorite_grocery_stores",
        ["Trader Joe's", "Costco"],
        value_type="json",
    )
    got = store.get_fact(subject_entity_id="person:p1", predicate="favorite_grocery_stores")
    assert got.value == ["Trader Joe's", "Costco"]


# --- predicate resolution ---------------------------------------------------


def test_resolve_predicate_curated_alias_and_learned():
    assert resolve_predicate("address.city")[0] == "address.city"

    pred, spec = resolve_predicate("temperature unit")
    assert pred == "preferences.temperature_unit" and spec is not None

    pred, spec = resolve_predicate("Favorite Grocery")  # not curated
    assert spec is None and pred == "favorite_grocery"


def test_derive_slot_key_by_cardinality():
    assert derive_slot_key("address.city", None) == "address.city"  # single_property
    assert derive_slot_key("work.place", "place:w1") == "work.place"  # single_edge
    assert derive_slot_key("family.child", "person:c1") == "family.child:person:c1"  # multi_edge
    assert derive_slot_key("profile.nickname", None, "Baby Example") == "profile.nickname:baby example"
