"""Tests for the knowledge store substrate: entities, facts, supersede,
slot-key cardinality, sensitivity filtering, and predicate resolution."""

from __future__ import annotations

import pytest

from nanobot.knowledge.models import Entity, EntityTypeRecord, KnowledgeItem
from nanobot.knowledge.predicates import derive_slot_key, resolve_predicate
from nanobot.knowledge.store import KnowledgeStore


@pytest.fixture
def store(tmp_path):
    s = KnowledgeStore(tmp_path / "knowledge.db")
    yield s
    s.close()


def _item(subject, predicate, value=None, **kw):
    return KnowledgeItem(
        subject_entity_id=subject, predicate=predicate, value=value, **kw
    )


def _entity_type_for_id(entity_id: str) -> str:
    entity_type = entity_id.split(":", 1)[0]
    return (
        entity_type
        if entity_type
        in {
            "person",
            "animal",
            "place",
            "organization",
            "vehicle",
            "custom",
        }
        else "custom"
    )


def _ensure_entities(store: KnowledgeStore, *entity_ids: str | None) -> None:
    for entity_id in entity_ids:
        if entity_id and store.get_entity(entity_id) is None:
            store.upsert_entity(
                Entity(id=entity_id, entity_type=_entity_type_for_id(entity_id))
            )


def _upsert_item(store: KnowledgeStore, subject, predicate, value=None, **kw):
    fact = _item(subject, predicate, value, **kw)
    _ensure_entities(store, fact.subject_entity_id, fact.object_entity_id)
    return store.upsert_item(fact)


def _table_names(store: KnowledgeStore) -> set[str]:
    rows = store._conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table'"
    ).fetchall()
    return {row["name"] for row in rows}


def _table_columns(store: KnowledgeStore, table: str) -> set[str]:
    rows = store._conn.execute(f"PRAGMA table_info({table})").fetchall()
    return {row["name"] for row in rows}


# --- entities ---------------------------------------------------------------


def test_upsert_generates_id_and_get_roundtrips(store):
    e = store.upsert_entity(
        Entity(
            id="", entity_type="place", canonical_name="Home", aliases=["home", "家"]
        )
    )
    assert e.id.isdigit()
    assert len(e.id) == 18
    assert e.entity_type == "place"
    got = store.get_entity(e.id)
    assert got.canonical_name == "Home"
    assert "家" in got.aliases
    assert got.description == "Home, place."
    assert got.metadata["description_source"] == "auto"


def test_entity_schema_omits_deferred_note_fields(store):
    columns = _table_columns(store, "knowledge_entities")
    assert "notes_json" not in columns
    assert "narrative_links_json" not in columns


def test_relation_writes_refresh_auto_descriptions(store):
    _upsert_item(
        store,
        "person:parent",
        "family.child",
        value_type="entity_ref",
        object_entity_id="person:child",
    )

    parent = store.get_entity("person:parent")
    child = store.get_entity("person:child")
    assert parent.description == "person:parent, family parent."
    assert child.description == "person:child, family child."


def test_provided_description_is_preserved(store):
    first = store.upsert_entity(
        Entity(
            id="person:p1",
            entity_type="person",
            canonical_name="Example Person",
            description="Manually provided description.",
        )
    )
    assert first.description == "Manually provided description."
    assert first.metadata["description_source"] == "provided"

    store.upsert_entity(
        Entity(
            id="person:p1",
            entity_type="person",
            canonical_name="Example Person",
            aliases=["Example"],
        )
    )
    updated = store.get_entity("person:p1")
    assert updated.description == "Manually provided description."
    assert updated.metadata["description_source"] == "provided"


def test_search_entities_by_type_and_alias(store):
    store.upsert_entity(
        Entity(id="", entity_type="place", canonical_name="Home", aliases=["家"])
    )
    store.upsert_entity(
        Entity(id="", entity_type="person", canonical_name="Example Friend")
    )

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


def test_store_uses_entity_properties_and_relations_tables(store):
    _upsert_item(store, "place:home", "address.city", "Example City")
    _upsert_item(
        store,
        "person:p1",
        "family.child",
        value_type="entity_ref",
        object_entity_id="person:c1",
    )

    tables = _table_names(store)
    assert "knowledge_facts" not in tables
    assert "knowledge_relations" in tables
    assert "knowledge_entity_id_aliases" in tables

    home = store.get_entity("place:home")
    assert home is not None
    assert home.properties["address.city"]["value"] == "Example City"
    relation_count = store._conn.execute(
        "SELECT COUNT(*) AS count FROM knowledge_relations"
    ).fetchone()["count"]
    assert relation_count == 1


