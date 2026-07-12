"""Tests for declaration-first knowledge item writes."""

from __future__ import annotations

import pytest

from nanobot.knowledge.models import Entity, PredicateRecord
from nanobot.knowledge.store import KnowledgeStore
from nanobot.knowledge.writer import KnowledgeWriter


@pytest.fixture
def writer(tmp_path):
    store = KnowledgeStore(tmp_path / "knowledge.db")
    yield KnowledgeWriter(store)
    store.close()


def _entity(
    writer: KnowledgeWriter,
    name: str,
    *,
    entity_type: str = "person",
) -> str:
    entity = writer.store.upsert_entity(
        Entity(id="", entity_type=entity_type, canonical_name=name, aliases=[name])
    )
    return entity.id


def test_write_requires_entity_id_or_reserved_self(writer):
    _entity(writer, "Family Car", entity_type="vehicle")

    result = writer.write_item(
        subject="Family Car",
        key="profile.nickname",
        value="Road Trip Car",
    )

    assert result.status == "needs_clarification"
    assert "entity_id" in result.message


def test_property_write_accepts_existing_entity_id(writer):
    home_id = _entity(writer, "Home", entity_type="place")

    result = writer.write_item(
        subject=home_id,
        key="address.city",
        value="Example City",
    )

    assert result.status == "written"
    assert result.item.subject_entity_id == home_id
    assert result.item.predicate == "address.city"
    assert result.item.namespace_id == "household:default"


def test_self_resolves_to_a_stable_person(writer):
    first = writer.write_item(
        subject="self",
        key="preferences.temperature_unit",
        value="华氏",
    )
    second = writer.write_item(
        subject="me",
        key="profile.name",
        value="Example Parent",
    )

    assert first.status == "written"
    assert first.item.value == "fahrenheit"
    assert first.item.namespace_id == "personal:default"
    assert first.item.subject_entity_id == second.item.subject_entity_id


def test_self_is_stable_per_request_user(writer):
    first = writer.write_item(
        subject="self",
        key="profile.name",
        value="Example Friend",
        request_user_id="user_a",
    )
    second = writer.write_item(
        subject="me",
        key="profile.timezone",
        value="America/Los_Angeles",
        request_user_id="user_a",
    )

    assert first.item.subject_entity_id == second.item.subject_entity_id


def test_bad_enum_value_asks_for_clarification(writer):
    result = writer.write_item(
        subject="self",
        key="preferences.temperature_unit",
        value="kelvin",
    )

    assert result.status == "needs_clarification"


def test_profile_values_normalize_and_update_entity_aliases(writer):
    child_id = _entity(writer, "Example Child Fullname")
    gender = writer.write_item(
        subject=child_id,
        key="profile.gender",
        value="男宝宝",
    )
    nickname = writer.write_item(
        subject=child_id,
        key="profile.nickname",
        value="Baby Example",
    )

    entity = writer.store.get_entity(child_id)
    assert gender.item.value == "male"
    assert nickname.status == "written"
    assert "Baby Example" in entity.aliases


def test_profile_birth_date_requires_full_year(writer):
    child_id = _entity(writer, "Example Child")
    partial = writer.write_item(
        subject=child_id,
        key="profile.birth_date",
        value="--06-03",
    )
    full = writer.write_item(
        subject=child_id,
        key="profile.birth_date",
        value="2024/06/03",
    )

    assert partial.status == "needs_clarification"
    assert full.status == "written"
    assert full.item.value == "2024-06-03"
    assert full.item.sensitivity == "private"


def test_unknown_predicate_requires_explicit_graph_declaration(writer):
    result = writer.write_item(
        subject="self",
        key="favorite color",
        value="blue",
    )

    assert result.status == "needs_clarification"
    assert "graph predicates[]" in result.message
    assert writer.store.get_predicate_record("favorite_color") is None


def test_private_curated_write_is_saved_without_confirmation(writer):
    home_id = _entity(writer, "Home", entity_type="place")
    result = writer.write_item(
        subject=home_id,
        key="address.street",
        value="1 Infinite Loop",
    )

    assert result.status == "written"
    assert result.item.sensitivity == "private"


