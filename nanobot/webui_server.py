"""Local static server and upload staging endpoint for the debug web UI."""

from __future__ import annotations

import argparse
import json
import mimetypes
import os
import tempfile
from dataclasses import asdict, is_dataclass
from datetime import datetime
from functools import partial
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Mapping
from urllib.parse import parse_qs, unquote, urlparse
from uuid import uuid4

from memstore.store import MemStore

from nanobot.agent.context import DefaultContextAssembler
from nanobot.config.loader import get_config_path, load_config
from nanobot.core.json_trace_store import JsonTraceStore
from nanobot.core.turn_compression_trace_store import TurnCompressionTraceStore
from nanobot.utils.helpers import get_data_path
from nanobot.voice.utils import AUDIO_SUFFIXES

MAX_UPLOAD_BYTES = 10 * 1024 * 1024
MAX_AUDIO_BYTES = 25 * 1024 * 1024
USER_DATA_DIR = get_data_path() / ".user_data"
DEFAULT_UPLOAD_DIR = get_data_path() / "debug_uploads"
ALLOWED_IMAGE_TYPES: Mapping[str, str] = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/gif": ".gif",
    "image/webp": ".webp",
}
_AUDIO_SUFFIX_MAP: Mapping[str, str] = {
    "audio/webm": ".webm",
    "audio/mp4": ".mp4",
    "audio/mpeg": ".mp3",
    "audio/mp3": ".mp3",
    "audio/wav": ".wav",
    "audio/ogg": ".ogg",
    "audio/x-m4a": ".m4a",
    "audio/m4a": ".m4a",
}
_AUDIO_EXTENSIONS = AUDIO_SUFFIXES
_SENSITIVE_KEY_MARKERS = (
    "api_key",
    "apikey",
    "token",
    "secret",
    "password",
    "authorization",
)


def _json_safe(value):
    """Return a JSON-friendly representation for debug payloads."""
    if is_dataclass(value):
        return asdict(value)
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_json_safe(v) for v in value]
    if isinstance(value, tuple):
        return [_json_safe(v) for v in value]
    if isinstance(value, set):
        return sorted(_json_safe(v) for v in value)
    return value


def _detect_suffix(filename: str | None, content_type: str) -> str:
    if filename:
        suffix = Path(filename).suffix.lower()
        if suffix:
            return suffix
    return (
        ALLOWED_IMAGE_TYPES.get(content_type)
        or mimetypes.guess_extension(content_type)
        or ".bin"
    )


def _user_data_dir(media_type: str, session_id: str | None) -> Path:
    """Return the persistent user_data directory for a given media type and session."""
    subdir = session_id if session_id else "session-unknown"
    return USER_DATA_DIR / media_type / subdir


def _timestamped_filename(suffix: str) -> str:
    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    return f"{ts}-{uuid4().hex[:8]}{suffix}"


def stage_upload(
    *,
    filename: str | None,
    content_type: str,
    body: bytes,
    upload_dir: Path,
    session_id: str | None = None,
) -> Path:
    """Persist an uploaded image and return its absolute path."""
    if content_type not in ALLOWED_IMAGE_TYPES:
        raise ValueError(f"Unsupported content type: {content_type}")
    if not body:
        raise ValueError("Empty upload body")
    if len(body) > MAX_UPLOAD_BYTES:
        raise ValueError("Upload exceeds size limit")

    dest_dir = _user_data_dir("images", session_id)
    dest_dir.mkdir(parents=True, exist_ok=True)
    suffix = _detect_suffix(filename, content_type)
    staged_path = dest_dir / _timestamped_filename(suffix)
    staged_path.write_bytes(body)
    return staged_path.resolve()


def stage_audio(
    *,
    content_type: str,
    body: bytes,
    session_id: str | None = None,
) -> Path:
    """Persist an uploaded audio file and return its absolute path."""
    if content_type not in _AUDIO_SUFFIX_MAP:
        raise ValueError(f"Unsupported audio type: {content_type}")
    if not body:
        raise ValueError("Empty audio body")
    if len(body) > MAX_AUDIO_BYTES:
        raise ValueError("Audio exceeds size limit (max 25 MB)")

    dest_dir = _user_data_dir("voice", session_id)
    dest_dir.mkdir(parents=True, exist_ok=True)
    suffix = _AUDIO_SUFFIX_MAP[content_type]
    staged_path = dest_dir / _timestamped_filename(suffix)
    staged_path.write_bytes(body)
    return staged_path.resolve()


def _is_sensitive_key(key: str) -> bool:
    lowered = key.strip().lower().replace("-", "").replace(" ", "")
    return any(marker in lowered for marker in _SENSITIVE_KEY_MARKERS)


def _redact_sensitive(value: object, *, parent_key: str | None = None) -> object:
    if parent_key and _is_sensitive_key(parent_key):
        return "[redacted]" if value not in ("", None) else value
    if isinstance(value, dict):
        return {
            key: _redact_sensitive(item, parent_key=key) for key, item in value.items()
        }
    if isinstance(value, list):
        return [_redact_sensitive(item, parent_key=parent_key) for item in value]
    return value


def load_settings_payload(
    *,
    config_path: Path | None = None,
    workspace_path: Path | None = None,
    bootstrap_files: list[str] | None = None,
) -> dict[str, object]:
    """Load read-only settings payload for the local debug UI."""
    resolved_config_path = (config_path or get_config_path()).expanduser().resolve()
    config = load_config(resolved_config_path)
    workspace = (workspace_path or config.workspace_path).expanduser().resolve()

    files: list[dict[str, object]] = []
    for filename in bootstrap_files or DefaultContextAssembler.BOOTSTRAP_FILES:
        file_path = workspace / filename
        exists = file_path.exists()
        files.append(
            {
                "name": filename,
                "path": str(file_path),
                "exists": exists,
                "content": file_path.read_text(encoding="utf-8") if exists else "",
            }
        )

    config_data = config.model_dump(by_alias=True)
    return {
        "config_path": str(resolved_config_path),
        "config_exists": resolved_config_path.exists(),
        "workspace_path": str(workspace),
        "config": _redact_sensitive(config_data),
        "bootstrap_files": files,
    }


def _serialize_knowledge_entity(entity) -> dict[str, object]:
    """Render an entity row for the local debug UI."""
    return {
        "entity_id": entity.id,
        "entity_type": entity.entity_type,
        "canonical_name": entity.canonical_name,
        "aliases": list(entity.aliases),
        "description": entity.description,
        "summary": entity.summary,
        "tags": list(entity.tags),
        "status": entity.status,
        "namespace_id": entity.namespace_id,
        "owner_user_id": entity.owner_user_id,
        "source_turn_id": entity.source_turn_id,
        "source_item_id": entity.source_item_id,
        "metadata": dict(entity.metadata),
        "created_at": entity.created_at,
        "updated_at": entity.updated_at,
    }


def _serialize_knowledge_property(
    item, entity_by_id: dict[str, object]
) -> dict[str, object]:
    """Render a current entity property with ids and human labels separated."""
    subject = entity_by_id.get(item.subject_entity_id)
    subject_label = getattr(subject, "canonical_name", "") if subject else ""
    return {
        "item_id": item.id,
        "property_id": item.id,
        "entity_id": item.subject_entity_id,
        "entity_label": subject_label,
        "entity_name": subject_label,
        "key": item.predicate,
        "slot_key": item.slot_key,
        "value": item.value,
        "value_type": item.value_type,
        "confidence": item.confidence,
        "sensitivity": item.sensitivity,
        "status": item.status,
        "namespace_id": item.namespace_id,
        "owner_user_id": item.owner_user_id,
        "source_turn_id": item.source_turn_id,
        "source_item_id": item.source_item_id,
        "supersedes_item_id": item.supersedes_item_id,
        "valid_from": item.valid_from,
        "valid_to": item.valid_to,
        "metadata": dict(item.metadata),
        "created_at": item.created_at,
        "updated_at": item.updated_at,
    }


