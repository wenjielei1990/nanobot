"""Normalize LLM shorthand facts into canonical entity/fact writes.

The LLM sometimes recognizes an entity but emits it as a compound property on
the current subject, for example ``self.family.child.name = Example Child``. The store
model wants an edge plus facts on the target entity instead:

``self --family.child--> Example Child`` and ``Example Child.profile.name = Example Child``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

SELF_HINTS = {"self", "me", "i", "my", "myself", "我", "我的", "本人"}

ENTITY_COMPOUND_PREFIXES = frozenset({
    "family.child",
    "family.parent",
    "family.spouse",
    "relationship.friend",
    "relationship.coworker",
    "relationship.neighbor",
    "work.organization",
    "healthcare.pediatrician",
    "healthcare.dentist",
})

_PERSON_PROFILE_KEY_MAP = {
    "name": "profile.name",
    "full_name": "profile.name",
    "fullname": "profile.name",
    "nickname": "profile.nickname",
    "nick_name": "profile.nickname",
    "birth_date": "profile.birth_date",
    "birthdate": "profile.birth_date",
    "birthday": "profile.birth_date",
    "gender": "profile.gender",
    "sex": "profile.gender",
}

_ORGANIZATION_PROFILE_KEY_MAP = {
    "name": "profile.name",
    "full_name": "profile.name",
    "fullname": "profile.name",
}


@dataclass(frozen=True)
class CompoundEntityRule:
    """How to expand one ``edge.profile_*`` shorthand family."""

    prefix: str
    profile_keys: dict[str, str]
    identity_suffixes: tuple[str, ...]


_RULES = {
    rule.prefix: rule
    for rule in (
        CompoundEntityRule(
            prefix="family.child",
            profile_keys=_PERSON_PROFILE_KEY_MAP,
            identity_suffixes=("name", "full_name", "fullname", "nickname", "nick_name"),
        ),
        CompoundEntityRule(
            prefix="family.parent",
            profile_keys=_PERSON_PROFILE_KEY_MAP,
            identity_suffixes=("name", "full_name", "fullname", "nickname", "nick_name"),
        ),
        CompoundEntityRule(
            prefix="family.spouse",
            profile_keys=_PERSON_PROFILE_KEY_MAP,
            identity_suffixes=("name", "full_name", "fullname", "nickname", "nick_name"),
        ),
        CompoundEntityRule(
            prefix="relationship.friend",
            profile_keys=_PERSON_PROFILE_KEY_MAP,
            identity_suffixes=("name", "full_name", "fullname", "nickname", "nick_name"),
        ),
        CompoundEntityRule(
            prefix="relationship.coworker",
            profile_keys=_PERSON_PROFILE_KEY_MAP,
            identity_suffixes=("name", "full_name", "fullname", "nickname", "nick_name"),
        ),
        CompoundEntityRule(
            prefix="relationship.neighbor",
            profile_keys=_PERSON_PROFILE_KEY_MAP,
            identity_suffixes=("name", "full_name", "fullname", "nickname", "nick_name"),
        ),
        CompoundEntityRule(
            prefix="work.organization",
            profile_keys=_ORGANIZATION_PROFILE_KEY_MAP,
            identity_suffixes=("name", "full_name", "fullname"),
        ),
        CompoundEntityRule(
            prefix="healthcare.pediatrician",
            profile_keys=_PERSON_PROFILE_KEY_MAP,
            identity_suffixes=("name", "full_name", "fullname", "nickname", "nick_name"),
        ),
        CompoundEntityRule(
            prefix="healthcare.dentist",
            profile_keys=_PERSON_PROFILE_KEY_MAP,
            identity_suffixes=("name", "full_name", "fullname", "nickname", "nick_name"),
        ),
    )
}


def fact_text(fact: dict[str, Any], key: str) -> str:
    return str(fact.get(key, "")).strip()


def normalized_fact_key(fact: dict[str, Any]) -> str:
    return fact_text(fact, "key").strip().lower().replace(" ", "_")


def is_self_subject(fact: dict[str, Any]) -> bool:
    return fact_text(fact, "subject").lower() in SELF_HINTS


def _compound_match(fact: dict[str, Any]) -> tuple[CompoundEntityRule, str] | None:
    key = normalized_fact_key(fact)
    for prefix, rule in _RULES.items():
        if key.startswith(f"{prefix}."):
            return rule, key.removeprefix(f"{prefix}.")
    return None


def _entity_label_for_group(
    facts: list[dict[str, Any]],
    *,
    subject: str,
    rule: CompoundEntityRule,
) -> str:
    explicit_edge_values = [
        fact_text(fact, "value")
        for fact in facts
        if fact_text(fact, "subject").lower() == subject.lower()
        and normalized_fact_key(fact) == rule.prefix
        and fact_text(fact, "value")
    ]
    if explicit_edge_values:
        return explicit_edge_values[0]

    for suffix in rule.identity_suffixes:
        for fact in facts:
            match = _compound_match(fact)
            if match is None:
                continue
            candidate_rule, candidate_suffix = match
            if candidate_rule.prefix != rule.prefix or candidate_suffix != suffix:
                continue
            if fact_text(fact, "subject").lower() != subject.lower():
                continue
            value = fact_text(fact, "value")
            if value:
                return value
    return ""


def _edge_already_present(
    facts: list[dict[str, Any]],
    *,
    subject: str,
    edge_key: str,
    value: str,
) -> bool:
    value_lower = value.lower()
    return any(
        fact_text(fact, "subject").lower() == subject.lower()
        and normalized_fact_key(fact) == edge_key
        and fact_text(fact, "value").lower() == value_lower
        for fact in facts
    )


def normalize_facts(facts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Expand supported entity-bearing shorthand facts into canonical facts."""
    groups: dict[tuple[str, str], CompoundEntityRule] = {}
    for fact in facts:
        match = _compound_match(fact)
        if match is None:
            continue
        rule, _ = match
        groups[(fact_text(fact, "subject"), rule.prefix)] = rule

    if not groups:
        return facts

    entity_labels = {
        group: _entity_label_for_group(facts, subject=group[0], rule=rule)
        for group, rule in groups.items()
    }
    normalized: list[dict[str, Any]] = []
    inserted_edges: set[tuple[str, str, str]] = set()

    for fact in facts:
        match = _compound_match(fact)
        if match is None:
            normalized.append(fact)
            continue

        rule, suffix = match
        subject = fact_text(fact, "subject")
        entity_label = entity_labels.get((subject, rule.prefix), "")
        profile_key = rule.profile_keys.get(suffix)
        if not entity_label or profile_key is None:
            normalized.append(fact)
            continue

        edge_marker = (subject.lower(), rule.prefix, entity_label.lower())
        if edge_marker not in inserted_edges and not _edge_already_present(
            facts, subject=subject, edge_key=rule.prefix, value=entity_label
        ):
            normalized.append({
                "subject": subject,
                "key": rule.prefix,
                "value": entity_label,
            })
            inserted_edges.add(edge_marker)

        normalized.append({
            "subject": entity_label,
            "key": profile_key,
            "value": fact.get("value"),
        })

    return normalized
