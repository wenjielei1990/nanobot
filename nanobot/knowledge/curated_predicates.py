"""Curated knowledge predicate definitions.

This file is intentionally data-heavy: reviewing the supported knowledge schema
should not require reading resolver/storage logic. ``predicates.py`` imports
these definitions and owns runtime resolution helpers.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from typing import Any, Callable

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
    examples: tuple[str, ...] = ()
    values: tuple[str, ...] | None = None  # enum of allowed values, if any
    normalize: Callable[[str], Any | None] = lambda v: v.strip()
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
    if t in {
        "kilometer",
        "kilometers",
        "kilometre",
        "kilometres",
        "km",
        "公里",
        "千米",
    }:
        return "kilometers"
    return None


def _norm_weight_unit(raw: str) -> str | None:
    t = raw.strip().lower()
    if t in {"pound", "pounds", "lb", "lbs", "磅"}:
        return "pounds"
    if t in {"kilogram", "kilograms", "kg", "公斤", "千克"}:
        return "kilograms"
    return None


def _norm_nonnegative_number(raw: str) -> int | float | None:
    text = raw.strip().replace(",", "").replace("_", "")
    if not re.fullmatch(r"\d+(?:\.\d+)?", text):
        return None
    value = float(text) if "." in text else int(text)
    return value if value >= 0 else None


def _norm_vehicle_model_year(raw: str) -> int | None:
    text = raw.strip()
    if not re.fullmatch(r"\d{4}", text):
        return None
    year = int(text)
    return year if 1886 <= year <= 2100 else None


def _norm_vehicle_plate(raw: str) -> str | None:
    text = re.sub(r"\s+", " ", raw.strip().upper())
    if not text or len(text) > 24 or not any(char.isalnum() for char in text):
        return None
    return text


def _norm_vehicle_vin(raw: str) -> str | None:
    text = re.sub(r"[\s-]+", "", raw.strip().upper())
    return text if re.fullmatch(r"[A-HJ-NPR-Z0-9]{17}", text) else None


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
    examples: tuple[str, ...] = (),
    values: tuple[str, ...] | None = None,
    normalize: Callable[[str], Any | None] = _norm_strip,
    inverse_predicate: str | None = None,
    auto_inverse: bool = False,
) -> PredicateSpec:
    return PredicateSpec(
        predicate=predicate,
        value_type=value_type,
        cardinality=cardinality,
        sensitivity=sensitivity,
        description=description,
        examples=examples,
        values=values,
        normalize=normalize,
        inverse_predicate=inverse_predicate,
        auto_inverse=auto_inverse,
    )


def _edge(
    predicate: str,
    cardinality: str,
    *,
    description: str,
    examples: tuple[str, ...] = (),
    sensitivity: str = "normal",
    inverse_predicate: str | None = None,
    auto_inverse: bool = False,
) -> PredicateSpec:
    return _spec(
        predicate,
        "entity_ref",
        cardinality,
        sensitivity,
        description=description,
        examples=examples,
        normalize=_norm_passthrough,
        inverse_predicate=inverse_predicate,
        auto_inverse=auto_inverse,
    )


CURATED_PREDICATES: dict[str, PredicateSpec] = {
    "profile.name": _spec(
        "profile.name",
        "string",
        SINGLE_PROPERTY,
        "normal",
        description="Stable display or full name associated with an entity.",
    ),
    "profile.birth_date": _spec(
        "profile.birth_date",
        "date",
        SINGLE_PROPERTY,
        "private",
        description="Full birth date for a person, stored as YYYY-MM-DD.",
        normalize=_norm_iso_date,
    ),
    "profile.nickname": _spec(
        "profile.nickname",
        "string",
        MULTI_LITERAL,
        "normal",
        description="Nickname, short name, or alternate familiar name for an entity.",
    ),
    "profile.gender": _spec(
        "profile.gender",
        "string",
        SINGLE_PROPERTY,
        "normal",
        description="Gender marker for a person when explicitly stated.",
        values=("male", "female", "other"),
        normalize=_norm_gender,
    ),
    "profile.timezone": _spec(
        "profile.timezone",
        "string",
        SINGLE_PROPERTY,
        "normal",
        description="Timezone associated with an entity.",
    ),
    "account.user_id": _spec(
        "account.user_id",
        "string",
        SINGLE_PROPERTY,
        "private",
        description="Internal requester or account id mapped to an entity.",
    ),
    "address.street": _spec(
        "address.street",
        "address",
        SINGLE_PROPERTY,
        "private",
        description="Street address line associated with an entity.",
    ),
    "address.city": _spec(
        "address.city",
        "address",
        SINGLE_PROPERTY,
        "normal",
        description="City component of an entity's address.",
    ),
    "address.state": _spec(
        "address.state",
        "address",
        SINGLE_PROPERTY,
        "normal",
        description="State, province, or region component of an entity's address.",
    ),
    "address.zip": _spec(
        "address.zip",
        "address",
        SINGLE_PROPERTY,
        "private",
        description="Postal or ZIP code component of an entity's address.",
    ),
    "address.country": _spec(
        "address.country",
        "address",
        SINGLE_PROPERTY,
        "normal",
        description="Country component of an entity's address.",
    ),
    "place.since": _spec(
        "place.since",
        "date",
        SINGLE_PROPERTY,
        "normal",
        description="Date since which a place relationship or location fact has applied.",
    ),
    "contact.phone": _spec(
        "contact.phone",
        "phone",
        MULTI_LITERAL,
        "private",
        description="Phone number for a person, place, or organization.",
        normalize=_norm_phone,
    ),
    "contact.email": _spec(
        "contact.email",
        "email",
        MULTI_LITERAL,
        "private",
        description="Email address for a person, place, or organization.",
        normalize=_norm_email,
    ),
    "contact.website": _spec(
        "contact.website",
        "url",
        MULTI_LITERAL,
        "normal",
        description="Website URL for a person, place, or organization.",
        normalize=_norm_url,
    ),
    "contact.emergency_contact": _edge(
        "contact.emergency_contact",
        MULTI_EDGE,
        sensitivity="private",
        description="Relation from an entity to an emergency contact entity.",
        examples=("person(self) -> person(emergency_contact)",),
    ),
    "residence.place": _edge(
        "residence.place",
        SINGLE_EDGE,
        description="Relation from a resident entity to the entity representing where it lives.",
        examples=("person(self) -> place(home)", "animal(pet) -> place(home)"),
    ),
    "work.organization": _edge(
        "work.organization",
        SINGLE_EDGE,
        description="Relation from an entity to the organization it works for.",
        examples=("person(self) -> organization(employer)",),
    ),
    "work.place": _edge(
        "work.place",
        SINGLE_EDGE,
        description="Relation from an entity to its physical workplace or work location.",
        examples=("person(self) -> place(office)",),
    ),
    "work.title": _spec(
        "work.title",
        "string",
        SINGLE_PROPERTY,
        "normal",
        description="Job title, role, or position associated with an entity.",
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
    ),
    "presence.expected_daytime_location": _edge(
        "presence.expected_daytime_location",
        SINGLE_EDGE,
        sensitivity="private",
        description="Relation from an entity to another entity representing its expected daytime location.",
        examples=(
            "person(self) -> place(home)",
            "person(self) -> organization(office)",
        ),
    ),
    "travel.status": _spec(
        "travel.status",
        "string",
        SINGLE_PROPERTY,
        "private",
        description="Current or scheduled travel status for a person.",
        values=("not_traveling", "planned", "traveling"),
        normalize=_norm_travel_status,
    ),
    "healthcare.primary_care_doctor": _edge(
        "healthcare.primary_care_doctor",
        SINGLE_EDGE,
        sensitivity="private",
        description="Relation from a patient entity to its primary care provider entity.",
    ),
    "healthcare.pediatrician": _edge(
        "healthcare.pediatrician",
        SINGLE_EDGE,
        sensitivity="private",
        description="Relation from a child or patient entity to its pediatrician entity.",
    ),
    "healthcare.dentist": _edge(
        "healthcare.dentist",
        SINGLE_EDGE,
        sensitivity="private",
        description="Relation from a patient entity to its dentist entity.",
    ),
    "healthcare.pharmacy": _edge(
        "healthcare.pharmacy",
        SINGLE_EDGE,
        sensitivity="private",
        description="Relation from an entity to its preferred pharmacy entity.",
    ),
    "family.spouse": _edge(
        "family.spouse",
        SINGLE_EDGE,
        description="Spouse or partner relation between entities.",
        inverse_predicate="family.spouse",
        auto_inverse=True,
    ),
    "family.parent": _edge(
        "family.parent",
        MULTI_EDGE,
        description="Parent relation from an entity to one of its parents.",
        inverse_predicate="family.child",
        auto_inverse=True,
    ),
    "family.child": _edge(
        "family.child",
        MULTI_EDGE,
        description="Child relation from an entity to one of its children.",
        inverse_predicate="family.parent",
        auto_inverse=True,
    ),
    "relationship.friend": _edge(
        "relationship.friend",
        MULTI_EDGE,
        description="Friend relation between entities.",
    ),
    "relationship.coworker": _edge(
        "relationship.coworker",
        MULTI_EDGE,
        description="Coworker or colleague relation between entities.",
    ),
    "relationship.neighbor": _edge(
        "relationship.neighbor",
        MULTI_EDGE,
        description="Neighbor relation between entities.",
    ),
    "vehicle.make": _spec(
        "vehicle.make",
        "string",
        SINGLE_PROPERTY,
        "normal",
        description="Manufacturer or make of a vehicle, such as Toyota or Ford.",
        examples=('vehicle(family_car) vehicle.make = "Toyota"',),
    ),
    "vehicle.model": _spec(
        "vehicle.model",
        "string",
        SINGLE_PROPERTY,
        "normal",
        description="Model designation of a vehicle, such as RAV4 or Model Y.",
        examples=('vehicle(family_car) vehicle.model = "RAV4"',),
    ),
    "vehicle.model_year": _spec(
        "vehicle.model_year",
        "number",
        SINGLE_PROPERTY,
        "normal",
        description="Four-digit model year of a vehicle.",
        examples=("vehicle(family_car) vehicle.model_year = 2024",),
        normalize=_norm_vehicle_model_year,
    ),
    "vehicle.color": _spec(
        "vehicle.color",
        "string",
        SINGLE_PROPERTY,
        "normal",
        description="Exterior color of a vehicle.",
        examples=('vehicle(family_car) vehicle.color = "blue"',),
    ),
    "vehicle.odometer": _spec(
        "vehicle.odometer",
        "number",
        SINGLE_PROPERTY,
        "normal",
        description=(
            "Current non-negative odometer reading of a vehicle; a newer reading "
            "supersedes the active value while preserving history. Store its unit "
            "separately in vehicle.odometer_unit."
        ),
        examples=("vehicle(family_car) vehicle.odometer = 42100",),
        normalize=_norm_nonnegative_number,
    ),
    "vehicle.odometer_unit": _spec(
        "vehicle.odometer_unit",
        "string",
        SINGLE_PROPERTY,
        "normal",
        description="Distance unit used by a vehicle's odometer reading.",
        examples=('vehicle(family_car) vehicle.odometer_unit = "miles"',),
        values=("miles", "kilometers"),
        normalize=_norm_distance_unit,
    ),
    "vehicle.license_plate": _spec(
        "vehicle.license_plate",
        "string",
        SINGLE_PROPERTY,
        "private",
        description="Current registration or license plate assigned to a vehicle.",
        examples=('vehicle(family_car) vehicle.license_plate = "ABC 123"',),
        normalize=_norm_vehicle_plate,
    ),
    "vehicle.vin": _spec(
        "vehicle.vin",
        "string",
        SINGLE_PROPERTY,
        "private",
        description="Seventeen-character vehicle identification number (VIN).",
        examples=('vehicle(family_car) vehicle.vin = "1HGCM82633A004352"',),
        normalize=_norm_vehicle_vin,
    ),
    "preferences.temperature_unit": _spec(
        "preferences.temperature_unit",
        "string",
        SINGLE_PROPERTY,
        "normal",
        description="Preferred temperature unit for weather and temperature answers.",
        values=("celsius", "fahrenheit"),
        normalize=_norm_temp_unit,
    ),
    "preferences.language": _spec(
        "preferences.language",
        "string",
        SINGLE_PROPERTY,
        "normal",
        description="Preferred assistant or communication language.",
        normalize=_norm_language,
    ),
    "preferences.distance_unit": _spec(
        "preferences.distance_unit",
        "string",
        SINGLE_PROPERTY,
        "normal",
        description="Preferred distance unit for routes and distance answers.",
        values=("miles", "kilometers"),
        normalize=_norm_distance_unit,
    ),
    "preferences.weight_unit": _spec(
        "preferences.weight_unit",
        "string",
        SINGLE_PROPERTY,
        "normal",
        description="Preferred weight unit for health, shopping, and measurements.",
        values=("pounds", "kilograms"),
        normalize=_norm_weight_unit,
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
    "vehicle.make": [
        "vehicle make",
        "car make",
        "vehicle manufacturer",
        "车辆品牌",
        "汽车品牌",
        "厂牌",
    ],
    "vehicle.model": ["vehicle model", "car model", "车型", "车辆型号"],
    "vehicle.model_year": [
        "vehicle year",
        "model year",
        "car year",
        "车辆年份",
        "年款",
    ],
    "vehicle.color": ["vehicle color", "car color", "车身颜色", "车辆颜色"],
    "vehicle.odometer": [
        "odometer",
        "odometer reading",
        "vehicle mileage",
        "car mileage",
        "行驶里程",
        "里程数",
    ],
    "vehicle.odometer_unit": [
        "odometer unit",
        "mileage unit",
        "里程单位",
    ],
    "vehicle.license_plate": [
        "license plate",
        "plate number",
        "registration plate",
        "车牌",
        "车牌号",
    ],
    "vehicle.vin": [
        "vin",
        "vehicle identification number",
        "车辆识别码",
        "车架号",
    ],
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
