"""Deterministic entity-card description and summary generation.

This is the lightweight V1 substrate for the future knowledge doctor: it can
scan current entity cards, generate stable public summaries, and optionally
persist them. It deliberately avoids LLM calls and sensitive facts.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from nanobot.knowledge.backend import EntityCardResult, KnowledgeBackend
from nanobot.knowledge.models import Entity, utcnow
from nanobot.knowledge.store import KnowledgeStore

_PRIVATE = {"private", "secret"}
_TECHNICAL_ALIASES = {"self", "me", "i", "my", "myself", "我", "我的", "本人"}
_SUMMARY_ALIAS_KEYS = {"profile.nickname"}
_PROPERTY_SUMMARY_SKIP_KEYS = {"profile.name", "profile.nickname"}


@dataclass
class EntityCardGenerationResult:
    """One entity-card generation result for CLI/doctor reporting."""

    entity_id: str
    canonical_name: str
    description_before: str
    description_after: str
    summary_before: str
    summary_after: str
    changed: bool
    written: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "entity_id": self.entity_id,
            "canonical_name": self.canonical_name,
            "description_before": self.description_before,
            "description_after": self.description_after,
            "summary_before": self.summary_before,
            "summary_after": self.summary_after,
            "changed": self.changed,
            "written": self.written,
        }


class EntityCardGenerator:
    """Generate short descriptions and public summaries for entity cards."""

    def __init__(
        self,
        store: KnowledgeStore,
        *,
        summary_max_chars: int = 800,
    ) -> None:
        self._store = store
        self._backend = KnowledgeBackend(store)
        self._summary_max_chars = max(120, summary_max_chars)

    def refresh_all(
        self,
        *,
        write: bool = False,
        entity_id: str | None = None,
        limit: int = 200,
    ) -> list[EntityCardGenerationResult]:
        """Generate cards for every active entity, or one entity when requested."""
        if entity_id:
            entity = self._store.get_entity(entity_id)
            if entity is None:
                return []
            card = self._backend.get_entity_card(
                entity_id=entity_id,
                include_sensitive=False,
                item_limit=500,
            )
            if card is None:
                return []
            return [self.refresh_card(entity, card, write=write)]

        entities = self._store.search_entities(limit=max(limit, 1))
        cards_by_id = {
            card.entity.entity_id: card
            for card in self._backend.list_entity_cards(
                include_sensitive=False,
                limit=max(limit, 1),
                item_limit=max(limit * 20, 200),
            )
        }
        results: list[EntityCardGenerationResult] = []
        for entity in entities:
            card = cards_by_id.get(entity.id)
            if card is None:
                card = self._backend.get_entity_card(
                    entity_id=entity.id,
                    include_sensitive=False,
                    item_limit=500,
                )
            if card is None:
                continue
            results.append(self.refresh_card(entity, card, write=write))
        return results

    def refresh_card(
        self,
        entity: Entity,
        card: EntityCardResult,
        *,
        write: bool = False,
    ) -> EntityCardGenerationResult:
        """Generate one entity's description and summary, optionally persisting it."""
        description_before = entity.description
        summary_before = entity.summary
        description_after = self._generate_description(entity, card)
        summary_after = self._generate_summary(entity, card)
        changed = (
            description_after != description_before
            or summary_after != summary_before
        )
        if write and changed:
            entity.description = description_after
            entity.summary = summary_after
            entity.summary_updated_at = utcnow()
            entity.summary_source_change_id = None
            if entity.metadata.get("description_source") != "provided":
                entity.metadata["description_source"] = "generated"
            entity.metadata["summary_source"] = "deterministic:v1"
            self._store.upsert_entity(entity)

        return EntityCardGenerationResult(
            entity_id=entity.id,
            canonical_name=entity.canonical_name,
            description_before=description_before,
            description_after=description_after,
            summary_before=summary_before,
            summary_after=summary_after,
            changed=changed,
            written=write and changed,
        )

    def _generate_description(self, entity: Entity, card: EntityCardResult) -> str:
        if (
            entity.metadata.get("description_source") == "provided"
            and entity.description
        ):
            return entity.description
        name = self._entity_name(entity)
        role = self._entity_role(entity, card)
        return f"{name}, {role}."

    def _generate_summary(self, entity: Entity, card: EntityCardResult) -> str:
        name = self._entity_name(entity)
        sentences = [f"{name} is a {self._entity_role(entity, card)}."]

        alias_text = self._alias_summary(entity, card)
        if alias_text:
            sentences.append(alias_text)

        property_text = self._property_summary(card)
        if property_text:
            sentences.append(property_text)

        relation_text = self._relation_summary(card)
        if relation_text:
            sentences.append(relation_text)

        summary = " ".join(sentences)
        if len(summary) <= self._summary_max_chars:
            return summary
        return summary[: self._summary_max_chars - 1].rstrip() + "…"

    def _entity_role(self, entity: Entity, card: EntityCardResult) -> str:
        if entity.entity_type == "person":
            outgoing = {r.relation_type for r in card.outgoing_relations}
            incoming = {r.relation_type for r in card.incoming_relations}
            if "family.parent" in outgoing or "family.child" in incoming:
                parents = [
                    *self._relation_object_names(card, "family.parent"),
                    *self._relation_subject_names(card, "family.child"),
                ]
                return self._role_with_names("child of", parents, "family child")
            if "family.child" in outgoing or "family.parent" in incoming:
                children = [
                    *self._relation_object_names(card, "family.child"),
                    *self._relation_subject_names(card, "family.parent"),
                ]
                return self._role_with_names("parent of", children, "family parent")
            if "family.spouse" in outgoing or "family.spouse" in incoming:
                spouses = [
                    *self._relation_object_names(card, "family.spouse"),
                    *self._relation_subject_names(card, "family.spouse"),
                ]
                return self._role_with_names("spouse of", spouses, "family spouse")
            if any(r.relation_type.startswith("healthcare.") for r in card.incoming_relations):
                patients = [
                    self._entity_result_name(relation.subject)
                    for relation in card.incoming_relations
                    if relation.relation_type.startswith("healthcare.")
                ]
                return self._role_with_names(
                    "healthcare provider for",
                    patients,
                    "healthcare provider",
                )
            return "person"
        if entity.entity_type == "place":
            incoming = {r.relation_type for r in card.incoming_relations}
            if "residence.place" in incoming:
                residents = self._relation_subject_names(card, "residence.place")
                return self._role_with_names(
                    "residence place for",
                    residents,
                    "residence place",
                )
            if "work.place" in incoming:
                workers = self._relation_subject_names(card, "work.place")
                return self._role_with_names("workplace for", workers, "workplace")
            if "healthcare.pharmacy" in incoming:
                people = self._relation_subject_names(card, "healthcare.pharmacy")
                return self._role_with_names("pharmacy for", people, "pharmacy")
            return "place"
        if entity.entity_type == "organization":
            incoming = {r.relation_type for r in card.incoming_relations}
            if "work.organization" in incoming:
                workers = self._relation_subject_names(card, "work.organization")
                return self._role_with_names(
                    "work organization for",
                    workers,
                    "work organization",
                )
            return "organization"
        return entity.entity_type or "entity"

    def _alias_summary(self, entity: Entity, card: EntityCardResult) -> str:
        name = self._entity_name(entity)
        aliases = [
            alias for alias in self._dedupe_names([
                *entity.aliases,
                *self._summary_alias_values(card),
            ])
            if alias.lower() != name.lower() and alias.lower() not in _TECHNICAL_ALIASES
        ]
        if not aliases:
            return ""
        return f"Also known as {self._format_names(aliases)}."

    def _property_summary(self, card: EntityCardResult) -> str:
        properties = [
            item for item in card.properties
            if item.sensitivity not in _PRIVATE
        ]
        if not properties:
            return ""
        parts: list[str] = []
        for item in sorted(properties, key=lambda p: p.key):
            if item.key in _PROPERTY_SUMMARY_SKIP_KEYS:
                continue
            label = self._property_label(item.key)
            value = self._format_value(item.value)
            if not value:
                continue
            parts.append(f"{label}: {value}")
        if not parts:
            return ""
        return "Known public properties: " + "; ".join(parts) + "."

    def _relation_summary(self, card: EntityCardResult) -> str:
        relations = [
            item for item in card.outgoing_relations
            if item.sensitivity not in _PRIVATE
        ]
        if not relations:
            return ""
        parts: list[str] = []
        for item in sorted(relations, key=lambda r: r.relation_type):
            target = item.object_entity.canonical_name if item.object_entity else ""
            target = target or item.object_entity_id
            parts.append(f"{self._relation_label(item.relation_type)}: {target}")
        return "Known public relations: " + "; ".join(parts) + "."

    @staticmethod
    def _entity_name(entity: Entity) -> str:
        return entity.canonical_name or (entity.aliases[0] if entity.aliases else entity.id)

    @staticmethod
    def _summary_alias_values(card: EntityCardResult) -> list[str]:
        return [
            str(item.value)
            for item in card.properties
            if item.key in _SUMMARY_ALIAS_KEYS
            and item.sensitivity not in _PRIVATE
            and str(item.value).strip()
        ]

    @classmethod
    def _relation_object_names(
        cls,
        card: EntityCardResult,
        relation_type: str,
    ) -> list[str]:
        return [
            cls._entity_result_name(relation.object_entity) or relation.object_entity_id
            for relation in card.outgoing_relations
            if relation.relation_type == relation_type
        ]

    @classmethod
    def _relation_subject_names(
        cls,
        card: EntityCardResult,
        relation_type: str,
    ) -> list[str]:
        return [
            cls._entity_result_name(relation.subject) or relation.subject_entity_id
            for relation in card.incoming_relations
            if relation.relation_type == relation_type
        ]

    @staticmethod
    def _entity_result_name(entity: Any | None) -> str:
        if entity is None:
            return ""
        aliases = getattr(entity, "aliases", []) or []
        return str(getattr(entity, "canonical_name", "") or (aliases[0] if aliases else ""))

    @classmethod
    def _role_with_names(
        cls,
        prefix: str,
        names: list[str],
        fallback: str,
    ) -> str:
        clean_names = cls._dedupe_names(names)
        if not clean_names:
            return fallback
        return f"{prefix} {cls._format_names(clean_names)}"

    @staticmethod
    def _dedupe_names(names: list[str]) -> list[str]:
        result: list[str] = []
        seen: set[str] = set()
        for name in names:
            clean = str(name or "").strip()
            if not clean:
                continue
            key = clean.lower()
            if key in seen:
                continue
            seen.add(key)
            result.append(clean)
        return result

    @staticmethod
    def _format_names(names: list[str]) -> str:
        if len(names) <= 2:
            return " and ".join(names)
        return ", ".join(names[:-1]) + f", and {names[-1]}"

    @staticmethod
    def _property_label(key: str) -> str:
        labels = {
            "profile.name": "name",
            "profile.nickname": "nickname",
            "profile.gender": "gender",
            "profile.timezone": "timezone",
            "address.city": "city",
            "address.state": "state",
            "address.country": "country",
            "contact.website": "website",
            "work.title": "work title",
            "preferences.temperature_unit": "temperature unit",
            "preferences.language": "language",
            "preferences.distance_unit": "distance unit",
            "preferences.weight_unit": "weight unit",
        }
        return labels.get(key, key)

    @staticmethod
    def _relation_label(key: str) -> str:
        labels = {
            "family.child": "child",
            "family.parent": "parent",
            "family.spouse": "spouse",
            "relationship.friend": "friend",
            "relationship.coworker": "coworker",
            "relationship.neighbor": "neighbor",
            "residence.place": "residence",
            "work.organization": "work organization",
            "work.place": "workplace",
        }
        return labels.get(key, key)

    @staticmethod
    def _format_value(value: Any) -> str:
        if value is None:
            return ""
        if isinstance(value, (list, tuple)):
            return ", ".join(str(item) for item in value if str(item).strip())
        return str(value).strip()
