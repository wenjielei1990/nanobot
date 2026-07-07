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


def test_learned_low_sensitivity_writes_directly(writer):
    res = writer.remember_fact(subject="self", key="favorite color", value="blue")
    assert res.status == "written"
    assert res.fact.predicate == "favorite_color"
    assert res.fact.sensitivity == "normal"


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
