"""Curated knowledge predicate definitions.

This file is intentionally data-heavy: reviewing the supported knowledge schema
should not require reading resolver/storage logic. ``predicates.py`` imports
these definitions and owns runtime resolution helpers.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from typing import Callable

# Cardinality: how many active items a (subject, predicate) may hold at once.
# single_* -> only one (a new value supersedes the old); multi_* -> many coexist.
SINGLE_PROPERTY = "single_property"  # e.g. address.city - one active, updates supersede
SINGLE_EDGE = "single_edge"  # e.g. work.place - one active target, updates supersede
MULTI_EDGE = "multi_edge"  # e.g. family.child - several active edges coexist
MULTI_LITERAL = "multi_literal"  # several active literal values coexist


@dataclass(frozen=True)
class PredicateSpec:
    """A curated predicate's fixed rules and human-readable meaning."""

    predicate: str
    value_type: str
    cardinality: str
    sensitivity: str
    description: str = ""
    values: tuple[str, ...] | None = None  # enum of allowed values, if any
    normalize: Callable[[str], str | None] = lambda v: v.strip()
    # For entity_ref (edge) predicates: the entity_type the object should be
    # (e.g. residence.place -> "place"). None for property predicates.
    object_type: str | None = None
    # Entity types allowed as the item subject. Empty means unconstrained.
    subject_types: tuple[str, ...] = ()
    # For entity_ref predicates whose inverse is durable knowledge too.
    inverse_predicate: str | None = None
    # Backend repair fallback: create the inverse only if the model omitted it.
    auto_inverse: bool = False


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


def _norm_work_status(raw: str) -> str | None:
    value = raw.strip().lower().replace("-", "_").replace(" ", "_")
    aliases = {
        "working": "working",
        "工作": "working",
        "上班": "working",
        "parental_leave": "parental_leave",
        "maternity_leave": "parental_leave",
        "paternity_leave": "parental_leave",
        "产假": "parental_leave",
        "育儿假": "parental_leave",
        "vacation": "vacation",
        "休假": "vacation",
        "sick_leave": "sick_leave",
        "病假": "sick_leave",
        "unemployed": "unemployed",
        "待业": "unemployed",
        "retired": "retired",
        "退休": "retired",
        "other": "other",
    }
    return aliases.get(value)


def _norm_travel_status(raw: str) -> str | None:
    value = raw.strip().lower().replace("-", "_").replace(" ", "_")
    aliases = {
        "not_traveling": "not_traveling",
        "not_travelling": "not_traveling",
        "未出行": "not_traveling",
        "planned": "planned",
        "计划出行": "planned",
        "traveling": "traveling",
        "travelling": "traveling",
        "出差": "traveling",
        "旅行中": "traveling",
    }
    return aliases.get(value)


def _norm_email(raw: str) -> str | None:
    text = raw.strip().lower()
    if re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", text):
        return text
    return None


def _norm_phone(raw: str) -> str | None:
    text = re.sub(r"\s+", " ", raw.strip())
    digits = re.sub(r"\D", "", text)
    if len(digits) < 7:
        return None
    return text


def _norm_url(raw: str) -> str | None:
    text = raw.strip()
    if not text:
        return None
    if not re.match(r"^[a-z][a-z0-9+.-]*://", text, flags=re.IGNORECASE):
        text = f"https://{text}"
    if re.fullmatch(r"https?://[^\s/$.?#].[^\s]*", text, flags=re.IGNORECASE):
        return text
    return None


def _norm_language(raw: str) -> str | None:
    t = raw.strip().lower()
    if t in {"english", "en", "英语", "英文"}:
        return "english"
    if t in {"mandarin", "chinese", "zh", "中文", "普通话", "汉语"}:
        return "mandarin"
    return _norm_strip(raw)


def _norm_distance_unit(raw: str) -> str | None:
    t = raw.strip().lower()
    if t in {"mile", "miles", "mi", "英里"}:
        return "miles"
    if t in {"kilometer", "kilometers", "kilometre", "kilometres", "km", "公里", "千米"}:
        return "kilometers"
    return None