def _serialize_knowledge_relation(
    item, entity_by_id: dict[str, object]
) -> dict[str, object]:
    """Render a current relation edge with ids and human labels separated."""
    subject = entity_by_id.get(item.subject_entity_id)
    object_entity = (
        entity_by_id.get(item.object_entity_id) if item.object_entity_id else None
    )
    subject_label = getattr(subject, "canonical_name", "") if subject else ""
    object_label = getattr(object_entity, "canonical_name", "") if object_entity else ""
    return {
        "item_id": item.id,
        "relation_id": item.id,
        "subject_entity_id": item.subject_entity_id,
        "subject_label": subject_label,
        "subject_name": subject_label,
        "relation_type": item.predicate,
        "slot_key": item.slot_key,
        "object_entity_id": item.object_entity_id,
        "object_label": object_label,
        "object_name": object_label,
        "confidence": item.confidence,
        "sensitivity": item.sensitivity,
        "status": item.status,
        "namespace_id": item.namespace_id,
        "owner_user_id": item.owner_user_id,
        "source_turn_id": item.source_turn_id,
        "source_item_id": item.source_item_id,
        "supersedes_item_id": item.supersedes_item_id,
        "valid_from": item.valid_from,
        "valid_to": item.valid_to,
        "metadata": dict(item.metadata),
        "created_at": item.created_at,
        "updated_at": item.updated_at,
    }


def _serialize_temporal_override(
    override,
    entity_by_id: dict[str, object],
    *,
    include_sensitive: bool,
    as_of: str,
) -> dict[str, object]:
    """Render one retained temporal row with an Inspect-only lifecycle status."""
    subject = entity_by_id.get(override.subject_entity_id)
    object_entity = (
        entity_by_id.get(override.object_entity_id)
        if override.object_entity_id
        else None
    )
    sensitive = override.sensitivity in {"private", "secret"}
    redacted = sensitive and not include_sensitive
    if as_of < override.effective_from:
        temporal_status = "scheduled"
    elif as_of < override.effective_to:
        temporal_status = "active"
    else:
        temporal_status = "expired"
    return {
        "override_id": override.id,
        "kind": override.kind,
        "temporal_status": temporal_status,
        "subject_entity_id": override.subject_entity_id,
        "subject_label": getattr(subject, "canonical_name", "") if subject else "",
        "predicate": override.predicate,
        "slot_key": override.slot_key,
        "value": "[redacted]" if redacted else override.value,
        "object_entity_id": (
            "[redacted]"
            if redacted and override.object_entity_id
            else override.object_entity_id
        ),
        "object_label": (
            "[redacted]"
            if redacted and override.object_entity_id
            else getattr(object_entity, "canonical_name", "")
            if object_entity
            else ""
        ),
        "effective_from": override.effective_from,
        "effective_to": override.effective_to,
        "sensitivity": override.sensitivity,
        "redacted": redacted,
        "namespace_id": override.namespace_id,
        "owner_user_id": override.owner_user_id,
        "source_turn_id": override.source_turn_id,
        "source_item_id": override.source_item_id,
        "created_at": override.created_at,
        "updated_at": override.updated_at,
    }


def _serialize_knowledge_predicate(predicate) -> dict[str, object]:
    """Render a predicate registry row for the local debug UI."""
    return {
        "predicate": predicate.predicate,
        "namespace_id": predicate.namespace_id,
        "tier": predicate.tier,
        "owner_user_id": predicate.owner_user_id,
        "value_type": predicate.value_type,
        "cardinality": predicate.cardinality,
        "default_sensitivity": predicate.default_sensitivity,
        "values": list(predicate.values),
        "aliases": list(predicate.aliases),
        "description": predicate.description,
        "examples": list(predicate.examples),
        "inverse_predicate": predicate.inverse_predicate,
        "auto_inverse": predicate.auto_inverse,
        "created_at": predicate.created_at,
        "source_turn_id": predicate.source_turn_id,
    }


def _serialize_knowledge_entity_type(entity_type) -> dict[str, object]:
    """Render an entity type registry row for the local debug UI."""
    return {
        "entity_type": entity_type.entity_type,
        "namespace_id": entity_type.namespace_id,
        "tier": entity_type.tier,
        "owner_user_id": entity_type.owner_user_id,
        "description": entity_type.description,
        "aliases": list(entity_type.aliases),
        "status": entity_type.status,
        "source_turn_id": entity_type.source_turn_id,
        "source_item_id": entity_type.source_item_id,
        "created_at": entity_type.created_at,
    }


def _knowledge_change_snapshot(snapshot, *, include_sensitive: bool) -> object:
    """Render a changelog snapshot, redacting sensitive values by default."""
    if not isinstance(snapshot, dict):
        return snapshot
    sensitivity = str(snapshot.get("sensitivity") or "")
    if include_sensitive or sensitivity not in {"private", "secret"}:
        return dict(snapshot)
    redacted = dict(snapshot)
    if "value" in redacted:
        redacted["value"] = "[redacted]"
    if "value_json" in redacted:
        redacted["value_json"] = "[redacted]"
    if "object_entity_id" in redacted:
        redacted["object_entity_id"] = "[redacted]"
    redacted["redacted"] = True
    return redacted


def _serialize_knowledge_change(
    change, *, include_sensitive: bool
) -> dict[str, object]:
    """Render one append-only knowledge change row for the local debug UI."""
    return {
        "change_id": change.id,
        "target_type": change.target_type,
        "target_id": change.target_id,
        "operation": change.operation,
        "key": change.key,
        "reason": change.reason,
        "before": _knowledge_change_snapshot(
            change.before,
            include_sensitive=include_sensitive,
        ),
        "after": _knowledge_change_snapshot(
            change.after,
            include_sensitive=include_sensitive,
        ),
        "source_turn_id": change.source_turn_id,
        "source_item_id": change.source_item_id,
        "actor_user_id": change.actor_user_id,
        "created_at": change.created_at,
    }


def _knowledge_debug_time_key(item) -> tuple[str, str, str]:
    """Sort knowledge debug rows by time, newest first, with a stable fallback."""
    return (
        getattr(item, "updated_at", "") or "",
        getattr(item, "created_at", "") or "",
        getattr(item, "id", "") or "",
    )


def _knowledge_doctor_dir(workspace: Path) -> Path:
    return workspace / "knowledge-doctor"


def _knowledge_doctor_latest_path(workspace: Path) -> Path:
    return _knowledge_doctor_dir(workspace) / "latest.json"


def _knowledge_doctor_report_path(workspace: Path, generated_at: str) -> Path:
    safe_timestamp = generated_at.replace(":", "").replace("+", "-").replace(".", "-")
    return _knowledge_doctor_dir(workspace) / "reports" / f"{safe_timestamp}.json"