def test_registered_secret_predicate_requires_confirmation(writer):
    writer.store.upsert_predicate(
        PredicateRecord(
            predicate="identity.ssn",
            tier="learned",
            value_type="string",
            cardinality="single_property",
            default_sensitivity="secret",
            description="A government social security number.",
        )
    )
    result = writer.write_item(
        subject="self",
        key="identity.ssn",
        value="123-45-6789",
    )

    assert result.status == "needs_confirmation"
    confirmed = writer.confirm_pending_item(result.pending_id)
    assert confirmed.status == "written"
    assert confirmed.item.sensitivity == "secret"


@pytest.mark.parametrize(
    ("key", "value", "predicate", "normalized"),
    [
        ("电话", "408-555-1234", "contact.phone", "408-555-1234"),
        ("email", "ALEX@EXAMPLE.COM", "contact.email", "alex@example.com"),
        (
            "website",
            "exampleclinic.test",
            "contact.website",
            "https://exampleclinic.test",
        ),
    ],
)
def test_contact_aliases_and_values_normalize(
    writer,
    key,
    value,
    predicate,
    normalized,
):
    entity_id = _entity(writer, "Example Contact")
    result = writer.write_item(subject=entity_id, key=key, value=value)

    assert result.status == "written"
    assert result.item.predicate == predicate
    assert result.item.value == normalized


def test_invalid_email_needs_clarification(writer):
    person_id = _entity(writer, "Example Person")
    result = writer.write_item(
        subject=person_id,
        key="email",
        value="not-an-email",
    )

    assert result.status == "needs_clarification"
    assert result.predicate == "contact.email"


def test_relation_write_requires_existing_object_entity_id(writer):
    person_id = _entity(writer, "Example Person")
    result = writer.write_item(
        subject=person_id,
        key="relationship.friend",
        value="Unknown Friend",
    )

    assert result.status == "needs_clarification"
    assert "write object" in result.message


def test_relation_alias_resolves_with_explicit_endpoints(writer):
    person_id = _entity(writer, "Example Person")
    doctor_id = _entity(writer, "Dr. Jordan Example")
    result = writer.write_item(
        subject=person_id,
        key="儿医",
        value=doctor_id,
    )

    assert result.status == "written"
    assert result.item.predicate == "healthcare.pediatrician"
    assert result.item.object_entity_id == doctor_id
    assert result.item.sensitivity == "private"


def test_family_edge_auto_writes_inverse(writer):
    child_id = _entity(writer, "Baby Example")
    result = writer.write_item(
        subject="self",
        key="family.child",
        value=child_id,
    )

    inverse = writer.store.search_items(
        subject_entity_id=child_id,
        predicates=["family.parent"],
        include_sensitive=True,
    )
    assert result.status == "written"
    assert len(inverse) == 1
    assert inverse[0].object_entity_id == result.item.subject_entity_id
    assert inverse[0].metadata["auto_inverse_of"] == result.item.id


def test_non_family_relationship_does_not_auto_write_inverse(writer):
    friend_id = _entity(writer, "Example Friend")
    result = writer.write_item(
        subject="self",
        key="relationship.friend",
        value=friend_id,
    )

    inverse = writer.store.search_items(
        subject_entity_id=friend_id,
        predicates=["relationship.friend"],
        include_sensitive=True,
    )
    assert result.status == "written"
    assert not any(
        item.object_entity_id == result.item.subject_entity_id for item in inverse
    )


def test_predicates_do_not_enforce_nominal_entity_types(writer):
    result = writer.write_item(
        subject="self",
        key="address.city",
        value="Example City",
    )

    assert result.status == "written"
    assert result.item.subject_entity_id.startswith("person:")


def test_update_supersedes_prior_property(writer):
    vehicle_id = _entity(writer, "Family Car", entity_type="vehicle")
    writer.write_item(
        subject=vehicle_id,
        key="address.city",
        value="Old City",
    )
    result = writer.write_item(
        subject=vehicle_id,
        key="address.city",
        value="New City",
    )

    assert result.status == "written"
    assert result.item.value == "New City"
    assert result.item.supersedes_item_id is not None


def test_work_title_and_unit_preferences_normalize(writer):
    title = writer.write_item(subject="self", key="job title", value="Engineer")
    language = writer.write_item(subject="self", key="language", value="中文")
    distance = writer.write_item(subject="self", key="distance unit", value="km")
    weight = writer.write_item(subject="self", key="weight unit", value="lbs")

    assert title.item.predicate == "work.title"
    assert language.item.value == "mandarin"
    assert distance.item.value == "kilometers"
    assert weight.item.value == "pounds"


def test_confirm_unknown_pending_is_noop(writer):
    assert writer.confirm_pending_item("nope").status == "noop"