# --- facts: single-valued + supersede ---------------------------------------


def test_upsert_item_and_get(store):
    f = _upsert_item(
        store, "place:home", "address.city", "Example City", value_type="address"
    )
    assert f.id and f.slot_key == "address.city" and f.status == "active"
    got = store.get_item(subject_entity_id="place:home", predicate="address.city")
    assert got.value == "Example City"


def test_upsert_item_requires_existing_subject_entity(store):
    with pytest.raises(ValueError, match="subject_entity_id"):
        store.upsert_item(_item("Baby Example", "profile.nickname", "Baby Example"))


def test_upsert_item_requires_existing_object_entity(store):
    _ensure_entities(store, "person:p1")
    with pytest.raises(ValueError, match="object_entity_id"):
        store.upsert_item(
            _item(
                "person:p1",
                "family.child",
                value_type="entity_ref",
                object_entity_id="Baby Example",
            )
        )


def test_update_supersedes_prior_active(store):
    f1 = _upsert_item(store, "place:home", "address.city", "Example City")
    f2 = _upsert_item(store, "place:home", "address.city", "Previous Example City")

    assert f2.supersedes_item_id == f1.id
    assert (
        store.get_item(subject_entity_id="place:home", predicate="address.city").value
        == "Previous Example City"
    )

    hist = store.history(subject_entity_id="place:home", predicate="address.city")
    assert [h.value for h in hist] == ["Previous Example City", "Example City"]
    assert sum(1 for h in hist if h.status == "active") == 1  # at most one active

    changes = store.list_changes(
        target_type="entity_property",
        target_id=f2.subject_entity_id,
    )
    assert len(changes) == 2
    assert changes[0].operation == "set"
    assert changes[0].before["value"] == "Example City"
    assert changes[0].after["value"] == "Previous Example City"


def test_idempotent_write_is_noop(store):
    f1 = _upsert_item(store, "place:home", "address.city", "Example City")
    f2 = _upsert_item(store, "place:home", "address.city", "Example City")
    assert f2.id == f1.id
    assert (
        len(store.history(subject_entity_id="place:home", predicate="address.city"))
        == 1
    )


# --- facts: cardinality -----------------------------------------------------


def test_multi_edge_facts_coexist(store):
    c1 = _upsert_item(
        store,
        "person:p1",
        "family.child",
        value_type="entity_ref",
        object_entity_id="person:c1",
    )
    c2 = _upsert_item(
        store,
        "person:p1",
        "family.child",
        value_type="entity_ref",
        object_entity_id="person:c2",
    )
    assert c1.slot_key == "family.child:person:c1"
    assert c2.slot_key == "family.child:person:c2"

    facts = store.search_items(
        subject_entity_id="person:p1", predicates=["family.child"]
    )
    assert {f.object_entity_id for f in facts} == {"person:c1", "person:c2"}


def test_multi_literal_facts_coexist(store):
    n1 = _upsert_item(store, "person:p1", "profile.nickname", "Baby Example")
    n2 = _upsert_item(store, "person:p1", "profile.nickname", "Baby Ex")

    assert n1.slot_key == "profile.nickname:baby example"
    assert n2.slot_key == "profile.nickname:baby ex"

    facts = store.search_items(
        subject_entity_id="person:p1", predicates=["profile.nickname"]
    )
    assert {f.value for f in facts} == {"Baby Example", "Baby Ex"}


def test_single_edge_supersedes(store):
    a = _upsert_item(
        store,
        "person:mom",
        "work.place",
        value_type="entity_ref",
        object_entity_id="place:w1",
    )
    b = _upsert_item(
        store,
        "person:mom",
        "work.place",
        value_type="entity_ref",
        object_entity_id="place:w2",
    )
    assert b.supersedes_item_id == a.id
    facts = store.search_items(
        subject_entity_id="person:mom", predicates=["work.place"]
    )
    assert len(facts) == 1 and facts[0].object_entity_id == "place:w2"


# --- delete + sensitivity ---------------------------------------------------


def test_delete_frees_slot(store):
    f = _upsert_item(store, "place:home", "address.city", "Example City")
    store.delete_item(f.id)
    assert (
        store.get_item(subject_entity_id="place:home", predicate="address.city") is None
    )
    changes = store.list_changes(
        target_type="entity_property",
        target_id=f.subject_entity_id,
    )
    assert changes[0].operation == "delete"
    assert changes[0].before["status"] == "active"
    assert changes[0].after["status"] == "deleted"
    # slot is free again
    f2 = _upsert_item(store, "place:home", "address.city", "Previous Example City")
    assert f2.value == "Previous Example City"


