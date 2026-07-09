"""Tests for the write_item write path: resolve, normalize, policy, pending,
and the cold-start vertical slice (home address + temperature unit)."""

from __future__ import annotations

import pytest

from nanobot.knowledge.store import KnowledgeStore
from nanobot.knowledge.writer import KnowledgeWriter


@pytest.fixture
def writer(tmp_path):
    store = KnowledgeStore(tmp_path / "knowledge.db")
    yield KnowledgeWriter(store)
    store.close()


# --- vertical slice: home address + temperature unit ------------------------


def test_remember_home_address_creates_place_and_property(writer):
    res = writer.write_item(subject="home", key="address.city", value="Example City")
    assert res.status == "written"
    assert res.item.predicate == "address.city"
    assert res.item.value == "Example City"
    assert res.item.subject_entity_id.startswith("place:")
    assert res.item.namespace_id == "household:default"


def test_remember_temperature_unit_normalizes_and_scopes_personal(writer):
    # Chinese value normalizes; preference lands in the personal namespace.
    res = writer.write_item(subject="self", key="temperature unit", value="华氏")
    assert res.status == "written"
    assert res.item.predicate == "preferences.temperature_unit"
    assert res.item.value == "fahrenheit"
    assert res.item.subject_entity_id.startswith("person:")
    assert res.item.namespace_id == "personal:default"


def test_self_resolves_to_a_stable_person(writer):
    a = writer.write_item(subject="self", key="preferences.temperature_unit", value="c")
    b = writer.write_item(subject="me", key="profile.name", value="Example Parent")
    assert a.item.subject_entity_id == b.item.subject_entity_id  # same person


def test_self_resolves_to_a_stable_person_for_non_default_request_user(writer):
    a = writer.write_item(
        subject="self", key="profile.name", value="Example Friend", request_user_id="user_a"
    )
    b = writer.write_item(
        subject="me", key="profile.timezone", value="America/Los_Angeles",
        request_user_id="user_a",
    )
    assert a.item.subject_entity_id == b.item.subject_entity_id


def test_bad_enum_value_asks_for_clarification(writer):
    res = writer.write_item(subject="self", key="preferences.temperature_unit", value="kelvin")
    assert res.status == "needs_clarification"


def test_profile_gender_normalizes_chinese_baby_phrase(writer):
    res = writer.write_item(subject="Baby Example", key="profile.gender", value="男宝宝")
    assert res.status == "written"
    assert res.item.predicate == "profile.gender"
    assert res.item.value == "male"
    assert res.item.subject_entity_id.startswith("person:")


def test_profile_nickname_is_searchable_as_entity_alias(writer):
    writer.write_item(subject="Example Child Fullname", key="profile.name", value="Example Child Fullname")
    res = writer.write_item(
        subject="Example Child Fullname",
        key="profile.nickname",
        value="Baby Example",
    )

    assert res.status == "written"
    entity = writer._store.get_entity(res.item.subject_entity_id)
    assert entity.canonical_name == "Example Child Fullname"
    assert "Baby Example" in entity.aliases


def test_profile_birth_date_requires_full_year(writer):
    partial = writer.write_item(
        subject="Example Child Fullname",
        key="profile.birth_date",
        value="--06-03",
    )
    full = writer.write_item(
        subject="Example Child Fullname",
        key="profile.birth_date",
        value="2024/06/03",
    )

    assert partial.status == "needs_clarification"
    assert full.status == "written"
    assert full.item.value == "2024-06-03"
    assert full.item.sensitivity == "private"


def test_unknown_entity_compound_key_needs_clarification(writer):
    res = writer.write_item(subject="self", key="family.child.favorite_food", value="milk")

    assert res.status == "needs_clarification"
    assert "compound entity key" in res.message


# --- private vs secret writes -----------------------------------------------


def test_private_curated_write_writes_directly_but_remains_private(writer):
    res = writer.write_item(subject="home", key="address.street", value="1 Infinite Loop")

    assert res.status == "written"
    assert res.item.predicate == "address.street"
    assert res.item.sensitivity == "private"


def test_learned_key_with_phone_value_writes_directly_as_private(writer):
    res = writer.write_item(subject="self", key="mom contact", value="408-555-1234")

    assert res.status == "written"
    assert res.item.sensitivity == "private"


def test_learned_key_with_ssn_value_needs_confirmation_as_secret(writer):
    res = writer.write_item(subject="self", key="ssn", value="123-45-6789")

    assert res.status == "needs_confirmation"
    assert res.pending_id
    confirmed = writer.confirm_pending_item(res.pending_id)
    assert confirmed.status == "written"
    assert confirmed.item.sensitivity == "secret"