def _norm_weight_unit(raw: str) -> str | None:
    t = raw.strip().lower()
    if t in {"pound", "pounds", "lb", "lbs", "磅"}:
        return "pounds"
    if t in {"kilogram", "kilograms", "kg", "公斤", "千克"}:
        return "kilograms"
    return None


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
    predicate: str,
    value_type: str,
    cardinality: str,
    sensitivity: str,
    *,
    description: str,
    values: tuple[str, ...] | None = None,
    normalize: Callable[[str], str | None] = _norm_strip,
    object_type: str | None = None,
    subject_types: tuple[str, ...] = (),
    inverse_predicate: str | None = None,
    auto_inverse: bool = False,
) -> PredicateSpec:
    return PredicateSpec(
        predicate=predicate,
        value_type=value_type,
        cardinality=cardinality,
        sensitivity=sensitivity,
        description=description,
        values=values,
        normalize=normalize,
        object_type=object_type,
        subject_types=subject_types,
        inverse_predicate=inverse_predicate,
        auto_inverse=auto_inverse,
    )


def _edge(
    predicate: str,
    cardinality: str,
    object_type: str,
    *,
    description: str,
    sensitivity: str = "normal",
    subject_types: tuple[str, ...] = ("person",),
    inverse_predicate: str | None = None,
    auto_inverse: bool = False,
) -> PredicateSpec:
    return _spec(
        predicate,
        "entity_ref",
        cardinality,
        sensitivity,
        description=description,
        normalize=_norm_passthrough,
        object_type=object_type,
        subject_types=subject_types,
        inverse_predicate=inverse_predicate,
        auto_inverse=auto_inverse,
    )


