"""Tests for LLM shorthand fact normalization."""

from __future__ import annotations

from nanobot.knowledge.fact_normalizer import normalize_facts


def test_normalize_child_compound_facts_to_edge_and_profile_facts():
    facts = [
        {"subject": "self", "key": "family.child.name", "value": "Example Child Fullname"},
        {"subject": "self", "key": "family.child.nickname", "value": "Baby Example"},
        {"subject": "self", "key": "family.child.gender", "value": "male"},
    ]

    assert normalize_facts(facts) == [
        {"subject": "self", "key": "family.child", "value": "Example Child Fullname"},
        {"subject": "Example Child Fullname", "key": "profile.name", "value": "Example Child Fullname"},
        {"subject": "Example Child Fullname", "key": "profile.nickname", "value": "Baby Example"},
        {"subject": "Example Child Fullname", "key": "profile.gender", "value": "male"},
    ]


def test_normalize_spouse_compound_facts_to_person_entity():
    facts = [
        {"subject": "self", "key": "family.spouse.name", "value": "Example Friend"},
        {"subject": "self", "key": "family.spouse.nickname", "value": "Ali"},
    ]

    assert normalize_facts(facts) == [
        {"subject": "self", "key": "family.spouse", "value": "Example Friend"},
        {"subject": "Example Friend", "key": "profile.name", "value": "Example Friend"},
        {"subject": "Example Friend", "key": "profile.nickname", "value": "Ali"},
    ]


def test_normalize_work_organization_compound_facts_to_org_entity():
    facts = [
        {"subject": "self", "key": "work.organization.name", "value": "Apple"},
    ]

    assert normalize_facts(facts) == [
        {"subject": "self", "key": "work.organization", "value": "Apple"},
        {"subject": "Apple", "key": "profile.name", "value": "Apple"},
    ]


def test_normalize_pediatrician_compound_facts_to_person_entity():
    facts = [
        {
            "subject": "Baby Example",
            "key": "healthcare.pediatrician.name",
            "value": "Dr. Jordan Example",
        },
    ]

    assert normalize_facts(facts) == [
        {
            "subject": "Baby Example",
            "key": "healthcare.pediatrician",
            "value": "Dr. Jordan Example",
        },
        {
            "subject": "Dr. Jordan Example",
            "key": "profile.name",
            "value": "Dr. Jordan Example",
        },
    ]


def test_normalize_keeps_compound_fact_without_entity_identity():
    facts = [
        {"subject": "self", "key": "family.child.gender", "value": "male"},
    ]

    assert normalize_facts(facts) == facts


def test_normalize_does_not_duplicate_existing_edge():
    facts = [
        {"subject": "self", "key": "family.child", "value": "Baby Example"},
        {"subject": "self", "key": "family.child.nickname", "value": "Baby Example"},
    ]

    assert normalize_facts(facts) == [
        {"subject": "self", "key": "family.child", "value": "Baby Example"},
        {"subject": "Baby Example", "key": "profile.nickname", "value": "Baby Example"},
    ]