def test_learned_key_with_credit_card_value_needs_confirmation_as_secret(writer):
    res = writer.write_item(
        subject="self",
        key="credit card",
        value="4111 1111 1111 1111",
    )

    assert res.status == "needs_confirmation"
    assert res.pending_id


def test_contact_phone_alias_writes_directly_as_private(writer):
    res = writer.write_item(
        subject="Example Person",
        key="电话",
        value="408-555-1234",
    )

    assert res.status == "written"
    assert res.item.predicate == "contact.phone"
    assert res.item.value == "408-555-1234"
    assert res.item.sensitivity == "private"


def test_contact_email_alias_normalizes_and_writes_directly_as_private(writer):
    res = writer.write_item(
        subject="Example Person",
        key="email",
        value="ALEX@EXAMPLE.COM",
    )

    assert res.status == "written"
    assert res.item.predicate == "contact.email"
    assert res.item.value == "alex@example.com"
    assert res.item.sensitivity == "private"


def test_contact_website_normalizes_url(writer):
    res = writer.write_item(
        subject="Example Clinic",
        key="website",
        value="exampleclinic.test",
    )

    assert res.status == "written"
    assert res.item.predicate == "contact.website"
    assert res.item.value == "https://exampleclinic.test"
    assert res.item.sensitivity == "normal"


def test_invalid_email_needs_clarification(writer):
    res = writer.write_item(
        subject="Example Person",
        key="email",
        value="not-an-email",
    )

    assert res.status == "needs_clarification"
    assert res.predicate == "contact.email"


def test_learned_low_sensitivity_writes_directly(writer):
    res = writer.write_item(subject="self", key="favorite color", value="blue")
    assert res.status == "written"
    assert res.item.predicate == "favorite_color"
    assert res.item.sensitivity == "normal"
    learned = writer._store.get_predicate_record("favorite_color")
    assert learned is not None
    assert learned.tier == "learned"
    assert learned.value_type == "string"


def test_confirm_unknown_pending_is_noop(writer):
    assert writer.confirm_pending_item("nope").status == "noop"


# --- relation items ---------------------------------------------------------


def test_relation_item_resolves_object_entity(writer):
    writer.write_item(subject="home", key="address.city", value="Example City")
    res = writer.write_item(subject="dad", key="residence.place", value="home")
    assert res.status == "written"
    assert res.item.value is None  # edge: payload is the object, not a literal
    assert res.item.object_entity_id.startswith("place:")
    assert res.item.is_edge


def test_pediatrician_edge_resolves_doctor_person(writer):
    writer.write_item(subject="Baby Example", key="profile.name", value="Baby Example")

    res = writer.write_item(
        subject="Baby Example",
        key="healthcare.pediatrician",
        value="Dr. Jordan Example",
    )

    assert res.status == "written"
    assert res.item.predicate == "healthcare.pediatrician"
    assert res.item.value is None
    assert res.item.object_entity_id.startswith("person:")
    assert res.item.sensitivity == "private"
    doctor = writer._store.get_entity(res.item.object_entity_id)
    assert doctor and doctor.canonical_name == "Dr. Jordan Example"


def test_pediatrician_alias_resolves_to_curated_edge(writer):
    writer.write_item(subject="Baby Example", key="profile.name", value="Baby Example")

    res = writer.write_item(
        subject="Baby Example",
        key="儿医",
        value="Dr. Jordan Example",
    )

    assert res.status == "written"
    assert res.item.predicate == "healthcare.pediatrician"
    assert res.item.object_entity_id.startswith("person:")


def test_dentist_alias_resolves_to_curated_edge(writer):
    writer.write_item(subject="Example Person", key="profile.name", value="Example Person")

    res = writer.write_item(
        subject="Example Person",
        key="牙医",
        value="Dr. Dental Example",
    )

    assert res.status == "written"
    assert res.item.predicate == "healthcare.dentist"
    assert res.item.object_entity_id.startswith("person:")


def test_relationship_aliases_resolve_to_specific_edges(writer):
    cases = [
        ("朋友", "relationship.friend", "Example Friend"),
        ("colleague", "relationship.coworker", "Example Coworker"),
        ("邻居", "relationship.neighbor", "Example Neighbor"),
    ]

    for key, predicate, target in cases:
        res = writer.write_item(subject="self", key=key, value=target)
        assert res.status == "written"
        assert res.item.predicate == predicate
        assert res.item.value is None
        assert res.item.object_entity_id.startswith("person:")


def test_family_child_auto_writes_parent_inverse(writer):
    res = writer.write_item(subject="self", key="family.child", value="Baby Example")

    assert res.status == "written"
    inverse = writer._store.search_items(
        subject_entity_id=res.item.object_entity_id,
        predicates=["family.parent"],
        include_sensitive=True,
    )
    assert len(inverse) == 1
    assert inverse[0].object_entity_id == res.item.subject_entity_id
    assert inverse[0].metadata["auto_inverse_of"] == res.item.id


