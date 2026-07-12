"""Entity type registry definitions and canonicalization helpers."""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class CuratedEntityType:
    """One system-provided entity type visible to the agent."""

    entity_type: str
    description: str
    aliases: tuple[str, ...] = ()


CURATED_ENTITY_TYPES: dict[str, CuratedEntityType] = {
    "person": CuratedEntityType(
        "person",
        "A human individual, including users, family, friends, and providers.",
        ("people", "human"),
    ),
    "animal": CuratedEntityType(
        "animal",
        "A pet or other animal.",
        ("pet", "pets"),
    ),
    "place": CuratedEntityType(
        "place",
        "A physical location such as a home, office, clinic, or store.",
        ("location",),
    ),
    "organization": CuratedEntityType(
        "organization",
        "A company, school, clinic group, or other institution.",
        ("organisation", "org"),
    ),
    "vehicle": CuratedEntityType(
        "vehicle",
        "A motor vehicle owned, leased, or regularly used by a person.",
        ("car", "automobile", "auto"),
    ),
}


def normalize_entity_type_key(value: str) -> str:
    """Normalize a type or alias for registry lookup."""
    return re.sub(r"[\s-]+", "_", str(value or "").strip().lower())


def canonicalize_entity_type_key(value: str) -> str:
    """Return a valid learned type key or an empty string when invalid."""
    key = normalize_entity_type_key(value)
    return key if re.fullmatch(r"[a-z][a-z0-9_]*", key) else ""