def test_hard_delete_item_removes_history_row(store):
    f = _upsert_item(store, "place:home", "address.city", "Example City")

    assert store.hard_delete_item(f.id) is True

    assert (
        store.get_item(subject_entity_id="place:home", predicate="address.city") is None
    )
    assert store.history(subject_entity_id="place:home", predicate="address.city") == []
    assert store.hard_delete_item(f.id) is False


def test_hard_delete_entity_removes_attached_items(store):
    home = store.upsert_entity(
        Entity(id="", entity_type="place", canonical_name="Home")
    )
    child = store.upsert_entity(
        Entity(id="", entity_type="person", canonical_name="Baby Example")
    )
    other = store.upsert_entity(
        Entity(id="", entity_type="person", canonical_name="Example Friend")
    )
    outgoing = store.upsert_item(_item(home.id, "address.city", "Example City"))
    incoming = store.upsert_item(
        _item(
            other.id,
            "family.child",
            value_type="entity_ref",
            object_entity_id=child.id,
        )
    )
    untouched = store.upsert_item(_item(other.id, "profile.name", "Example Friend"))
    store.upsert_item(_item(child.id, "profile.name", "Baby Example"))

    home_counts = store.hard_delete_entity(home.id)
    child_counts = store.hard_delete_entity(child.id)

    assert home_counts == {"entities": 1, "properties": 1, "relations": 0}
    assert child_counts == {"entities": 1, "properties": 1, "relations": 1}
    assert store.get_entity(home.id) is None
    assert store.get_entity(child.id) is None
    assert {f.id for f in store.search_items(include_sensitive=True)} == {untouched.id}
    assert outgoing.id not in {f.id for f in store.search_items(include_sensitive=True)}
    assert incoming.id not in {f.id for f in store.search_items(include_sensitive=True)}
    assert store.get_entity(other.id) is not None


def test_search_excludes_sensitive_by_default(store):
    _upsert_item(
        store, "place:home", "address.city", "Example City", sensitivity="normal"
    )
    _upsert_item(
        store, "place:home", "address.street", "1 Main St", sensitivity="private"
    )

    public = store.search_items(subject_entity_id="place:home")
    assert {f.predicate for f in public} == {"address.city"}
    full = store.search_items(subject_entity_id="place:home", include_sensitive=True)
    assert {f.predicate for f in full} == {"address.city", "address.street"}


def test_search_items_defaults_to_namespace_visibility_not_owner(store):
    _upsert_item(
        store,
        "person:p1",
        "account.user_id",
        "user_a",
        sensitivity="private",
        owner_user_id="user_a",
    )

    facts = store.search_items(
        predicates=["account.user_id"],
        namespace_ids=["household:default"],
        include_sensitive=True,
    )
    assert [(f.subject_entity_id, f.value, f.owner_user_id) for f in facts] == [
        ("person:p1", "user_a", "user_a")
    ]
    assert not store.search_items(
        predicates=["account.user_id"],
        namespace_ids=["household:default"],
        include_sensitive=True,
        owner_user_id="user_b",
    )


def test_list_value_roundtrips(store):
    _upsert_item(
        store,
        "person:p1",
        "favorite_grocery_stores",
        ["Trader Joe's", "Costco"],
        value_type="json",
    )
    got = store.get_item(
        subject_entity_id="person:p1", predicate="favorite_grocery_stores"
    )
    assert got.value == ["Trader Joe's", "Costco"]


# --- predicate resolution ---------------------------------------------------


def test_resolve_predicate_curated_alias_and_learned():
    assert resolve_predicate("address.city")[0] == "address.city"

    pred, spec = resolve_predicate("temperature unit")
    assert pred == "preferences.temperature_unit" and spec is not None

    pred, spec = resolve_predicate("Favorite Grocery")  # not curated
    assert spec is None and pred == "favorite_grocery"


