"""Curated predicate registry + slot-key derivation + predicate resolution.

``predicate`` is the single canonical semantic key. ``slot_key`` is derived from
a predicate's ``cardinality`` and controls the at-most-one-active uniqueness:
single-valued items supersede, multi-valued edges coexist (one slot per object).
"""

from __future__ import annotations

import re

from nanobot.knowledge.curated_predicates import (
    CURATED_PREDICATES,
    MULTI_EDGE,
    MULTI_LITERAL,
    PREDICATE_ALIASES,
    PREDICATE_ALIASES_BY_CANONICAL,
    SINGLE_EDGE,
    SINGLE_PROPERTY,
    PredicateSpec,
)
from nanobot.knowledge.models import PredicateRecord

__all__ = [
    "CURATED_PREDICATES",
    "MULTI_EDGE",
    "MULTI_LITERAL",
    "PREDICATE_ALIASES",
    "PREDICATE_ALIASES_BY_CANONICAL",
    "SINGLE_EDGE",
    "SINGLE_PROPERTY",
    "PredicateSpec",
    "canonicalize_learned_predicate_key",
    "cardinality_of",
    "derive_slot_key",
    "namespace_for",
    "normalize_predicate_key",
    "predicate_aliases_by_canonical",
    "predicate_spec_from_record",
    "resolve_predicate",
]


def _learned_norm_strip(raw: str) -> str | None:
    v = raw.strip()
    return v or None


def _learned_norm_passthrough(raw: str) -> str | None:
    return raw.strip() if isinstance(raw, str) else raw


def _normalize_key(key: str) -> str:
    """Lowercase, trim, collapse whitespace — a cheap canonicalization."""
    return re.sub(r"\s+", " ", key.strip().lower())


def normalize_predicate_key(key: str) -> str:
    """Normalize a predicate key or alias for registry lookup."""
    return _normalize_key(key)


def canonicalize_learned_predicate_key(key: str) -> str:
    """Turn a non-curated LLM key into a stable learned predicate id."""
    return _normalize_key(key).replace(" ", "_")


def predicate_aliases_by_canonical() -> dict[str, list[str]]:
    """Return the curated alias map grouped by canonical predicate."""
    return {key: list(values) for key, values in PREDICATE_ALIASES_BY_CANONICAL.items()}


def predicate_spec_from_record(record: PredicateRecord) -> PredicateSpec:
    """Build a runtime spec from a registry row.

    Curated predicates keep their Python normalizers. Learned V1 predicates use
    lightweight literal normalization and cannot create arbitrary relation items.
    """
    curated = CURATED_PREDICATES.get(record.predicate)
    if curated is not None:
        return curated
    normalize = (
        _learned_norm_passthrough
        if record.value_type == "entity_ref"
        else _learned_norm_strip
    )
    return PredicateSpec(
        predicate=record.predicate,
        value_type=record.value_type,
        cardinality=record.cardinality,
        sensitivity=record.default_sensitivity,
        description=record.description,
        values=tuple(record.values) if record.values else None,
        normalize=normalize,
        object_type=record.object_type,
        subject_types=tuple(record.subject_types),
        inverse_predicate=record.inverse_predicate,
        auto_inverse=record.auto_inverse,
    )


def resolve_predicate(key: str) -> tuple[str, PredicateSpec | None]:
    """Map an LLM-supplied key to a canonical predicate + its curated spec (or None).

    Curated exact match wins; a small alias map covers common non-dotted phrasings.
    Anything else is returned as-is (a learned-predicate candidate, spec None) for
    the write path to register.
    """
    norm = _normalize_key(key)
    if norm in CURATED_PREDICATES:
        return norm, CURATED_PREDICATES[norm]
    aliased = PREDICATE_ALIASES.get(norm)
    if aliased:
        return aliased, CURATED_PREDICATES[aliased]
    # Learned candidate: keep a dotted, space-free canonical form.
    return canonicalize_learned_predicate_key(norm), None


def namespace_for(predicate: str, request_user_id: str) -> str:
    """Which namespace a predicate's items live in.

    Personal preferences are private to one person; everything else is shared
    household knowledge. Kept here so the writer and the reader agree.
    """
    if predicate.startswith("preferences."):
        return f"personal:{request_user_id}"
    return "household:default"


def cardinality_of(predicate: str) -> str:
    """Whether a (subject, predicate) holds one active item (new value supersedes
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
