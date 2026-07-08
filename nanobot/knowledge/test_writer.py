"""Tests for the remember_fact write path: resolve, normalize, policy, pending,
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


def test_remember_home_address_creates_place_and_fact(writer):
    res = writer.remember_fact(subject="home", key="address.city", value="Example City")
    assert res.status == "written"
    assert res.fact.predicate == "address.city"
    assert res.fact.value == "Example City"
    assert res.fact.subject_entity_id.startswith("place:")
    assert res.fact.namespace_id == "household:default"


def test_remember_temperature_unit_normalizes_and_scopes_personal(writer):
    # Chinese value normalizes; preference lands in the personal namespace.
    res = writer.remember_fact(subject="self", key="temperature unit", value="华氏")
    assert res.status == "written"
    assert res.fact.predicate == "preferences.temperature_unit"
    assert res.fact.value == "fahrenheit"
    assert res.fact.subject_entity_id.startswith("person:")
    assert res.fact.namespace_id == "personal:default"


def test_self_resolves_to_a_stable_person(writer):
    a = writer.remember_fact(subject="self", key="preferences.temperature_unit", value="c")
    b = writer.remember_fact(subject="me", key="profile.name", value="Example Parent")
    assert a.fact.subject_entity_id == b.fact.subject_entity_id  # same person


def test_self_resolves_to_a_stable_person_for_non_default_request_user(writer):
    a = writer.remember_fact(
        subject="self", key="profile.name", value="Example Friend", request_user_id="user_a"
    )
    b = writer.remember_fact(
        subject="me", key="profile.timezone", value="America/Los_Angeles",
        request_user_id="user_a",
    )
    assert a.fact.subject_entity_id == b.fact.subject_entity_id


def test_bad_enum_value_asks_for_clarification(writer):
    res = writer.remember_fact(subject="self", key="preferences.temperature_unit", value="kelvin")
    assert res.status == "needs_clarification"


def test_profile_gender_normalizes_chinese_baby_phrase(writer):
    res = writer.remember_fact(subject="Baby Example", key="profile.gender", value="男宝宝")
    assert res.status == "written"
    assert res.fact.predicate == "profile.gender"
    assert res.fact.value == "male"
    assert res.fact.subject_entity_id.startswith("person:")


def test_profile_nickname_is_searchable_as_entity_alias(writer):
    writer.remember_fact(subject="Example Child Fullname", key="profile.name", value="Example Child Fullname")
    res = writer.remember_fact(
        subject="Example Child Fullname",
        key="profile.nickname",
        value="Baby Example",
    )

    assert res.status == "written"
    entity = writer._store.get_entity(res.fact.subject_entity_id)
    assert entity.canonical_name == "Example Child Fullname"
    assert "Baby Example" in entity.aliases


def test_profile_birth_date_requires_full_year(writer):
    partial = writer.remember_fact(
        subject="Example Child Fullname",
        key="profile.birth_date",
        value="--06-03",
    )
    full = writer.remember_fact(
        subject="Example Child Fullname",
        key="profile.birth_date",
        value="2024/06/03",
    )

    assert partial.status == "needs_clarification"
    assert full.status == "needs_confirmation"
    assert full.value == "2024-06-03"


def test_unknown_entity_compound_key_needs_clarification(writer):
    res = writer.remember_fact(subject="self", key="family.child.favorite_food", value="milk")

    assert res.status == "needs_clarification"
    assert "compound entity fact" in res.message


# --- confirmation for sensitive facts ---------------------------------------


def test_private_curated_fact_needs_confirmation_then_confirm_writes(writer):
    res = writer.remember_fact(subject="home", key="address.street", value="1 Infinite Loop")
    assert res.status == "needs_confirmation" and res.pending_id

    confirmed = writer.confirm_pending_fact(res.pending_id)
    assert confirmed.status == "written"
    assert confirmed.fact.predicate == "address.street"
    assert confirmed.fact.sensitivity == "private"


def test_learned_key_with_phone_value_is_classified_private(writer):
    res = writer.remember_fact(subject="self", key="mom contact", value="408-555-1234")
    assert res.status == "needs_confirmation"  # phone pattern → private → confirm


def test_contact_phone_alias_needs_confirmation(writer):
    res = writer.remember_fact(
        subject="Example Person",
        key="电话",
        value="408-555-1234",
    )

    assert res.status == "needs_confirmation" and res.pending_id
    confirmed = writer.confirm_pending_fact(res.pending_id)
    assert confirmed.status == "written"
    assert confirmed.fact.predicate == "contact.phone"
    assert confirmed.fact.value == "408-555-1234"
    assert confirmed.fact.sensitivity == "private"


def test_contact_email_alias_normalizes_and_needs_confirmation(writer):
    res = writer.remember_fact(
        subject="Example Person",
        key="email",
        value="ALEX@EXAMPLE.COM",
    )

    assert res.status == "needs_confirmation" and res.pending_id
    assert res.value == "alex@example.com"
    confirmed = writer.confirm_pending_fact(res.pending_id)
    assert confirmed.status == "written"
    assert confirmed.fact.predicate == "contact.email"
    assert confirmed.fact.value == "alex@example.com"
    assert confirmed.fact.sensitivity == "private"


def test_contact_website_normalizes_url(writer):
    res = writer.remember_fact(
        subject="Example Clinic",
        key="website",
        value="exampleclinic.test",
    )

    assert res.status == "written"
    assert res.fact.predicate == "contact.website"
    assert res.fact.value == "https://exampleclinic.test"
    assert res.fact.sensitivity == "normal"


def test_invalid_email_needs_clarification(writer):
    res = writer.remember_fact(
        subject="Example Person",
        key="email",
        value="not-an-email",
    )

    assert res.status == "needs_clarification"
    assert res.predicate == "contact.email"


def test_learned_low_sensitivity_writes_directly(writer):
    res = writer.remember_fact(subject="self", key="favorite color", value="blue")
    assert res.status == "written"
    assert res.fact.predicate == "favorite_color"
    assert res.fact.sensitivity == "normal"
    learned = writer._store.get_predicate_record("favorite_color")
    assert learned is not None
    assert learned.tier == "learned"
    assert learned.value_type == "string"


def test_confirm_unknown_pending_is_noop(writer):
    assert writer.confirm_pending_fact("nope").status == "noop"


# --- edge facts -------------------------------------------------------------


def test_edge_fact_resolves_object_entity(writer):
    writer.remember_fact(subject="home", key="address.city", value="Example City")
    res = writer.remember_fact(subject="dad", key="residence.place", value="home")
    assert res.status == "written"
    assert res.fact.value is None  # edge: payload is the object, not a literal
    assert res.fact.object_entity_id.startswith("place:")
    assert res.fact.is_edge


def test_pediatrician_edge_resolves_doctor_person(writer):
    writer.remember_fact(subject="Baby Example", key="profile.name", value="Baby Example")

    res = writer.remember_fact(
        subject="Baby Example",
        key="healthcare.pediatrician",
        value="Dr. Jordan Example",
    )

    assert res.status == "needs_confirmation" and res.pending_id
    confirmed = writer.confirm_pending_fact(res.pending_id)
    assert confirmed.status == "written"
    assert confirmed.fact.predicate == "healthcare.pediatrician"
    assert confirmed.fact.value is None
    assert confirmed.fact.object_entity_id.startswith("person:")
    assert confirmed.fact.sensitivity == "private"
    doctor = writer._store.get_entity(confirmed.fact.object_entity_id)
    assert doctor and doctor.canonical_name == "Dr. Jordan Example"


def test_pediatrician_alias_resolves_to_curated_edge(writer):
    writer.remember_fact(subject="Baby Example", key="profile.name", value="Baby Example")

    res = writer.remember_fact(
        subject="Baby Example",
        key="儿医",
        value="Dr. Jordan Example",
    )

    assert res.status == "needs_confirmation" and res.pending_id
    confirmed = writer.confirm_pending_fact(res.pending_id)
    assert confirmed.status == "written"
    assert confirmed.fact.predicate == "healthcare.pediatrician"
    assert confirmed.fact.object_entity_id.startswith("person:")


def test_dentist_alias_resolves_to_curated_edge(writer):
    writer.remember_fact(subject="Example Person", key="profile.name", value="Example Person")

    res = writer.remember_fact(
        subject="Example Person",
        key="牙医",
        value="Dr. Dental Example",
    )

    assert res.status == "needs_confirmation" and res.pending_id
    confirmed = writer.confirm_pending_fact(res.pending_id)
    assert confirmed.status == "written"
    assert confirmed.fact.predicate == "healthcare.dentist"
    assert confirmed.fact.object_entity_id.startswith("person:")


def test_relationship_aliases_resolve_to_specific_edges(writer):
    cases = [
        ("朋友", "relationship.friend", "Example Friend"),
        ("colleague", "relationship.coworker", "Example Coworker"),
        ("邻居", "relationship.neighbor", "Example Neighbor"),
    ]

    for key, predicate, target in cases:
        res = writer.remember_fact(subject="self", key=key, value=target)
        assert res.status == "written"
        assert res.fact.predicate == predicate
        assert res.fact.value is None
        assert res.fact.object_entity_id.startswith("person:")


def test_family_child_auto_writes_parent_inverse(writer):
    res = writer.remember_fact(subject="self", key="family.child", value="Baby Example")

    assert res.status == "written"
    inverse = writer._store.search_facts(
        subject_entity_id=res.fact.object_entity_id,
        predicates=["family.parent"],
        include_sensitive=True,
    )
    assert len(inverse) == 1
    assert inverse[0].object_entity_id == res.fact.subject_entity_id
    assert inverse[0].metadata["auto_inverse_of"] == res.fact.id


def test_family_parent_auto_writes_child_inverse(writer):
    res = writer.remember_fact(
        subject="Baby Example",
        key="family.parent",
        value="Example Parent",
    )

    assert res.status == "written"
    inverse = writer._store.search_facts(
        subject_entity_id=res.fact.object_entity_id,
        predicates=["family.child"],
        include_sensitive=True,
    )
    assert len(inverse) == 1
    assert inverse[0].object_entity_id == res.fact.subject_entity_id


def test_family_spouse_auto_writes_symmetric_inverse(writer):
    res = writer.remember_fact(subject="self", key="family.spouse", value="Taylor Example")

    assert res.status == "written"
    inverse = writer._store.get_fact(
        subject_entity_id=res.fact.object_entity_id,
        predicate="family.spouse",
    )
    assert inverse is not None
    assert inverse.object_entity_id == res.fact.subject_entity_id


def test_non_family_relationship_does_not_auto_write_inverse(writer):
    res = writer.remember_fact(subject="self", key="relationship.friend", value="Example Friend")

    assert res.status == "written"
    inverse = writer._store.search_facts(
        subject_entity_id=res.fact.object_entity_id,
        predicates=["relationship.friend"],
        include_sensitive=True,
    )
    assert not any(fact.object_entity_id == res.fact.subject_entity_id for fact in inverse)


def test_emergency_contact_alias_resolves_private_edge(writer):
    res = writer.remember_fact(
        subject="self",
        key="emergency contact",
        value="Example Contact",
    )

    assert res.status == "needs_confirmation" and res.pending_id
    confirmed = writer.confirm_pending_fact(res.pending_id)
    assert confirmed.status == "written"
    assert confirmed.fact.predicate == "contact.emergency_contact"
    assert confirmed.fact.object_entity_id.startswith("person:")


def test_primary_care_doctor_alias_resolves_private_edge(writer):
    res = writer.remember_fact(
        subject="self",
        key="pcp",
        value="Dr. Primary Example",
    )

    assert res.status == "needs_confirmation" and res.pending_id
    confirmed = writer.confirm_pending_fact(res.pending_id)
    assert confirmed.status == "written"
    assert confirmed.fact.predicate == "healthcare.primary_care_doctor"
    assert confirmed.fact.object_entity_id.startswith("person:")


def test_pharmacy_alias_resolves_private_place_edge(writer):
    res = writer.remember_fact(
        subject="self",
        key="pharmacy",
        value="Example Pharmacy",
    )

    assert res.status == "needs_confirmation" and res.pending_id
    confirmed = writer.confirm_pending_fact(res.pending_id)
    assert confirmed.status == "written"
    assert confirmed.fact.predicate == "healthcare.pharmacy"
    assert confirmed.fact.object_entity_id.startswith("place:")


def test_work_title_and_unit_preferences_normalize(writer):
    title = writer.remember_fact(subject="self", key="job title", value="Engineer")
    language = writer.remember_fact(subject="self", key="language", value="中文")
    distance = writer.remember_fact(subject="self", key="distance unit", value="km")
    weight = writer.remember_fact(subject="self", key="weight unit", value="lbs")

    assert title.status == "written"
    assert title.fact.predicate == "work.title"
    assert language.status == "written"
    assert language.fact.value == "mandarin"
    assert distance.status == "written"
    assert distance.fact.value == "kilometers"
    assert weight.status == "written"
    assert weight.fact.value == "pounds"


def test_subject_type_mismatch_asks_for_clarification(writer):
    res = writer.remember_fact(subject="self", key="address.city", value="Example City")
    assert res.status == "needs_clarification"
    assert "expects subject type" in res.message


def test_home_is_not_created_as_person_for_person_predicate(writer):
    res = writer.remember_fact(subject="home", key="preferences.temperature_unit", value="f")
    assert res.status == "needs_clarification"


def test_object_type_mismatch_asks_for_clarification(writer):
    res = writer.remember_fact(subject="dad", key="residence.place", value="self")
    assert res.status == "needs_clarification"
    assert "expects object type" in res.message


def test_update_supersedes_via_writer(writer):
    writer.remember_fact(subject="home", key="address.city", value="Example City")
    res = writer.remember_fact(subject="home", key="address.city", value="Previous Example City")
    assert res.status == "written"
    assert res.fact.value == "Previous Example City"
    assert res.fact.supersedes_fact_id is not None


def test_misrouted_existing_subject_clarifies_without_duplicate(writer):
    # "dad" already exists as a person...
    writer.remember_fact(subject="dad", key="profile.name", value="Example Parent")
    # ...routing a place-only predicate to it must clarify, not create a junk place.
    res = writer.remember_fact(subject="dad", key="address.city", value="Example City")
    assert res.status == "needs_clarification"
    assert "expects subject type" in res.message

    named_dad = [
        e
        for e in writer._store.search_entities(limit=100)
        if "dad" in [a.lower() for a in e.aliases]
    ]
    assert len(named_dad) == 1 and named_dad[0].entity_type == "person"