def test_store_seeds_curated_predicates_and_resolves_alias(store):
    records = store.list_predicates(include_learned=False, limit=100)
    by_predicate = {record.predicate: record for record in records}

    assert "address.city" in by_predicate
    pediatrician = by_predicate["healthcare.pediatrician"]
    assert pediatrician.value_type == "entity_ref"
    assert pediatrician.default_sensitivity == "private"
    assert "pediatrician" in pediatrician.description
    assert "儿医" in pediatrician.aliases
    dentist = by_predicate["healthcare.dentist"]
    assert dentist.value_type == "entity_ref"
    assert dentist.default_sensitivity == "private"
    assert "牙医" in dentist.aliases
    assert "relationship.person" not in by_predicate
    assert by_predicate["family.child"].inverse_predicate == "family.parent"
    assert by_predicate["family.child"].auto_inverse is True
    assert by_predicate["family.parent"].inverse_predicate == "family.child"
    assert by_predicate["family.parent"].auto_inverse is True
    assert by_predicate["family.spouse"].inverse_predicate == "family.spouse"
    assert by_predicate["family.spouse"].auto_inverse is True
    assert "relationship.friend" in by_predicate
    assert by_predicate["relationship.friend"].inverse_predicate is None
    assert by_predicate["relationship.friend"].auto_inverse is False
    assert "relationship.coworker" in by_predicate
    assert "relationship.neighbor" in by_predicate
    phone = by_predicate["contact.phone"]
    assert phone.value_type == "phone"
    assert phone.default_sensitivity == "private"
    assert "电话" in phone.aliases
    email = by_predicate["contact.email"]
    assert email.value_type == "email"
    assert email.default_sensitivity == "private"
    assert "邮箱" in email.aliases
    assert by_predicate["address.country"].value_type == "address"
    assert by_predicate["contact.website"].value_type == "url"
    assert by_predicate["contact.emergency_contact"].value_type == "entity_ref"
    assert by_predicate["work.title"].value_type == "string"
    assert by_predicate["healthcare.primary_care_doctor"].value_type == "entity_ref"
    assert "pharmacy" in by_predicate["healthcare.pharmacy"].description
    assert by_predicate["preferences.language"].value_type == "string"
    assert by_predicate["preferences.distance_unit"].values == ["miles", "kilometers"]
    assert by_predicate["preferences.weight_unit"].values == ["pounds", "kilograms"]
    assert {
        "vehicle.make",
        "vehicle.model",
        "vehicle.model_year",
        "vehicle.color",
        "vehicle.odometer",
        "vehicle.odometer_unit",
        "vehicle.license_plate",
        "vehicle.vin",
    } <= by_predicate.keys()
    assert by_predicate["vehicle.model_year"].value_type == "number"
    assert by_predicate["vehicle.odometer"].value_type == "number"
    assert by_predicate["vehicle.odometer_unit"].values == ["miles", "kilometers"]
    assert by_predicate["vehicle.license_plate"].default_sensitivity == "private"
    assert by_predicate["vehicle.vin"].default_sensitivity == "private"

    predicate, spec = store.resolve_predicate("儿医")
    assert predicate == "healthcare.pediatrician"
    assert spec is not None
    assert spec.value_type == "entity_ref"

    predicate, spec = store.resolve_predicate("牙医")
    assert predicate == "healthcare.dentist"
    assert spec is not None
    assert spec.value_type == "entity_ref"

    predicate, spec = store.resolve_predicate("朋友")
    assert predicate == "relationship.friend"
    assert spec is not None
    assert spec.value_type == "entity_ref"

    predicate, spec = store.resolve_predicate("colleague")
    assert predicate == "relationship.coworker"
    assert spec is not None
    assert spec.value_type == "entity_ref"

    predicate, spec = store.resolve_predicate("邻居")
    assert predicate == "relationship.neighbor"
    assert spec is not None
    assert spec.value_type == "entity_ref"

    predicate, spec = store.resolve_predicate("电话")
    assert predicate == "contact.phone"
    assert spec is not None
    assert spec.value_type == "phone"

    predicate, spec = store.resolve_predicate("email")
    assert predicate == "contact.email"
    assert spec is not None
    assert spec.value_type == "email"

    predicate, spec = store.resolve_predicate("website")
    assert predicate == "contact.website"
    assert spec is not None
    assert spec.value_type == "url"

    predicate, spec = store.resolve_predicate("emergency contact")
    assert predicate == "contact.emergency_contact"
    assert spec is not None
    assert spec.value_type == "entity_ref"

    predicate, spec = store.resolve_predicate("job title")
    assert predicate == "work.title"
    assert spec is not None
    assert spec.value_type == "string"

    predicate, spec = store.resolve_predicate("pcp")
    assert predicate == "healthcare.primary_care_doctor"
    assert spec is not None
    assert spec.value_type == "entity_ref"

    predicate, spec = store.resolve_predicate("药店")
    assert predicate == "healthcare.pharmacy"
    assert spec is not None
    assert spec.value_type == "entity_ref"

    predicate, spec = store.resolve_predicate("距离单位")
    assert predicate == "preferences.distance_unit"
    assert spec is not None
    assert spec.values == ("miles", "kilometers")

    predicate, spec = store.resolve_predicate("行驶里程")
    assert predicate == "vehicle.odometer"
    assert spec is not None
    assert spec.value_type == "number"

    predicate, spec = store.resolve_predicate("车架号")
    assert predicate == "vehicle.vin"
    assert spec is not None
    assert spec.sensitivity == "private"