CURATED_PREDICATES: dict[str, PredicateSpec] = {
    "profile.name": _spec(
        "profile.name",
        "string",
        SINGLE_PROPERTY,
        "normal",
        description="Stable display/full name for a person or organization.",
        subject_types=("person", "organization"),
    ),
    "profile.birth_date": _spec(
        "profile.birth_date",
        "date",
        SINGLE_PROPERTY,
        "private",
        description="Full birth date for a person, stored as YYYY-MM-DD.",
        normalize=_norm_iso_date,
        subject_types=("person",),
    ),
    "profile.nickname": _spec(
        "profile.nickname",
        "string",
        MULTI_LITERAL,
        "normal",
        description="Nickname, short name, or alternate familiar name for a person.",
        subject_types=("person",),
    ),
    "profile.gender": _spec(
        "profile.gender",
        "string",
        SINGLE_PROPERTY,
        "normal",
        description="Gender marker for a person when explicitly stated.",
        values=("male", "female", "other"),
        normalize=_norm_gender,
        subject_types=("person",),
    ),
    "profile.timezone": _spec(
        "profile.timezone",
        "string",
        SINGLE_PROPERTY,
        "normal",
        description="Timezone associated with a person or place.",
        subject_types=("person", "place"),
    ),
    "account.user_id": _spec(
        "account.user_id",
        "string",
        SINGLE_PROPERTY,
        "private",
        description="Internal requester/account id mapped to a person entity.",
        subject_types=("person",),
    ),
    "address.street": _spec(
        "address.street",
        "address",
        SINGLE_PROPERTY,
        "private",
        description="Street address line for a place.",
        subject_types=("place",),
    ),
    "address.city": _spec(
        "address.city",
        "address",
        SINGLE_PROPERTY,
        "normal",
        description="City component of a place address.",
        subject_types=("place",),
    ),
    "address.state": _spec(
        "address.state",
        "address",
        SINGLE_PROPERTY,
        "normal",
        description="State, province, or region component of a place address.",
        subject_types=("place",),
    ),
    "address.zip": _spec(
        "address.zip",
        "address",
        SINGLE_PROPERTY,
        "private",
        description="Postal or ZIP code component of a place address.",
        subject_types=("place",),
    ),
    "address.country": _spec(
        "address.country",
        "address",
        SINGLE_PROPERTY,
        "normal",
        description="Country component of a place address.",
        subject_types=("place",),
    ),
    "place.since": _spec(
        "place.since",
        "date",
        SINGLE_PROPERTY,
        "normal",
        description="Date since which a place relationship or place fact has applied.",
        subject_types=("place",),
    ),
    "contact.phone": _spec(
        "contact.phone",
        "phone",
        MULTI_LITERAL,
        "private",
        description="Phone number for a person, place, or organization.",
        normalize=_norm_phone,
        subject_types=("person", "place", "organization"),
    ),
    "contact.email": _spec(
        "contact.email",
        "email",
        MULTI_LITERAL,
        "private",
        description="Email address for a person, place, or organization.",
        normalize=_norm_email,
        subject_types=("person", "place", "organization"),
    ),
    "contact.website": _spec(
        "contact.website",
        "url",
        MULTI_LITERAL,
        "normal",
        description="Website URL for a person, place, or organization.",
        normalize=_norm_url,
        subject_types=("person", "place", "organization"),
    ),
    "contact.emergency_contact": _edge(
        "contact.emergency_contact",
        MULTI_EDGE,
        "person",
        sensitivity="private",
        description="Emergency contact for a person.",
    ),
    "residence.place": _edge(
        "residence.place",
        SINGLE_EDGE,
        "place",
        description="Primary home/residence place for a person.",
    ),
    "work.organization": _edge(
        "work.organization",
        SINGLE_EDGE,
        "organization",
        description="Organization a person works for.",
    ),
    "work.place": _edge(
        "work.place",
        SINGLE_EDGE,
        "place",
        description="Physical workplace, clinic, office, or work location.",
    ),
    "work.title": _spec(
        "work.title",
        "string",
        SINGLE_PROPERTY,
        "normal",
        description="Job title, role, or position for a person.",
        subject_types=("person",),
    ),
    "work.status": _spec(
        "work.status",
        "string",
        SINGLE_PROPERTY,
        "private",
        description="Current or bounded work/employment status for a person.",
        values=(
            "working",
            "parental_leave",
            "vacation",
            "sick_leave",
            "unemployed",
            "retired",
            "other",
        ),
        normalize=_norm_work_status,
        subject_types=("person",),
    ),
    "presence.expected_daytime_location": _edge(
        "presence.expected_daytime_location",
        SINGLE_EDGE,
        "place",
        sensitivity="private",
        description="Place where a person is expected to be during the daytime.",
        subject_types=("person",),
    ),
    "travel.status": _spec(
        "travel.status",
        "string",
        SINGLE_PROPERTY,
        "private",
        description="Current or scheduled travel status for a person.",
        values=("not_traveling", "planned", "traveling"),
        normalize=_norm_travel_status,
        subject_types=("person",),
    ),
    "healthcare.primary_care_doctor": _edge(
        "healthcare.primary_care_doctor",
        SINGLE_EDGE,
        "person",
        sensitivity="private",
        description="A person's primary care doctor.",
    ),
    "healthcare.pediatrician": _edge(
        "healthcare.pediatrician",
        SINGLE_EDGE,
        "person",
        sensitivity="private",
        description="A child's pediatrician or primary child healthcare provider.",
    ),
    "healthcare.dentist": _edge(
        "healthcare.dentist",
        SINGLE_EDGE,
        "person",
        sensitivity="private",
        description="A person's dentist or primary dental care provider.",
    ),
    "healthcare.pharmacy": _edge(
        "healthcare.pharmacy",
        SINGLE_EDGE,
        "place",
        sensitivity="private",
        description="A person's preferred pharmacy.",
    ),
    "family.spouse": _edge(
        "family.spouse",
        SINGLE_EDGE,
        "person",
        description="Spouse or partner relationship for a person.",
        inverse_predicate="family.spouse",
        auto_inverse=True,
    ),
    "family.parent": _edge(
        "family.parent",
        MULTI_EDGE,
        "person",
        description="Parent relationship from a person to one of their parents.",
        inverse_predicate="family.child",
        auto_inverse=True,
    ),
    "family.child": _edge(
        "family.child",
        MULTI_EDGE,
        "person",
        description="Child relationship from a person to one of their children.",
        inverse_predicate="family.parent",
        auto_inverse=True,
    ),
    "relationship.friend": _edge(
        "relationship.friend",
        MULTI_EDGE,
        "person",
        description="Friend relationship between people.",
    ),
    "relationship.coworker": _edge(
        "relationship.coworker",
        MULTI_EDGE,
        "person",
        description="Coworker or colleague relationship between people.",
    ),
    "relationship.neighbor": _edge(
        "relationship.neighbor",
        MULTI_EDGE,
        "person",
        description="Neighbor relationship between people.",
    ),
    "preferences.temperature_unit": _spec(
        "preferences.temperature_unit",
        "string",
        SINGLE_PROPERTY,
        "normal",
        description="Preferred temperature unit for weather and temperature answers.",
        values=("celsius", "fahrenheit"),
        normalize=_norm_temp_unit,
        subject_types=("person",),
    ),
    "preferences.language": _spec(
        "preferences.language",
        "string",
        SINGLE_PROPERTY,
        "normal",
        description="Preferred assistant or communication language.",
        normalize=_norm_language,
        subject_types=("person",),
    ),
    "preferences.distance_unit": _spec(
        "preferences.distance_unit",
        "string",
        SINGLE_PROPERTY,
        "normal",
        description="Preferred distance unit for routes and distance answers.",
        values=("miles", "kilometers"),
        normalize=_norm_distance_unit,
        subject_types=("person",),
    ),
    "preferences.weight_unit": _spec(
        "preferences.weight_unit",
        "string",
        SINGLE_PROPERTY,
        "normal",
        description="Preferred weight unit for health, shopping, and measurements.",
        values=("pounds", "kilograms"),
        normalize=_norm_weight_unit,
        subject_types=("person",),
    ),
}

