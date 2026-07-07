"""Curated predicate registry + slot-key derivation + predicate resolution.

``predicate`` is the single canonical semantic key. ``slot_key`` is derived from
a predicate's ``cardinality`` and controls the at-most-one-active uniqueness:
single-valued facts supersede, multi-valued edges coexist (one slot per object).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from typing import Callable

# Cardinality: how many active facts a (subject, predicate) may hold at once.
# single_* → only one (a new value supersedes the old); multi_* → many coexist.
SINGLE_PROPERTY = "single_property"  # e.g. address.city — one active, updates supersede
SINGLE_EDGE = "single_edge"  # e.g. work.place — one active target, updates supersede
MULTI_EDGE = "multi_edge"  # e.g. family.child — several active edges coexist
MULTI_LITERAL = "multi_literal"  # several active literal values coexist (future)


@dataclass(frozen=True)
class PredicateSpec:
    """A curated predicate's fixed rules (value type / cardinality / sensitivity)."""

    predicate: str
    value_type: str
    cardinality: str
    sensitivity: str
    values: tuple[str, ...] | None = None  # enum of allowed values, if any
    normalize: Callable[[str], str | None] = lambda v: v.strip()
    # For entity_ref (edge) predicates: the entity_type the object should be
    # (e.g. residence.place → "place"). None for property predicates.
    object_type: str | None = None
    # Entity types allowed as the fact subject. Empty means unconstrained.
    subject_types: tuple[str, ...] = ()


def _norm_temp_unit(raw: str) -> str | None:
    t = raw.strip().lower()
    if t in {"celsius", "c", "°c", "摄氏", "摄氏度", "metric"}:
        return "celsius"
    if t in {"fahrenheit", "f", "°f", "华氏", "华氏度", "imperial"}:
        return "fahrenheit"
    return None


def _norm_gender(raw: str) -> str | None:
    t = raw.strip().lower()
    if t in {"male", "m", "man", "boy", "son", "男", "男性", "男孩", "男宝宝", "儿子"}:
        return "male"
    if t in {
        "female",
        "f",
        "woman",
        "girl",
        "daughter",
        "女",
        "女性",
        "女孩",
        "女宝宝",
        "女儿",
    }:
        return "female"
    if t in {"nonbinary", "non-binary", "nb", "其他", "非二元", "unknown", "未知"}:
        return "other"
    return None


def _norm_strip(raw: str) -> str | None:
    v = raw.strip()
    return v or None


def _norm_iso_date(raw: str) -> str | None:
    """Normalize full dates to YYYY-MM-DD; reject partial dates without a year."""
    text = raw.strip()
    match = re.fullmatch(r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})", text)
    if not match:
        return None
    year, month, day = (int(part) for part in match.groups())
    try:
        parsed = date(year, month, day)
    except ValueError:
        return None
    return parsed.isoformat()


def _norm_passthrough(raw: str) -> str | None:
    # Edge predicates carry the target in object_entity_id; value is unused.
    return raw.strip() if isinstance(raw, str) else raw


def _spec(
    predicate, value_type, cardinality, sensitivity,
    values=None, normalize=_norm_strip, object_type=None, subject_types=(),
):
    return PredicateSpec(
        predicate, value_type, cardinality, sensitivity, values, normalize,
        object_type, subject_types,
    )


def _edge(predicate, cardinality, object_type, sensitivity="normal", subject_types=("person",)):
    return _spec(
        predicate, "entity_ref", cardinality, sensitivity,
        normalize=_norm_passthrough, object_type=object_type,
        subject_types=subject_types,
    )


CURATED_PREDICATES: dict[str, PredicateSpec] = {
    "profile.name": _spec(
        "profile.name", "string", SINGLE_PROPERTY, "normal",
        subject_types=("person", "organization"),
    ),
    "profile.birth_date": _spec(
        "profile.birth_date", "date", SINGLE_PROPERTY, "private",
        normalize=_norm_iso_date, subject_types=("person",),
    ),
    "profile.nickname": _spec(
        "profile.nickname", "string", MULTI_LITERAL, "normal",
        subject_types=("person",),
    ),
    "profile.gender": _spec(
        "profile.gender", "string", SINGLE_PROPERTY, "normal",
        values=("male", "female", "other"), normalize=_norm_gender,
        subject_types=("person",),
    ),
    "profile.timezone": _spec(
        "profile.timezone", "string", SINGLE_PROPERTY, "normal",
        subject_types=("person", "place"),
    ),
    "account.user_id": _spec(
        "account.user_id", "string", SINGLE_PROPERTY, "private",
        subject_types=("person",),
    ),
    "address.street": _spec(
        "address.street", "address", SINGLE_PROPERTY, "private",
        subject_types=("place",),
    ),
    "address.city": _spec(
        "address.city", "address", SINGLE_PROPERTY, "normal",
        subject_types=("place",),
    ),
    "address.state": _spec(
        "address.state", "address", SINGLE_PROPERTY, "normal",
        subject_types=("place",),
    ),
    "address.zip": _spec(
        "address.zip", "address", SINGLE_PROPERTY, "private",
        subject_types=("place",),
    ),
    "place.since": _spec(
        "place.since", "date", SINGLE_PROPERTY, "normal",
        subject_types=("place",),
    ),
    "residence.place": _edge("residence.place", SINGLE_EDGE, "place"),
    "work.organization": _edge("work.organization", SINGLE_EDGE, "organization"),
    "work.place": _edge("work.place", SINGLE_EDGE, "place"),
    "family.spouse": _edge("family.spouse", SINGLE_EDGE, "person"),
    "family.parent": _edge("family.parent", MULTI_EDGE, "person"),
    "family.child": _edge("family.child", MULTI_EDGE, "person"),
    "relationship.person": _edge("relationship.person", MULTI_EDGE, "person"),
    "preferences.temperature_unit": _spec(
        "preferences.temperature_unit", "string", SINGLE_PROPERTY, "normal",
        values=("celsius", "fahrenheit"), normalize=_norm_temp_unit,
        subject_types=("person",),
    ),
}