def test_store_seeds_curated_entity_types_and_resolves_aliases(store):
    records = store.list_entity_types(include_learned=False)

    assert {record.entity_type for record in records} == {
        "person",
        "animal",
        "place",
        "organization",
        "vehicle",
    }
    assert store.resolve_entity_type("pet").entity_type == "animal"
    assert store.resolve_entity_type("car").entity_type == "vehicle"
    assert store.resolve_entity_type("custom") is None


def test_store_reuses_learned_entity_type_definition_without_overwrite(store):
    original = store.register_entity_type(
        EntityTypeRecord(
            entity_type="appliance",
            namespace_id="household:default",
            tier="learned",
            owner_user_id="user_a",
            description="A household appliance.",
            aliases=["device"],
        )
    )
    reused = store.register_entity_type(
        EntityTypeRecord(
            entity_type="appliance",
            namespace_id="household:default",
            tier="learned",
            owner_user_id="user_b",
            description="A conflicting replacement.",
            aliases=["machine"],
        )
    )

    assert reused == original
    assert reused.description == "A household appliance."
    assert reused.aliases == ["device"]
    assert store.resolve_entity_type("device").entity_type == "appliance"
    assert store.resolve_entity_type("machine") is None


def test_store_rejects_entity_type_alias_collisions(store):
    store.register_entity_type(
        EntityTypeRecord(
            entity_type="appliance",
            tier="learned",
            description="A household appliance.",
            aliases=["device"],
        )
    )

    with pytest.raises(ValueError, match="conflicts"):
        store.register_entity_type(
            EntityTypeRecord(
                entity_type="device",
                tier="learned",
                description="A generic device.",
            )
        )


def test_store_archives_learned_but_not_curated_entity_types(store):
    store.register_entity_type(
        EntityTypeRecord(
            entity_type="appliance",
            tier="learned",
            description="A household appliance.",
        )
    )

    assert store.archive_entity_type("appliance") is True
    assert store.resolve_entity_type("appliance") is None
    assert store.get_entity_type_record("appliance").status == "archived"
    with pytest.raises(ValueError, match="curated"):
        store.archive_entity_type("vehicle")


def test_store_registers_legacy_custom_as_deprecated_on_reopen(tmp_path):
    db_path = tmp_path / "legacy-custom.db"
    store = KnowledgeStore(db_path)
    store.upsert_entity(
        Entity(id="custom:legacy", entity_type="custom", canonical_name="Legacy")
    )
    store.close()

    reopened = KnowledgeStore(db_path)
    try:
        legacy = reopened.get_entity_type_record("custom")
        assert legacy is not None
        assert legacy.status == "deprecated"
        assert reopened.resolve_entity_type("custom") is None
        assert reopened.get_entity("custom:legacy") is not None
    finally:
        reopened.close()


def test_curated_alias_wins_over_legacy_learned_predicate(store):
    store.ensure_learned_predicate(
        "provider.dentist",
        owner_user_id="user_a",
        value_type="entity_ref",
        default_sensitivity="private",
    )

    predicate, spec = store.resolve_predicate("provider.dentist")

    assert predicate == "healthcare.dentist"
    assert spec is not None
    assert spec.value_type == "entity_ref"


def test_store_registers_learned_predicate(store):
    record = store.ensure_learned_predicate(
        "favorite grocery",
        owner_user_id="user_a",
        default_sensitivity="normal",
    )

    assert record.predicate == "favorite_grocery"
    assert record.tier == "learned"
    assert record.owner_user_id == "user_a"

    predicate, spec = store.resolve_predicate("favorite grocery")
    assert predicate == "favorite_grocery"
    assert spec is not None
    assert spec.value_type == "string"


def test_derive_slot_key_by_cardinality():
    assert derive_slot_key("address.city", None) == "address.city"  # single_property
    assert derive_slot_key("work.place", "place:w1") == "work.place"  # single_edge
    assert (
        derive_slot_key("family.child", "person:c1") == "family.child:person:c1"
    )  # multi_edge
    assert (
        derive_slot_key("profile.nickname", None, "Baby Example")
        == "profile.nickname:baby example"
    )