def _write_json_atomic(path: Path, payload: dict[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(f"{path.suffix}.tmp")
    tmp_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    tmp_path.replace(path)


def _load_json_object(path: Path) -> dict[str, object] | None:
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def load_knowledge_doctor_report_payload(
    *,
    config_path: Path | None = None,
    workspace_path: Path | None = None,
) -> dict[str, object]:
    """Load the latest persisted Knowledge Doctor report without running checks."""
    resolved_config_path = (config_path or get_config_path()).expanduser().resolve()
    config = load_config(resolved_config_path)
    workspace = (workspace_path or config.workspace_path).expanduser().resolve()
    knowledge_config = config.knowledge
    db_path = Path(knowledge_config.db_path).expanduser()
    latest_path = _knowledge_doctor_latest_path(workspace)
    report = _load_json_object(latest_path)

    return {
        "enabled": knowledge_config.enabled,
        "db_path": str(db_path),
        "db_exists": db_path.exists(),
        "workspace_path": str(workspace),
        "latest_path": str(latest_path),
        "report_exists": report is not None,
        "report": report,
    }


def run_knowledge_doctor_payload(
    *,
    config_path: Path | None = None,
    workspace_path: Path | None = None,
    include_info: bool = False,
    kinds: list[str] | None = None,
) -> dict[str, object]:
    """Run Knowledge Doctor, persist a report artifact, and return it."""
    resolved_config_path = (config_path or get_config_path()).expanduser().resolve()
    config = load_config(resolved_config_path)
    workspace = (workspace_path or config.workspace_path).expanduser().resolve()
    knowledge_config = config.knowledge
    db_path = Path(knowledge_config.db_path).expanduser()
    latest_path = _knowledge_doctor_latest_path(workspace)

    if not knowledge_config.enabled:
        return {
            "enabled": False,
            "db_path": str(db_path),
            "db_exists": db_path.exists(),
            "workspace_path": str(workspace),
            "latest_path": str(latest_path),
            "report_exists": False,
            "report": None,
        }
    if not db_path.exists():
        return {
            "enabled": True,
            "db_path": str(db_path),
            "db_exists": False,
            "workspace_path": str(workspace),
            "latest_path": str(latest_path),
            "report_exists": False,
            "report": None,
        }

    from nanobot.knowledge.doctor import KnowledgeDoctor
    from nanobot.knowledge.store import KnowledgeStore

    kind_filter = [str(kind).strip() for kind in (kinds or []) if str(kind).strip()]
    store = KnowledgeStore(db_path)
    try:
        report = KnowledgeDoctor(store).run(
            include_info=include_info,
            kinds=set(kind_filter),
        )
    finally:
        close = getattr(store, "close", None)
        if callable(close):
            close()

    generated_at = datetime.now().astimezone().isoformat()
    report_payload: dict[str, object] = {
        "generated_at": generated_at,
        "db_path": str(db_path),
        "include_info": include_info,
        "kinds": kind_filter,
        "summary": report.summary,
        "issues": [issue.to_dict() for issue in report.issues],
    }
    report_path = _knowledge_doctor_report_path(workspace, generated_at)
    report_payload["report_path"] = str(report_path)
    _write_json_atomic(report_path, report_payload)
    _write_json_atomic(latest_path, report_payload)

    return {
        "enabled": True,
        "db_path": str(db_path),
        "db_exists": True,
        "workspace_path": str(workspace),
        "latest_path": str(latest_path),
        "report_exists": True,
        "report": report_payload,
    }


def load_knowledge_payload(
    *,
    config_path: Path | None = None,
    workspace_path: Path | None = None,
    include_sensitive: bool = False,
    limit: int = 500,
) -> dict[str, object]:
    """Load a read-only snapshot of the knowledge store for the debug UI."""
    resolved_config_path = (config_path or get_config_path()).expanduser().resolve()
    config = load_config(resolved_config_path)
    workspace = (workspace_path or config.workspace_path).expanduser().resolve()
    knowledge_config = config.knowledge
    db_path = Path(knowledge_config.db_path).expanduser()

    if not knowledge_config.enabled:
        return {
            "enabled": False,
            "db_path": str(db_path),
            "db_exists": db_path.exists(),
            "workspace_path": str(workspace),
            "include_sensitive": include_sensitive,
            "entities": [],
            "properties": [],
            "relations": [],
            "entity_cards": [],
            "temporal_overrides": [],
            "entity_types": [],
            "predicates": [],
            "changes": [],
            "counts": {
                "entities": 0,
                "properties": 0,
                "relations": 0,
                "entity_cards": 0,
                "temporal_overrides": 0,
                "temporal_active": 0,
                "temporal_scheduled": 0,
                "temporal_expired": 0,
                "entity_types": 0,
                "predicates": 0,
                "changes": 0,
            },
        }

    from nanobot.knowledge.backend import KnowledgeBackend
    from nanobot.knowledge.store import KnowledgeStore

    db_exists = db_path.exists()
    if not db_exists:
        return {
            "enabled": True,
            "db_path": str(db_path),
            "db_exists": False,
            "workspace_path": str(workspace),
            "include_sensitive": include_sensitive,
            "entities": [],
            "properties": [],
            "relations": [],
            "entity_cards": [],
            "temporal_overrides": [],
            "entity_types": [],
            "predicates": [],
            "changes": [],
            "counts": {
                "entities": 0,
                "properties": 0,
                "relations": 0,
                "entity_cards": 0,
                "temporal_overrides": 0,
                "temporal_active": 0,
                "temporal_scheduled": 0,
                "temporal_expired": 0,
                "entity_types": 0,
                "predicates": 0,
                "changes": 0,
            },
        }

    store = KnowledgeStore(db_path)
    try:
        backend = KnowledgeBackend(store)
        entities = sorted(
            store.search_entities(limit=max(limit, 1)),
            key=_knowledge_debug_time_key,
            reverse=True,
        )
        entity_by_id = {entity.id: entity for entity in entities}
        from nanobot.knowledge.current_view import KnowledgeCurrentViewResolver

        items = sorted(
            KnowledgeCurrentViewResolver(store).list_items(
                include_sensitive=include_sensitive,
                limit=max(limit, 1),
            ),
            key=_knowledge_debug_time_key,
            reverse=True,
        )
        properties = [item for item in items if item.object_entity_id is None]
        relations = [item for item in items if item.object_entity_id is not None]
        for item in items:
            for entity_id in (item.subject_entity_id, item.object_entity_id):
                if entity_id and entity_id not in entity_by_id:
                    entity = store.get_entity(entity_id)
                    if entity is not None:
                        entity_by_id[entity_id] = entity
        entity_cards = backend.list_entity_cards(
            include_sensitive=include_sensitive,
            limit=max(limit, 1),
        )
        from nanobot.knowledge.temporal import canonical_utc

        temporal_as_of = canonical_utc()
        temporal_overrides = store.search_temporal_overrides(
            include_sensitive=True,
            as_of=temporal_as_of,
            mode="all",
            limit=max(limit, 1),
        )
        for override in temporal_overrides:
            for entity_id in (override.subject_entity_id, override.object_entity_id):
                if entity_id and entity_id not in entity_by_id:
                    entity = store.get_entity(entity_id)
                    if entity is not None:
                        entity_by_id[entity_id] = entity
        temporal_rows = [
            _serialize_temporal_override(
                override,
                entity_by_id,
                include_sensitive=include_sensitive,
                as_of=temporal_as_of,
            )
            for override in temporal_overrides
        ]
        predicates = store.list_predicates(
            include_learned=True,
            limit=max(limit, 1),
        )
        entity_types = store.list_entity_types(
            include_learned=True,
            include_deprecated=True,
            limit=max(limit, 1),
        )
        changes = store.list_changes(limit=max(limit, 1))
        return {
            "enabled": True,
            "db_path": str(db_path),
            "db_exists": db_exists,
            "workspace_path": str(workspace),
            "include_sensitive": include_sensitive,
            "entities": [_serialize_knowledge_entity(entity) for entity in entities],
            "properties": [
                _serialize_knowledge_property(item, entity_by_id) for item in properties
            ],
            "relations": [
                _serialize_knowledge_relation(item, entity_by_id) for item in relations
            ],
            "entity_cards": [card.to_dict() for card in entity_cards],
            "temporal_overrides": temporal_rows,
            "entity_types": [
                _serialize_knowledge_entity_type(entity_type)
                for entity_type in entity_types
            ],
            "predicates": [
                _serialize_knowledge_predicate(predicate) for predicate in predicates
            ],
            "changes": [
                _serialize_knowledge_change(
                    change,
                    include_sensitive=include_sensitive,
                )
                for change in changes
            ],
            "counts": {
                "entities": len(entities),
                "properties": len(properties),
                "relations": len(relations),
                "entity_cards": len(entity_cards),
                "temporal_overrides": len(temporal_rows),
                "temporal_active": sum(
                    row["temporal_status"] == "active" for row in temporal_rows
                ),
                "temporal_scheduled": sum(
                    row["temporal_status"] == "scheduled" for row in temporal_rows
                ),
                "temporal_expired": sum(
                    row["temporal_status"] == "expired" for row in temporal_rows
                ),
                "entity_types": len(entity_types),
                "predicates": len(predicates),
                "changes": len(changes),
            },
        }
    finally:
        close = getattr(store, "close", None)
        if callable(close):
            close()


def _source_item_preview(source_item) -> str:
    """Build a compact preview for a memstore SourceItem."""
    if isinstance(source_item.content, list):
        parts: list[str] = []
        for msg in source_item.content:
            if not isinstance(msg, dict):
                continue
            role = str(msg.get("role") or "message")
            text = _extract_entry_text(msg)
            if text:
                parts.append(f"{role}: {text}")
            if len(parts) >= 3:
                break
        return _short_preview(" / ".join(parts), limit=160)
    if isinstance(source_item.content, str):
        return _short_preview(source_item.content)
    if source_item.content is None:
        return ""
    return _short_preview(
        json.dumps(_json_safe(source_item.content), ensure_ascii=False)
    )


def _serialize_memory_session(session) -> dict[str, object]:
    """Render a memstore session row for the local debug UI."""
    return {
        "session_id": session.session_id,
        "session_key": session.name or session.session_id,
        "user_id": session.user_id,
        "agent_id": session.agent_id,
        "memory_scope": session.memory_scope,
        "created_at": session.created_at,
        "last_active_at": session.last_active_at,
        "metadata": _json_safe(session.metadata),
    }


def _serialize_source_item(
    source_item, session_by_id: dict[str, object]
) -> dict[str, object]:
    """Render a source turn row for the local debug UI."""
    session = session_by_id.get(source_item.session_id or "")
    session_key = getattr(session, "name", None) or source_item.session_id
    content = _json_safe(source_item.content)
    message_count = len(content) if isinstance(content, list) else 0
    return {
        "source_item_id": source_item.id,
        "source_type": source_item.source_type,
        "user_id": source_item.user_id,
        "agent_id": source_item.agent_id,
        "session_id": source_item.session_id,
        "session_key": session_key,
        "title": source_item.title,
        "external_ref": source_item.external_ref,
        "created_at": source_item.created_at,
        "message_count": message_count,
        "preview": _source_item_preview(source_item),
        "metadata": _json_safe(source_item.metadata),
        "content": content,
    }


def _serialize_memory_item(
    memory_item,
    *,
    session_by_id: dict[str, object],
    source_by_id: dict[str, dict[str, object]],
) -> dict[str, object]:
    """Render one compressed semantic memory row for the local debug UI."""
    session = session_by_id.get(memory_item.session_id or "")
    source = source_by_id.get(memory_item.source_item_id)
    session_key = getattr(session, "name", None) or memory_item.session_id
    return {
        "memory_id": memory_item.id,
        "text": memory_item.text,
        "memory_kind": memory_item.memory_kind,
        "memory_level": memory_item.memory_level,
        "user_id": memory_item.user_id,
        "agent_id": memory_item.agent_id,
        "session_id": memory_item.session_id,
        "session_key": session_key,
        "source_item_id": memory_item.source_item_id,
        "source_preview": source.get("preview") if source else "",
        "source_created_at": source.get("created_at") if source else None,
        "created_at": memory_item.created_at,
        "metadata": _json_safe(memory_item.metadata),
        "source_locator": _json_safe(memory_item.source_locator),
        "location": _json_safe(memory_item.location),
        "occurred": _json_safe(memory_item.occurred),
        "contributing_items": _json_safe(memory_item.contributing_items),
    }


def _compression_turn_preview(turn: dict[str, object]) -> str:
    """Build a readable preview from one compression target turn."""
    messages = turn.get("messages")
    if not isinstance(messages, list):
        return ""
    parts: list[str] = []
    for msg in messages:
        if not isinstance(msg, dict):
            continue
        role = str(msg.get("role") or "message")
        if role == "tool":
            # Tool results can contain file blobs or sensitive Knowledge values.
            # The raw source remains available in the debug detail, but a compact
            # turn preview should describe the conversation rather than echo them.
            continue
        text = _extract_entry_text(msg)
        if text:
            parts.append(f"{role}: {text}")
        if len(parts) >= 3:
            break
    return _short_preview(" / ".join(parts), limit=180)


def _compression_item_text(item: object) -> str:
    """Extract the human-facing text from a produced/filtered memory item."""
    if isinstance(item, str):
        return item
    if not isinstance(item, dict):
        return ""
    for key in ("text", "memory", "content"):
        value = item.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return _short_preview(json.dumps(_json_safe(item), ensure_ascii=False), limit=180)


def _tool_call_names(messages: list[object]) -> dict[str, str]:
    """Map raw tool-call ids to tool names for one persisted chat turn."""
    names: dict[str, str] = {}
    for message in messages:
        if not isinstance(message, dict) or message.get("role") != "assistant":
            continue
        calls = message.get("tool_calls")
        if not isinstance(calls, list):
            continue
        for call in calls:
            if not isinstance(call, dict):
                continue
            call_id = call.get("id")
            function = call.get("function")
            name = function.get("name") if isinstance(function, dict) else None
            if isinstance(call_id, str) and isinstance(name, str):
                names[call_id] = name
    return names


def _safe_knowledge_entity_write(
    entry: object,
    *,
    source_item_id: str,
) -> dict[str, object] | None:
    """Summarize one graph entity result without exposing names or aliases."""
    if not isinstance(entry, dict):
        return None
    entity = entry.get("entity")
    entity_data = entity if isinstance(entity, dict) else {}
    result: dict[str, object] = {
        "tool": "remember_graph",
        "operation": "entity",
        "kind": "entity",
        "status": str(entry.get("status") or "unknown"),
        "source_item_id": source_item_id,
    }
    if isinstance(entity_data.get("entity_type"), str):
        result["entity_type"] = entity_data["entity_type"]
    if isinstance(entity_data.get("entity_id"), str):
        result["entity_id"] = entity_data["entity_id"]
    candidate_count = entry.get("candidates")
    if isinstance(candidate_count, list):
        result["candidate_count"] = len(candidate_count)
    return result


def _safe_knowledge_predicate_write(
    entry: object,
    *,
    source_item_id: str,
) -> dict[str, object] | None:
    """Summarize a predicate declaration without its free-form description."""
    if not isinstance(entry, dict):
        return None
    predicate = entry.get("predicate")
    if not isinstance(predicate, str) or not predicate:
        return None
    record = entry.get("record")
    record_data = record if isinstance(record, dict) else {}
    result: dict[str, object] = {
        "tool": "remember_graph",
        "operation": "predicate",
        "kind": "predicate",
        "status": str(entry.get("status") or "unknown"),
        "predicate": predicate,
        "source_item_id": source_item_id,
    }
    for field in ("value_type", "cardinality", "default_sensitivity"):
        value = record_data.get(field)
        if isinstance(value, str) and value:
            result[field] = value
    return result


def _safe_knowledge_item_write(
    entry: object,
    *,
    tool: str,
    operation: str,
    source_item_id: str,
) -> dict[str, object] | None:
    """Summarize a property/relation result while deliberately omitting values."""
    if not isinstance(entry, dict):
        return None
    input_data = entry.get("input")
    input_payload = input_data if isinstance(input_data, dict) else {}
    predicate = entry.get("predicate") or input_payload.get("predicate")
    if not isinstance(predicate, str) or not predicate:
        return None
    object_entity_id = entry.get("object_entity_id")
    kind = input_payload.get("kind")
    if kind not in {"property", "relation"}:
        kind = "relation" if object_entity_id else "property"
    result: dict[str, object] = {
        "tool": tool,
        "operation": operation,
        "kind": kind,
        "status": str(entry.get("status") or "unknown"),
        "predicate": predicate,
        "source_item_id": source_item_id,
    }
    for field in (
        "predicate_source",
        "sensitivity",
        "item_id",
        "subject_entity_id",
        "object_entity_id",
    ):
        value = (
            entry.get(field)
            if field != "predicate_source"
            else input_payload.get(field)
        )
        if isinstance(value, str) and value:
            result[field] = value
    return result


def _safe_confirm_knowledge_write(
    payload: dict[str, object],
    *,
    source_item_id: str,
) -> dict[str, object] | None:
    """Return a value-free summary of one confirmation result."""
    predicate = payload.get("predicate")
    if not isinstance(predicate, str) or not predicate:
        return None
    object_entity_id = payload.get("object_entity_id")
    result: dict[str, object] = {
        "tool": "confirm_knowledge_write",
        "operation": "confirm",
        "kind": "relation" if object_entity_id else "property",
        "status": str(payload.get("status") or "unknown"),
        "predicate": predicate,
        "source_item_id": source_item_id,
    }
    for field in ("sensitivity", "item_id", "subject_entity_id", "object_entity_id"):
        value = payload.get(field)
        if isinstance(value, str) and value:
            result[field] = value
    return result


def _related_knowledge_writes(target_turns: list[object]) -> list[dict[str, object]]:
    """Extract safe Knowledge Store write summaries from compression target turns.

    Compression traces persist raw tool results for debugging. The quality view
    needs to relate memory decisions to Knowledge writes, but must not turn that
    raw data into another path for property values such as addresses or dates.
    """
    writes: list[dict[str, object]] = []
    for turn in target_turns:
        if not isinstance(turn, dict):
            continue
        source_item_id = str(turn.get("source_item_id") or "")
        messages = turn.get("messages")
        if not isinstance(messages, list):
            continue
        tool_names = _tool_call_names(messages)
        for message in messages:
            if not isinstance(message, dict) or message.get("role") != "tool":
                continue
            tool_name = message.get("name")
            if not isinstance(tool_name, str):
                tool_name = tool_names.get(str(message.get("tool_call_id") or ""), "")
            if tool_name not in {"remember_graph", "confirm_knowledge_write"}:
                continue
            content = message.get("content")
            if not isinstance(content, str):
                continue
            try:
                payload = json.loads(content)
            except json.JSONDecodeError:
                writes.append(
                    {
                        "tool": tool_name,
                        "operation": "result",
                        "kind": "graph"
                        if tool_name == "remember_graph"
                        else "confirmation",
                        "status": "unparseable_result",
                        "source_item_id": source_item_id,
                    }
                )
                continue
            if not isinstance(payload, dict):
                continue
            if tool_name == "confirm_knowledge_write":
                summary = _safe_confirm_knowledge_write(
                    payload, source_item_id=source_item_id
                )
                if summary is not None:
                    writes.append(summary)
                continue

            for entry in payload.get("entities", []):
                summary = _safe_knowledge_entity_write(
                    entry, source_item_id=source_item_id
                )
                if summary is not None:
                    writes.append(summary)
            for entry in payload.get("predicates", []):
                summary = _safe_knowledge_predicate_write(
                    entry, source_item_id=source_item_id
                )
                if summary is not None:
                    writes.append(summary)
            for entry in payload.get("results", []):
                summary = _safe_knowledge_item_write(
                    entry,
                    tool=tool_name,
                    operation="set",
                    source_item_id=source_item_id,
                )
                if summary is not None:
                    writes.append(summary)
            for entry in payload.get("delete_results", []):
                summary = _safe_knowledge_item_write(
                    entry,
                    tool=tool_name,
                    operation="delete",
                    source_item_id=source_item_id,
                )
                if summary is not None:
                    writes.append(summary)
    return writes


def _serialize_compression_run(summary: dict[str, object], trace) -> dict[str, object]:
    """Render a compression run with useful human-readable previews."""
    if trace is None:
        return {
            **summary,
            "has_trace": False,
            "trace_status": "missing",
            "target_preview": "",
            "produced_item_count": summary.get("produced_item_count", 0),
            "filtered_item_count": 0,
            "produced_preview": "",
            "filtered_preview": "",
            "target_source_item_ids": [],
            "produced_items": [],
            "filtered_items": [],
            "prev_turns": [],
            "target_turns": [],
            "lookahead_turns": [],
            "l2_context": [],
            "prompt_messages": [],
            "raw_llm_output": "",
            "quality": {
                "available": False,
                "target_turns": [],
                "produced_memories": [],
                "filtered_candidates": [],
                "related_knowledge_writes": [],
            },
        }

    target_turns = trace.target_turns or []
    produced_items = trace.produced_items or []
    filtered_items = trace.filtered_items or []
    target_previews = [
        _compression_turn_preview(turn)
        for turn in target_turns
        if isinstance(turn, dict)
    ]
    produced_texts = [
        text
        for text in (_compression_item_text(item) for item in produced_items)
        if text
    ]
    filtered_texts = [
        text
        for text in (_compression_item_text(item) for item in filtered_items)
        if text
    ]
    target_source_ids = [
        str(turn.get("source_item_id"))
        for turn in target_turns
        if isinstance(turn, dict) and turn.get("source_item_id")
    ]
    quality_target_turns = [
        {
            "source_item_id": str(turn.get("source_item_id") or ""),
            "preview": _compression_turn_preview(turn),
        }
        for turn in target_turns
        if isinstance(turn, dict)
    ]
    related_knowledge_writes = _related_knowledge_writes(target_turns)
    return {
        **summary,
        "has_trace": True,
        "trace_status": "available",
        "finished_at": trace.finished_at,
        "model": trace.model,
        "latency_ms": trace.latency_ms,
        "success": trace.success,
        "error": trace.error,
        "target_turn_count": len(target_turns),
        "produced_item_count": len(produced_items),
        "filtered_item_count": len(filtered_items),
        "target_source_item_ids": target_source_ids,
        "target_preview": _short_preview(" / ".join(target_previews), limit=220),
        "produced_preview": _short_preview(" / ".join(produced_texts), limit=220),
        "filtered_preview": _short_preview(" / ".join(filtered_texts), limit=220),
        "produced_items": _json_safe(produced_items),
        "filtered_items": _json_safe(filtered_items),
        "prev_turns": _json_safe(trace.prev_turns or []),
        "target_turns": _json_safe(target_turns),
        "lookahead_turns": _json_safe(trace.lookahead_turns or []),
        "l2_context": _json_safe(trace.l2_context or []),
        "prompt_messages": _json_safe(trace.prompt_messages or []),
        "raw_llm_output": trace.raw_llm_output or "",
        "quality": {
            "available": True,
            "target_turns": quality_target_turns,
            "produced_memories": _json_safe(produced_items),
            "filtered_candidates": _json_safe(filtered_items),
            "related_knowledge_writes": related_knowledge_writes,
        },
    }


def load_memory_payload(
    *,
    config_path: Path | None = None,
    workspace_path: Path | None = None,
    session_key: str | None = None,
    limit: int = 500,
    compression_limit_per_session: int = 20,
) -> dict[str, object]:
    """Load a read-only snapshot of memstore memory for the debug UI."""
    resolved_config_path = (config_path or get_config_path()).expanduser().resolve()
    config = load_config(resolved_config_path)
    workspace = (workspace_path or config.workspace_path).expanduser().resolve()
    memstore_config = config.memstore
    db_path = Path(memstore_config.db_path).expanduser()

    empty_counts = {
        "sessions": 0,
        "source_items": 0,
        "memory_items": 0,
        "compression_runs": 0,
    }
    if not memstore_config.enabled:
        return {
            "enabled": False,
            "db_path": str(db_path),
            "db_exists": db_path.exists(),
            "workspace_path": str(workspace),
            "sessions": [],
            "source_items": [],
            "memory_items": [],
            "compression_runs": [],
            "selected_session_key": "",
            "default_session_key": "",
            "session_scope": "none",
            "counts": empty_counts,
        }

    db_exists = db_path.exists()
    if not db_exists:
        return {
            "enabled": True,
            "db_path": str(db_path),
            "db_exists": False,
            "workspace_path": str(workspace),
            "sessions": [],
            "source_items": [],
            "memory_items": [],
            "compression_runs": [],
            "selected_session_key": "",
            "default_session_key": "",
            "session_scope": "none",
            "counts": empty_counts,
        }

    store = MemStore(db_path)
    try:
        sessions = store.list_sessions(user_id="local", limit=max(limit, 1))
        session_lookup: dict[str, object] = {}
        for session in sessions:
            if session.session_id:
                session_lookup[session.session_id] = session
            if session.name:
                session_lookup[session.name] = session
        default_session = sessions[0] if sessions else None
        default_session_key = (
            (default_session.name or default_session.session_id)
            if default_session is not None
            else ""
        )
        requested_session = (session_key or "").strip()
        load_all_sessions = requested_session.lower() == "all"
        selected_session = (
            None if load_all_sessions else session_lookup.get(requested_session)
        )
        if not requested_session and default_session is not None:
            selected_session = default_session

        if load_all_sessions:
            sessions_to_load = sessions
            selected_session_key = "all"
            session_scope = "all"
        elif selected_session is not None:
            sessions_to_load = [selected_session]
            selected_session_key = selected_session.name or selected_session.session_id
            session_scope = "session"
        else:
            sessions_to_load = []
            selected_session_key = requested_session
            session_scope = "missing" if requested_session else "none"

        session_by_id = {session.session_id: session for session in sessions}
        source_rows: list[dict[str, object]] = []
        for session in sessions_to_load:
            if not session.session_id:
                continue
            source_items = store.list_source_items(
                user_id="local",
                session_id=session.session_id,
                limit=max(limit, 1),
                order="desc",
            )
            source_rows.extend(
                _serialize_source_item(item, session_by_id) for item in source_items
            )
            if len(source_rows) >= limit:
                source_rows = source_rows[:limit]
                break

        source_by_id = {
            str(row["source_item_id"]): row
            for row in source_rows
            if row.get("source_item_id")
        }
        if not load_all_sessions and selected_session is not None:
            memory_items = store.list_memory_items(
                user_id="local",
                session_id=selected_session.session_id,
                limit=max(limit, 1),
            )
        else:
            memory_items = store.list_memory_items(user_id="local", limit=max(limit, 1))
        memory_rows = [
            _serialize_memory_item(
                item,
                session_by_id=session_by_id,
                source_by_id=source_by_id,
            )
            for item in memory_items
        ]
        memory_rows.sort(
            key=lambda row: (
                str(row.get("created_at") or ""),
                str(row.get("memory_id") or ""),
            ),
            reverse=True,
        )
        source_rows.sort(
            key=lambda row: (
                str(row.get("created_at") or ""),
                str(row.get("source_item_id") or ""),
            ),
            reverse=True,
        )

        compression_store = TurnCompressionTraceStore(workspace)
        compression_runs: list[dict[str, object]] = []
        for session in sessions_to_load:
            session_key = session.name or session.session_id
            if not session_key:
                continue
            for summary in compression_store.list_recent(
                session_key=session_key,
                limit=compression_limit_per_session,
            ):
                compression_id = summary.get("compression_id")
                trace = (
                    compression_store.get(session_key, str(compression_id))
                    if compression_id
                    else None
                )
                compression_runs.append(_serialize_compression_run(summary, trace))
        compression_runs.sort(
            key=lambda row: (
                str(row.get("started_at") or ""),
                str(row.get("compression_id") or ""),
            ),
            reverse=True,
        )
        compression_runs = compression_runs[:limit]

        return {
            "enabled": True,
            "db_path": str(db_path),
            "db_exists": db_exists,
            "workspace_path": str(workspace),
            "sessions": [_serialize_memory_session(session) for session in sessions],
            "source_items": source_rows,
            "memory_items": memory_rows,
            "compression_runs": compression_runs,
            "selected_session_key": selected_session_key,
            "default_session_key": default_session_key,
            "session_scope": session_scope,
            "counts": {
                "sessions": len(sessions),
                "source_items": len(source_rows),
                "memory_items": len(memory_rows),
                "compression_runs": len(compression_runs),
            },
        }
    finally:
        close = getattr(store, "close", None)
        if callable(close):
            close()


def hard_delete_knowledge_entity_payload(
    entity_id: str,
    *,
    config_path: Path | None = None,
    workspace_path: Path | None = None,
) -> dict[str, object]:
    """Physically delete a knowledge entity and attached items for local debug UI."""
    if not isinstance(entity_id, str) or not entity_id.strip():
        raise ValueError("entity_id is required")
    entity_id = entity_id.strip()

    resolved_config_path = (config_path or get_config_path()).expanduser().resolve()
    config = load_config(resolved_config_path)
    workspace = (workspace_path or config.workspace_path).expanduser().resolve()
    knowledge_config = config.knowledge
    db_path = Path(knowledge_config.db_path).expanduser()

    if not knowledge_config.enabled:
        return {
            "enabled": False,
            "db_path": str(db_path),
            "workspace_path": str(workspace),
            "entity_id": entity_id,
            "deleted": False,
            "counts": {"entities": 0, "properties": 0, "relations": 0},
        }

    if not db_path.exists():
        return {
            "enabled": True,
            "db_path": str(db_path),
            "workspace_path": str(workspace),
            "entity_id": entity_id,
            "deleted": False,
            "counts": {"entities": 0, "properties": 0, "relations": 0},
        }

    from nanobot.knowledge.backend import KnowledgeBackend
    from nanobot.knowledge.store import KnowledgeStore

    store = KnowledgeStore(db_path)
    try:
        backend = KnowledgeBackend(store)
        counts = backend.hard_delete_entity(entity_id=entity_id)
        return {
            "enabled": True,
            "db_path": str(db_path),
            "workspace_path": str(workspace),
            "entity_id": entity_id,
            "deleted": (
                counts["entities"] > 0
                or counts["properties"] > 0
                or counts["relations"] > 0
            ),
            "counts": counts,
        }
    finally:
        store.close()


def hard_delete_knowledge_item_payload(
    item_id: str,
    *,
    config_path: Path | None = None,
    workspace_path: Path | None = None,
) -> dict[str, object]:
    """Physically delete a knowledge property/relation for local debug UI."""
    if not isinstance(item_id, str) or not item_id.strip():
        raise ValueError("item_id is required")
    item_id = item_id.strip()

    resolved_config_path = (config_path or get_config_path()).expanduser().resolve()
    config = load_config(resolved_config_path)
    workspace = (workspace_path or config.workspace_path).expanduser().resolve()
    knowledge_config = config.knowledge
    db_path = Path(knowledge_config.db_path).expanduser()

    if not knowledge_config.enabled:
        return {
            "enabled": False,
            "db_path": str(db_path),
            "workspace_path": str(workspace),
            "item_id": item_id,
            "deleted": False,
        }

    if not db_path.exists():
        return {
            "enabled": True,
            "db_path": str(db_path),
            "workspace_path": str(workspace),
            "item_id": item_id,
            "deleted": False,
        }

    from nanobot.knowledge.backend import KnowledgeBackend
    from nanobot.knowledge.store import KnowledgeStore

    store = KnowledgeStore(db_path)
    try:
        backend = KnowledgeBackend(store)
        deleted = backend.hard_delete_item(item_id=item_id)
        return {
            "enabled": True,
            "db_path": str(db_path),
            "workspace_path": str(workspace),
            "item_id": item_id,
            "deleted": deleted,
        }
    finally:
        store.close()


def _resolve_runtime_paths(
    *,
    config_path: Path | None = None,
    workspace_path: Path | None = None,
) -> tuple[Path, Path]:
    """Resolve config and workspace paths for local debug API reads."""
    resolved_config_path = (config_path or get_config_path()).expanduser().resolve()
    if workspace_path is not None:
        return resolved_config_path, workspace_path.expanduser().resolve()

    config = load_config(resolved_config_path)
    workspace = config.workspace_path.expanduser().resolve()
    return resolved_config_path, workspace


def _extract_entry_text(entry: dict[str, object]) -> str:
    """Extract a short text preview from a transcript entry."""
    content = entry.get("content")
    if isinstance(content, str):
        return " ".join(content.split())
    if isinstance(content, list):
        parts: list[str] = []
        image_count = 0
        for item in content:
            if not isinstance(item, dict):
                continue
            if item.get("type") == "text":
                text = item.get("text")
                if isinstance(text, str) and text.strip():
                    parts.append(" ".join(text.split()))
            elif item.get("type") == "image_url":
                image_count += 1
        if parts:
            return " ".join(parts)
        if image_count:
            return f"[{image_count} image{'s' if image_count != 1 else ''}]"
    return ""


def _short_preview(text: str, *, limit: int = 72) -> str:
    """Build a compact single-line preview."""
    normalized = " ".join(text.split())
    if len(normalized) <= limit:
        return normalized
    return f"{normalized[: limit - 3]}..."


def _find_title(entries: list[dict[str, object]], session_key: str) -> str:
    """Choose a human-readable chat title from transcript entries."""
    for entry in entries:
        if entry.get("role") != "user":
            continue
        text = _extract_entry_text(entry)
        if text:
            return _short_preview(text, limit=48)
    for entry in entries:
        text = _extract_entry_text(entry)
        if text:
            return _short_preview(text, limit=48)
    return session_key


def _find_preview(entries: list[dict[str, object]]) -> str:
    """Choose a latest meaningful preview string from transcript entries."""
    for entry in reversed(entries):
        if entry.get("role") == "system":
            continue
        text = _extract_entry_text(entry)
        if text:
            return _short_preview(text)
    return ""


def _build_session_summary(
    *,
    key: str,
    entries: list[dict[str, object]],
) -> dict[str, object]:
    """Build chat-list-friendly summary metadata from transcript entries."""
    created_at = entries[0].get("timestamp") if entries else None
    updated_at = entries[-1].get("timestamp") if entries else None
    return {
        "key": key,
        "title": _find_title(entries, key),
        "preview": _find_preview(entries),
        "created_at": created_at,
        "updated_at": updated_at,
        "message_count": len(entries),
    }


def _flatten_source_items(items) -> list[dict[str, object]]:
    """Flatten SourceItem turns into a single ordered list of message dicts."""
    entries: list[dict[str, object]] = []
    for item in items:
        messages = item.content if isinstance(item.content, list) else []
        for msg in messages:
            if isinstance(msg, dict):
                entry = dict(msg)
                entry.setdefault("timestamp", item.created_at)
                entry["source_item_id"] = item.id
                entries.append(entry)
    return entries


def _resolve_session_id(store: MemStore, session_key: str) -> str | None:
    """Return the UUID session_id for a human-readable session_key, or None."""
    sessions = store.list_sessions(user_id="local", limit=10_000)
    for s in sessions:
        if s.name == session_key or s.session_id == session_key:
            return s.session_id
    return None


def load_sessions_payload(
    *,
    config_path: Path | None = None,
    workspace_path: Path | None = None,
    recent_preview_entries: int = 20,
) -> dict[str, object]:
    """Load session summaries from memstore."""
    resolved_config_path, workspace = _resolve_runtime_paths(
        config_path=config_path,
        workspace_path=workspace_path,
    )
    config = load_config(resolved_config_path)
    store = MemStore(Path(config.memstore.db_path).expanduser())

    ms_sessions = store.list_sessions(user_id="local", limit=10_000)
    sessions: list[dict[str, object]] = []
    for ms in ms_sessions:
        recent_items = store.list_source_items(
            user_id="local",
            session_id=ms.session_id,
            limit=recent_preview_entries,
            order="desc",
        )
        entries = _flatten_source_items(reversed(recent_items))
        if not entries:
            continue
        summary = _build_session_summary(key=ms.name or ms.session_id, entries=entries)
        summary["session_id"] = ms.session_id
        summary["updated_at"] = ms.last_active_at or ms.created_at
        sessions.append(summary)

    return {
        "workspace_path": str(workspace),
        "sessions": sessions,
    }


def load_session_payload(
    session_key: str,
    *,
    config_path: Path | None = None,
    workspace_path: Path | None = None,
) -> dict[str, object]:
    """Load one session's turns from memstore."""
    resolved_config_path, workspace = _resolve_runtime_paths(
        config_path=config_path,
        workspace_path=workspace_path,
    )
    config = load_config(resolved_config_path)
    store = MemStore(Path(config.memstore.db_path).expanduser())

    session_id = _resolve_session_id(store, session_key)
    if session_id is None:
        raise FileNotFoundError(f"No session found for: {session_key}")

    items = store.list_source_items(
        user_id="local", session_id=session_id, limit=10_000, order="asc"
    )
    entries = _flatten_source_items(items)
    if not entries:
        raise FileNotFoundError(f"No entries found for session: {session_key}")

    return {
        "workspace_path": str(workspace),
        "session": {
            **_build_session_summary(key=session_key, entries=entries),
            "session_id": session_id,
            "entries": entries,
        },
    }


def load_traces_payload(
    *,
    config_path: Path | None = None,
    workspace_path: Path | None = None,
    session_key: str,
    limit: int = 50,
) -> dict[str, object]:
    """Load recent persisted trace summaries for the local debug UI."""
    if not isinstance(session_key, str) or not session_key:
        raise ValueError("session_key is required")
    _, workspace = _resolve_runtime_paths(
        config_path=config_path,
        workspace_path=workspace_path,
    )
    trace_store = JsonTraceStore(workspace)
    return {
        "workspace_path": str(workspace),
        "session_key": session_key,
        "traces": trace_store.list_recent(session_key=session_key, limit=limit),
    }


def load_compression_traces_payload(
    *,
    config_path: Path | None = None,
    workspace_path: Path | None = None,
    session_key: str,
    limit: int = 20,
) -> dict[str, object]:
    """Load recent compression trace summaries for the debug UI."""
    if not isinstance(session_key, str) or not session_key:
        raise ValueError("session_key is required")
    _, workspace = _resolve_runtime_paths(
        config_path=config_path,
        workspace_path=workspace_path,
    )
    store = TurnCompressionTraceStore(workspace)
    return {
        "workspace_path": str(workspace),
        "session_key": session_key,
        "traces": store.list_recent(session_key=session_key, limit=limit),
    }


def load_compression_trace_detail_payload(
    *,
    config_path: Path | None = None,
    workspace_path: Path | None = None,
    session_key: str,
    compression_id: str,
) -> dict[str, object]:
    """Load the full detail of one compression trace."""
    if not isinstance(session_key, str) or not session_key:
        raise ValueError("session_key is required")
    if not isinstance(compression_id, str) or not compression_id:
        raise ValueError("compression_id is required")
    _, workspace = _resolve_runtime_paths(
        config_path=config_path,
        workspace_path=workspace_path,
    )
    store = TurnCompressionTraceStore(workspace)
    trace = store.get(session_key, compression_id)
    if trace is None:
        return {"found": False, "trace": None}
    return {"found": True, "trace": trace.to_dict()}


def delete_session_payload(
    session_key: str,
    *,
    config_path: Path | None = None,
    workspace_path: Path | None = None,
) -> dict[str, object]:
    """Delete memstore session data and trace artifacts for one session."""
    if not isinstance(session_key, str) or not session_key:
        raise ValueError("session_key is required")
    resolved_config_path, workspace = _resolve_runtime_paths(
        config_path=config_path,
        workspace_path=workspace_path,
    )
    config = load_config(resolved_config_path)
    store = MemStore(Path(config.memstore.db_path).expanduser())
    trace_store = JsonTraceStore(workspace)

    session_id = _resolve_session_id(store, session_key)
    deleted_session = False
    if session_id is not None:
        result = store.delete_session(user_id="local", session_id=session_id)
        deleted_session = result.source_item_count > 0 or result.memory_item_count > 0

    deleted_traces = trace_store.delete_session(session_key)

    return {
        "workspace_path": str(workspace),
        "session_key": session_key,
        "deleted": deleted_session or deleted_traces,
        "deleted_session": deleted_session,
        "deleted_traces": deleted_traces,
    }


class DebugWebUiHandler(SimpleHTTPRequestHandler):
    """Serve static UI files and stage local debug uploads."""

    server_version = "nanobot-webui/1.0"

    def __init__(self, *args, ui_root: Path, upload_dir: Path, **kwargs):
        self._ui_root = ui_root
        self._upload_dir = upload_dir
        super().__init__(*args, directory=str(ui_root), **kwargs)

    def _handle_transcribe(self) -> None:
        length_header = self.headers.get("Content-Length")
        try:
            content_length = int(length_header or "0")
        except ValueError:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid Content-Length"})
            return
        if content_length <= 0:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Empty audio"})
            return
        if content_length > MAX_AUDIO_BYTES:
            self._send_json(
                HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                {"error": "Audio too large (max 25 MB)"},
            )
            return

        content_type = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip()
        body = self.rfile.read(content_length)
        suffix = _AUDIO_SUFFIX_MAP.get(content_type, ".webm")

        tmp_path = Path(tempfile.mktemp(suffix=suffix))
        try:
            tmp_path.write_bytes(body)
            from nanobot.voice.stt import transcribe

            config = load_config()
            api_key: str = ""
            openai_cfg = getattr(config.providers, "openai", None)
            if openai_cfg:
                api_key = openai_cfg.api_key or ""
            if not api_key:
                api_key = os.environ.get("OPENAI_API_KEY", "")
            text = transcribe(tmp_path, provider="openai", api_key=api_key)
        except Exception as exc:
            self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})
            return
        finally:
            tmp_path.unlink(missing_ok=True)

        self._send_json(HTTPStatus.OK, {"text": text})

    def _handle_upload_audio(self) -> None:
        parsed = urlparse(self.path)
        query = parse_qs(parsed.query)
        session_id = (query.get("session_id") or [None])[0]

        length_header = self.headers.get("Content-Length")
        try:
            content_length = int(length_header or "0")
        except ValueError:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid Content-Length"})
            return
        if content_length <= 0:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Empty audio"})
            return
        if content_length > MAX_AUDIO_BYTES:
            self._send_json(
                HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                {"error": "Audio too large (max 25 MB)"},
            )
            return

        content_type = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip()
        body = self.rfile.read(content_length)
        try:
            staged_path = stage_audio(
                content_type=content_type,
                body=body,
                session_id=session_id,
            )
        except ValueError as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            return

        self._send_json(
            HTTPStatus.OK,
            {"path": str(staged_path), "size": len(body), "content_type": content_type},
        )

    def _read_json_body(self) -> dict[str, object] | None:
        length_header = self.headers.get("Content-Length")
        try:
            content_length = int(length_header or "0")
        except ValueError:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid Content-Length"})
            return None
        if content_length <= 0:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Empty request body"})
            return None
        body = self.rfile.read(content_length)
        try:
            payload = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid JSON body"})
            return None
        if not isinstance(payload, dict):
            self._send_json(
                HTTPStatus.BAD_REQUEST, {"error": "JSON body must be an object"}
            )
            return None
        return payload

    def _handle_delete_knowledge_entity(self) -> None:
        payload = self._read_json_body()
        if payload is None:
            return
        try:
            result = hard_delete_knowledge_entity_payload(
                str(payload.get("entity_id", ""))
            )
        except ValueError as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            return
        self._send_json(HTTPStatus.OK, result)

    def _handle_delete_knowledge_item(self) -> None:
        payload = self._read_json_body()
        if payload is None:
            return
        try:
            result = hard_delete_knowledge_item_payload(str(payload.get("item_id", "")))
        except ValueError as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            return
        self._send_json(HTTPStatus.OK, result)

    def _handle_run_knowledge_doctor(self) -> None:
        payload = self._read_json_body()
        if payload is None:
            return
        kinds = payload.get("kinds")
        if kinds is not None and not isinstance(kinds, list):
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "kinds must be a list"})
            return
        result = run_knowledge_doctor_payload(
            include_info=bool(payload.get("include_info")),
            kinds=[str(item) for item in kinds] if isinstance(kinds, list) else None,
        )
        self._send_json(HTTPStatus.OK, result)

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        if parsed.path == "/voice/transcribe":
            self._handle_transcribe()
            return
        if parsed.path == "/upload/audio":
            self._handle_upload_audio()
            return
        if parsed.path == "/debug/knowledge/delete_entity":
            self._handle_delete_knowledge_entity()
            return
        if parsed.path == "/debug/knowledge/delete_item":
            self._handle_delete_knowledge_item()
            return
        if parsed.path == "/debug/knowledge/doctor/run":
            self._handle_run_knowledge_doctor()
            return
        if parsed.path != "/debug/upload":
            self.send_error(HTTPStatus.NOT_FOUND, "Unknown endpoint")
            return

        length_header = self.headers.get("Content-Length")
        try:
            content_length = int(length_header or "0")
        except ValueError:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid Content-Length"})
            return

        if content_length <= 0:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Empty upload"})
            return
        if content_length > MAX_UPLOAD_BYTES:
            self._send_json(
                HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"error": "Upload too large"}
            )
            return

        content_type = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip()
        query = parse_qs(parsed.query)
        filename = (
            self.headers.get("X-Filename") or (query.get("filename") or [None])[0]
        )
        session_id = (query.get("session_id") or [None])[0]
        body = self.rfile.read(content_length)

        try:
            staged_path = stage_upload(
                filename=filename,
                content_type=content_type,
                body=body,
                upload_dir=self._upload_dir,
                session_id=session_id,
            )
        except ValueError as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            return

        self._send_json(
            HTTPStatus.OK,
            {
                "path": str(staged_path),
                "size": len(body),
                "content_type": content_type,
            },
        )

    def do_DELETE(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        if not parsed.path.startswith("/debug/sessions/"):
            self.send_error(HTTPStatus.NOT_FOUND, "Unknown endpoint")
            return

        session_key = unquote(parsed.path.removeprefix("/debug/sessions/"))
        if not session_key:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Missing session key"})
            return

        try:
            payload = delete_session_payload(session_key)
        except ValueError as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            return

        self._send_json(HTTPStatus.OK, payload)

    def _handle_user_data(self, path: str) -> None:
        """Serve persistent user media files (voice, images) with path traversal guard."""
        # path format: /user_data/{media_type}/session-{id}/{filename}
        parts = path.removeprefix("/user_data/").split("/")
        if len(parts) != 3:
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        media_type, session_dir, filename = parts
        if media_type not in ("voice", "images"):
            self.send_error(HTTPStatus.NOT_FOUND)
            return

        file_path = (USER_DATA_DIR / media_type / session_dir / filename).resolve()
        # Prevent directory traversal
        if not str(file_path).startswith(str(USER_DATA_DIR.resolve())):
            self.send_error(HTTPStatus.FORBIDDEN)
            return
        if not file_path.is_file():
            self.send_error(HTTPStatus.NOT_FOUND)
            return

        mime = mimetypes.guess_type(str(file_path))[0] or "application/octet-stream"
        data = file_path.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        if parsed.path.startswith("/user_data/"):
            self._handle_user_data(parsed.path)
            return
        if parsed.path == "/debug/settings":
            self._send_json(HTTPStatus.OK, load_settings_payload())
            return
        if parsed.path == "/debug/knowledge":
            query = parse_qs(parsed.query)
            include_sensitive = (query.get("include_sensitive") or ["false"])[
                0
            ].strip().lower() in {"1", "true", "yes"}
            self._send_json(
                HTTPStatus.OK,
                load_knowledge_payload(include_sensitive=include_sensitive),
            )
            return
        if parsed.path == "/debug/knowledge/doctor/report":
            self._send_json(HTTPStatus.OK, load_knowledge_doctor_report_payload())
            return
        if parsed.path == "/debug/memory":
            query = parse_qs(parsed.query)
            session_key = (query.get("session_key") or [None])[0]
            self._send_json(HTTPStatus.OK, load_memory_payload(session_key=session_key))
            return
        if parsed.path == "/debug/turn_traces":
            query = parse_qs(parsed.query)
            session_key = (query.get("session_key") or [None])[0]
            raw_limit = (query.get("limit") or ["50"])[0]
            if not isinstance(session_key, str) or not session_key:
                self._send_json(
                    HTTPStatus.BAD_REQUEST, {"error": "Missing session_key"}
                )
                return
            try:
                limit = int(raw_limit)
            except ValueError:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid limit"})
                return
            self._send_json(
                HTTPStatus.OK,
                load_traces_payload(session_key=session_key, limit=limit),
            )
            return
        if parsed.path == "/debug/compression_traces":
            query = parse_qs(parsed.query)
            session_key = (query.get("session_key") or [None])[0]
            raw_limit = (query.get("limit") or ["20"])[0]
            if not isinstance(session_key, str) or not session_key:
                self._send_json(
                    HTTPStatus.BAD_REQUEST, {"error": "Missing session_key"}
                )
                return
            try:
                limit = int(raw_limit)
            except ValueError:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid limit"})
                return
            self._send_json(
                HTTPStatus.OK,
                load_compression_traces_payload(session_key=session_key, limit=limit),
            )
            return
        if parsed.path == "/debug/compression_traces/detail":
            query = parse_qs(parsed.query)
            session_key = (query.get("session_key") or [None])[0]
            compression_id = (query.get("compression_id") or [None])[0]
            if not isinstance(session_key, str) or not session_key:
                self._send_json(
                    HTTPStatus.BAD_REQUEST, {"error": "Missing session_key"}
                )
                return
            if not isinstance(compression_id, str) or not compression_id:
                self._send_json(
                    HTTPStatus.BAD_REQUEST, {"error": "Missing compression_id"}
                )
                return
            self._send_json(
                HTTPStatus.OK,
                load_compression_trace_detail_payload(
                    session_key=session_key, compression_id=compression_id
                ),
            )
            return
        if parsed.path == "/debug/sessions":
            self._send_json(HTTPStatus.OK, load_sessions_payload())
            return
        if parsed.path.startswith("/debug/sessions/"):
            session_key = unquote(parsed.path.removeprefix("/debug/sessions/"))
            if not session_key:
                self.send_error(HTTPStatus.BAD_REQUEST, "Missing session key")
                return
            try:
                payload = load_session_payload(session_key)
            except FileNotFoundError:
                self.send_error(HTTPStatus.NOT_FOUND, "Transcript not found")
                return
            self._send_json(HTTPStatus.OK, payload)
            return
        return super().do_GET()

    def end_headers(self) -> None:
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def _send_json(self, status: HTTPStatus, payload: dict[str, object]) -> None:
        encoded = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)

    def log_message(self, format: str, *args) -> None:  # noqa: A003
        del format, args
        return


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Local debug web UI server for nanobot."
    )
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument(
        "--upload-dir",
        default=os.environ.get("NANOBOT_WEBUI_UPLOAD_DIR", str(DEFAULT_UPLOAD_DIR)),
    )
    args = parser.parse_args(argv)

    repo_root = Path(__file__).resolve().parent.parent
    ui_root = repo_root / "webui"
    upload_dir = Path(args.upload_dir).expanduser().resolve()

    handler = partial(DebugWebUiHandler, ui_root=ui_root, upload_dir=upload_dir)
    ThreadingHTTPServer.allow_reuse_address = True
    ThreadingHTTPServer.daemon_threads = True
    server = ThreadingHTTPServer((args.host, args.port), handler)
    print(f"nanobot web UI available at http://{args.host}:{args.port}")
    print(f"staging uploads in {upload_dir}")

    import signal
    import threading

    def _signal_shutdown(*_: object) -> None:
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGINT, _signal_shutdown)
    signal.signal(signal.SIGTERM, _signal_shutdown)

    try:
        server.serve_forever()
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