# Legacy stored predicates from early knowledge-store experiments. These are
# migrated on store open so persisted rows use canonical full names.
LEGACY_STORED_PREDICATE_MIGRATIONS = {
    "baby.dob": "profile.birth_date",
    "baby.birthdate": "profile.birth_date",
    "baby.birthday": "profile.birth_date",
}

# A few non-dotted phrasings the agent might use, mapped to canonical predicates.
_PREDICATE_ALIASES = {
    "name": "profile.name",
    "birthday": "profile.birth_date",
    "birthdate": "profile.birth_date",
    "birth date": "profile.birth_date",
    "date of birth": "profile.birth_date",
    "生日": "profile.birth_date",
    # Deprecated input aliases only: never store these as predicates.
    "dob": "profile.birth_date",
    "profile.dob": "profile.birth_date",
    "baby.dob": "profile.birth_date",
    "gender": "profile.gender",
    "sex": "profile.gender",
    "nickname": "profile.nickname",
    "nick name": "profile.nickname",
    "小名": "profile.nickname",
    "timezone": "profile.timezone",
    "city": "address.city",
    "state": "address.state",
    "zip": "address.zip",
    "zipcode": "address.zip",
    "street": "address.street",
    "temperature unit": "preferences.temperature_unit",
    "units": "preferences.temperature_unit",
    "temperature_unit": "preferences.temperature_unit",
}


def _normalize_key(key: str) -> str:
    """Lowercase, trim, collapse whitespace — a cheap canonicalization."""
    return re.sub(r"\s+", " ", key.strip().lower())


def resolve_predicate(key: str) -> tuple[str, PredicateSpec | None]:
    """Map an LLM-supplied key to a canonical predicate + its curated spec (or None).

    Curated exact match wins; a small alias map covers common non-dotted phrasings.
    Anything else is returned as-is (a learned-predicate candidate, spec None) for
    the write path to register.
    """
    norm = _normalize_key(key)
    if norm in CURATED_PREDICATES:
        return norm, CURATED_PREDICATES[norm]
    aliased = _PREDICATE_ALIASES.get(norm)
    if aliased:
        return aliased, CURATED_PREDICATES[aliased]
    # Learned candidate: keep a dotted, space-free canonical form.
    return norm.replace(" ", "_"), None


def namespace_for(predicate: str, request_user_id: str) -> str:
    """Which namespace a predicate's facts live in.

    Personal preferences are private to one person; everything else is shared
    household knowledge. Kept here so the writer and the reader agree.
    """
    if predicate.startswith("preferences."):
        return f"personal:{request_user_id}"
    return "household:default"


def cardinality_of(predicate: str) -> str:
    """Whether a (subject, predicate) holds one active fact (new value supersedes
    the old) or many (values coexist). Learned/unknown predicates default to single."""
    spec = CURATED_PREDICATES.get(predicate)
    return spec.cardinality if spec else SINGLE_PROPERTY


def _literal_slot_value(value: object) -> str:
    return re.sub(r"\s+", " ", str(value).strip().lower())


def derive_slot_key(
    predicate: str,
    object_entity_id: str | None,
    value: object | None = None,
) -> str:
    """Derive the uniqueness slot from the predicate's cardinality.

    single_* → one active per (subject, predicate); multi_edge → one active per
    (subject, predicate, object) so multiple edges coexist.
    """
    cardinality = cardinality_of(predicate)
    if cardinality == MULTI_EDGE and object_entity_id is not None:
        return f"{predicate}:{object_entity_id}"
    if cardinality == MULTI_LITERAL:
        return f"{predicate}:{_literal_slot_value(value)}"
    return predicate