def test_family_parent_auto_writes_child_inverse(writer):
    res = writer.write_item(
        subject="Baby Example",
        key="family.parent",
        value="Example Parent",
    )

    assert res.status == "written"
    inverse = writer._store.search_items(
        subject_entity_id=res.item.object_entity_id,
        predicates=["family.child"],
        include_sensitive=True,
    )
    assert len(inverse) == 1
    assert inverse[0].object_entity_id == res.item.subject_entity_id


def test_family_spouse_auto_writes_symmetric_inverse(writer):
    res = writer.write_item(subject="self", key="family.spouse", value="Taylor Example")

    assert res.status == "written"
    inverse = writer._store.get_item(
        subject_entity_id=res.item.object_entity_id,
        predicate="family.spouse",
    )
    assert inverse is not None
    assert inverse.object_entity_id == res.item.subject_entity_id


def test_non_family_relationship_does_not_auto_write_inverse(writer):
    res = writer.write_item(subject="self", key="relationship.friend", value="Example Friend")

    assert res.status == "written"
    inverse = writer._store.search_items(
        subject_entity_id=res.item.object_entity_id,
        predicates=["relationship.friend"],
        include_sensitive=True,
    )
    assert not any(fact.object_entity_id == res.item.subject_entity_id for fact in inverse)


def test_emergency_contact_alias_resolves_private_edge(writer):
    res = writer.write_item(
        subject="self",
        key="emergency contact",
        value="Example Contact",
    )

    assert res.status == "written"
    assert res.item.predicate == "contact.emergency_contact"
    assert res.item.object_entity_id.startswith("person:")
    assert res.item.sensitivity == "private"


def test_primary_care_doctor_alias_resolves_private_edge(writer):
    res = writer.write_item(
        subject="self",
        key="pcp",
        value="Dr. Primary Example",
    )

    assert res.status == "written"
    assert res.item.predicate == "healthcare.primary_care_doctor"
    assert res.item.object_entity_id.startswith("person:")
    assert res.item.sensitivity == "private"


def test_pharmacy_alias_resolves_private_place_edge(writer):
    res = writer.write_item(
        subject="self",
        key="pharmacy",
        value="Example Pharmacy",
    )

    assert res.status == "written"
    assert res.item.predicate == "healthcare.pharmacy"
    assert res.item.object_entity_id.startswith("place:")
    assert res.item.sensitivity == "private"


def test_work_title_and_unit_preferences_normalize(writer):
    title = writer.write_item(subject="self", key="job title", value="Engineer")
    language = writer.write_item(subject="self", key="language", value="中文")
    distance = writer.write_item(subject="self", key="distance unit", value="km")
    weight = writer.write_item(subject="self", key="weight unit", value="lbs")

    assert title.status == "written"
    assert title.item.predicate == "work.title"
    assert language.status == "written"
    assert language.item.value == "mandarin"
    assert distance.status == "written"
    assert distance.item.value == "kilometers"
    assert weight.status == "written"
    assert weight.item.value == "pounds"


def test_subject_type_mismatch_asks_for_clarification(writer):
    res = writer.write_item(subject="self", key="address.city", value="Example City")
    assert res.status == "needs_clarification"
    assert "expects subject type" in res.message


def test_home_is_not_created_as_person_for_person_predicate(writer):
    res = writer.write_item(subject="home", key="preferences.temperature_unit", value="f")
    assert res.status == "needs_clarification"


def test_object_type_mismatch_asks_for_clarification(writer):
    res = writer.write_item(subject="dad", key="residence.place", value="self")
    assert res.status == "needs_clarification"
    assert "expects object type" in res.message


def test_update_supersedes_via_writer(writer):
    writer.write_item(subject="home", key="address.city", value="Example City")
    res = writer.write_item(subject="home", key="address.city", value="Previous Example City")
    assert res.status == "written"
    assert res.item.value == "Previous Example City"
    assert res.item.supersedes_item_id is not None


def test_misrouted_existing_subject_clarifies_without_duplicate(writer):
    # "dad" already exists as a person...
    writer.write_item(subject="dad", key="profile.name", value="Example Parent")
    # ...routing a place-only predicate to it must clarify, not create a junk place.
    res = writer.write_item(subject="dad", key="address.city", value="Example City")
    assert res.status == "needs_clarification"
    assert "expects subject type" in res.message

    named_dad = [
        e
        for e in writer._store.search_entities(limit=100)
        if "dad" in [a.lower() for a in e.aliases]
    ]
    assert len(named_dad) == 1 and named_dad[0].entity_type == "person"