# A few non-dotted phrasings the agent might use, grouped by canonical predicate
# so the schema stays readable during review.
PREDICATE_ALIASES_BY_CANONICAL = {
    "profile.name": ["name"],
    "profile.birth_date": [
        "birthday",
        "birthdate",
        "birth date",
        "date of birth",
        "生日",
        # Deprecated input aliases only: never store these as predicates.
        "dob",
        "profile.dob",
        "baby.dob",
    ],
    "profile.gender": ["gender", "sex"],
    "profile.nickname": ["nickname", "nick name", "小名"],
    "profile.timezone": ["timezone"],
    "address.city": ["city"],
    "address.state": ["state"],
    "address.zip": ["zip", "zipcode"],
    "address.street": ["street"],
    "address.country": ["country", "国家"],
    "contact.phone": ["phone", "phone number", "mobile", "cell", "电话", "手机号"],
    "contact.email": ["email", "e-mail", "邮箱", "电子邮件"],
    "contact.website": ["website", "web site", "url", "homepage", "网址", "网站"],
    "contact.emergency_contact": [
        "emergency contact",
        "紧急联系人",
        "emergency_contact",
    ],
    "work.title": ["job title", "title", "role", "position", "职位", "职务"],
    "work.status": ["work status", "employment status", "工作状态"],
    "presence.expected_daytime_location": [
        "expected daytime location",
        "daytime location",
        "白天位置",
    ],
    "travel.status": ["travel status", "trip status", "出行状态", "出差状态"],
    "healthcare.primary_care_doctor": [
        "primary care doctor",
        "primary care physician",
        "pcp",
        "家庭医生",
        "全科医生",
    ],
    "healthcare.pediatrician": ["pediatrician", "儿医"],
    "healthcare.dentist": [
        "dentist",
        "牙医",
        # Deprecated input alias only: prefer healthcare.dentist in stored items.
        "provider.dentist",
    ],
    "healthcare.pharmacy": ["pharmacy", "药房", "药店"],
    "relationship.friend": ["friend", "朋友"],
    "relationship.coworker": ["coworker", "co-worker", "colleague", "collegue", "同事"],
    "relationship.neighbor": ["neighbor", "neighbour", "邻居"],
    "preferences.temperature_unit": ["temperature unit", "units", "temperature_unit"],
    "preferences.language": ["language", "preferred language", "语言", "首选语言"],
    "preferences.distance_unit": ["distance unit", "距离单位"],
    "preferences.weight_unit": ["weight unit", "体重单位", "重量单位"],
}

PREDICATE_ALIASES = {
    alias: predicate
    for predicate, aliases in PREDICATE_ALIASES_BY_CANONICAL.items()
    for alias in aliases
}
