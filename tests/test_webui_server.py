import json
from pathlib import Path

import pytest
from memstore.store import MemStore
from memstore.types import MemoryItem as StoreMemoryItem
from memstore.types import Session as MemstoreSession
from memstore.types import SourceItem, SourceType

from nanobot.core.json_trace_store import JsonTraceStore
from nanobot.core.turn_compression_trace import TurnCompressionTrace
from nanobot.core.turn_compression_trace_store import TurnCompressionTraceStore
from nanobot.core.turn_trace import TurnTrace
from nanobot.knowledge.backend import KnowledgeBackend
from nanobot.knowledge.models import Entity
from nanobot.knowledge.store import KnowledgeStore
from nanobot.knowledge.temporal import TemporalOverride
from nanobot.webui_server import (
    MAX_UPLOAD_BYTES,
    delete_session_payload,
    hard_delete_knowledge_entity_payload,
    hard_delete_knowledge_item_payload,
    load_compression_trace_detail_payload,
    load_compression_traces_payload,
    load_knowledge_doctor_report_payload,
    load_knowledge_payload,
    load_memory_payload,
    load_session_payload,
    load_sessions_payload,
    load_settings_payload,
    load_traces_payload,
    run_knowledge_doctor_payload,
    stage_upload,
)


def _write_test_config(config_path: Path, workspace: Path, db_path: Path) -> None:
    config_path.write_text(
        json.dumps(
            {
                "agents": {"defaults": {"workspace": str(workspace)}},
                "memstore": {"enabled": True, "dbPath": str(db_path)},
            }
        ),
        encoding="utf-8",
    )


def _make_store(tmp_path: Path) -> tuple[MemStore, Path, Path]:
    """Return (store, config_path, workspace) wired together in tmp_path."""
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    db_path = tmp_path / "memory.db"
    config_path = tmp_path / "config.json"
    _write_test_config(config_path, workspace, db_path)
    store = MemStore(db_path)
    return store, config_path, workspace


def _remember_graph(
    backend: KnowledgeBackend,
    *,
    entities: list[dict] | None = None,
    properties: list[dict] | None = None,
    relations: list[dict] | None = None,
) -> None:
    backend.remember_graph(
        entities=entities or [],
        properties=properties or [],
        relations=relations or [],
    )


def _add_session(
    store: MemStore,
    session_key: str,
    turns: list[list[dict]],
) -> str:
    """Create a session and append source items. Returns UUID session_id."""
    ms = store.create_session(MemstoreSession(user_id="local", name=session_key))
    for turn_messages in turns:
        store.append_source_item(
            SourceItem(
                source_type=SourceType.CHAT_TURN,
                user_id="local",
                session_id=ms.session_id,
                content=turn_messages,
            )
        )
    return ms.session_id


def _write_trace(
    workspace: Path,
    *,
    session_key: str,
    trace_id: str,
    created_at: str,
    request_summary: str,
) -> None:
    store = JsonTraceStore(workspace)
    store.save(
        TurnTrace(
            session_key=session_key,
            channel="ws",
            chat_id="chat-1",
            turn_id=f"turn-{trace_id}",
            trace_id=trace_id,
            created_at=created_at,
            request_summary=request_summary,
            completed=True,
        )
    )


def test_stage_upload_writes_image_file(tmp_path: Path) -> None:
    body = b"\x89PNG\r\n\x1a\npayload"
    staged = stage_upload(
        filename="sample.png",
        content_type="image/png",
        body=body,
        upload_dir=tmp_path,
    )

    assert staged.exists()
    assert staged.suffix == ".png"
    assert staged.read_bytes() == body


def test_stage_upload_rejects_non_image_type(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="Unsupported content type"):
        stage_upload(
            filename="notes.txt",
            content_type="text/plain",
            body=b"hello",
            upload_dir=tmp_path,
        )


def test_stage_upload_rejects_large_payload(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="size limit"):
        stage_upload(
            filename="big.png",
            content_type="image/png",
            body=b"x" * (MAX_UPLOAD_BYTES + 1),
            upload_dir=tmp_path,
        )


def test_load_settings_payload_redacts_config_and_loads_bootstrap_files(
    tmp_path: Path,
) -> None:
    config_path = tmp_path / "config.json"
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "SOUL.md").write_text("# soul\n\nprivate guidance", encoding="utf-8")
    config_path.write_text(
        json.dumps(
            {
                "agents": {
                    "defaults": {
                        "workspace": str(workspace),
                        "model": "gemini/gemini-2.5-flash",
                    }
                },
                "providers": {"gemini": {"apiKey": "super-secret"}},
            }
        ),
        encoding="utf-8",
    )

    payload = load_settings_payload(
        config_path=config_path,
        bootstrap_files=["SOUL.md", "AGENTS.md"],
    )

    assert payload["config_path"] == str(config_path.resolve())
    assert payload["workspace_path"] == str(workspace.resolve())
    assert payload["config_exists"] is True
    assert payload["config"]["providers"]["gemini"]["apiKey"] == "[redacted]"
    files = payload["bootstrap_files"]
    assert files[0]["name"] == "SOUL.md"
    assert files[0]["exists"] is True
    assert "private guidance" in files[0]["content"]
    assert files[1]["name"] == "AGENTS.md"
    assert files[1]["exists"] is False
    assert files[1]["content"] == ""


def test_load_knowledge_payload_returns_entities_and_public_properties(tmp_path: Path) -> None:
    config_path = tmp_path / "config.json"
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    db_path = tmp_path / "knowledge.db"
    config_path.write_text(
        json.dumps(
            {
                "agents": {"defaults": {"workspace": str(workspace)}},
                "knowledge": {"enabled": True, "dbPath": str(db_path)},
            }
        ),
        encoding="utf-8",
    )
    store = KnowledgeStore(db_path)
    try:
        backend = KnowledgeBackend(store)
        store.ensure_learned_predicate("favorite_snack")
        result = backend.remember_graph(
            entities=[{"ref": "home", "type": "place", "name": "Home"}],
            properties=[
                {"entity_ref": "home", "key": "address.city", "value": "Example City"},
                {"entity_ref": "home", "key": "address.street", "value": "1 Infinite Loop"},
            ],
        )
        backend.confirm_write(confirmation_id=result.writes[1].pending_id or "")
    finally:
        store.close()

    payload = load_knowledge_payload(config_path=config_path)

    assert payload["enabled"] is True
    assert payload["db_path"] == str(db_path)
    assert payload["counts"]["entities"] == 1
    assert payload["counts"]["entity_cards"] == 1
    assert payload["counts"]["predicates"] > 0
    assert payload["counts"]["changes"] == 2
    assert payload["entities"][0]["canonical_name"] == "Home"
    predicates = {item["predicate"]: item for item in payload["predicates"]}
    assert predicates["address.city"]["tier"] == "curated"
    assert predicates["address.city"]["value_type"] == "address"
    assert predicates["address.city"]["default_sensitivity"] == "normal"
    assert predicates["favorite_snack"]["tier"] == "learned"
    assert [item["key"] for item in payload["properties"]] == ["address.city"]
    assert [
        item["key"] for item in payload["entity_cards"][0]["properties"]
    ] == ["address.city"]
    assert payload["properties"][0]["entity_label"] == "Home"
    assert payload["properties"][0]["entity_name"] == "Home"
    assert payload["properties"][0]["entity_id"].startswith("place:")
    assert payload["changes"][0]["operation"] == "set"
    assert payload["changes"][0]["key"] == "address.street"
    assert payload["changes"][0]["after"]["value"] == "[redacted]"
    assert payload["changes"][0]["after"]["redacted"] is True

    sensitive = load_knowledge_payload(
        config_path=config_path,
        include_sensitive=True,
    )
    assert {item["key"] for item in sensitive["properties"]} == {
        "address.city",
        "address.street",
    }
    assert {item["key"] for item in sensitive["entity_cards"][0]["properties"]} == {
        "address.city",
        "address.street",
    }
    assert sensitive["changes"][0]["after"]["value"] == "1 Infinite Loop"


def test_load_knowledge_payload_lists_and_redacts_temporal_overrides(
    tmp_path: Path,
) -> None:
    config_path = tmp_path / "config.json"
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    db_path = tmp_path / "knowledge.db"
    config_path.write_text(
        json.dumps(
            {
                "agents": {"defaults": {"workspace": str(workspace)}},
                "knowledge": {"enabled": True, "dbPath": str(db_path)},
            }
        ),
        encoding="utf-8",
    )
    store = KnowledgeStore(db_path)
    try:
        store.upsert_entity(
            Entity(
                id="person:example",
                entity_type="person",
                canonical_name="Example Person",
            )
        )
        store.upsert_temporal_override(
            TemporalOverride(
                id="override:example",
                subject_entity_id="person:example",
                predicate="work.status",
                kind="property",
                value="parental_leave",
                sensitivity="private",
                effective_from="2099-07-10T00:00:00Z",
                effective_to="2099-08-04T00:00:00Z",
            )
        )
    finally:
        store.close()

    redacted = load_knowledge_payload(config_path=config_path)

    assert redacted["counts"]["temporal_overrides"] == 1
    assert redacted["counts"]["temporal_active"] == 0
    assert redacted["counts"]["temporal_scheduled"] == 1
    assert redacted["counts"]["temporal_expired"] == 0
    row = redacted["temporal_overrides"][0]
    assert row["override_id"] == "override:example"
    assert row["subject_label"] == "Example Person"
    assert row["predicate"] == "work.status"
    assert row["temporal_status"] == "scheduled"
    assert row["value"] == "[redacted]"
    assert row["redacted"] is True

    sensitive = load_knowledge_payload(
        config_path=config_path,
        include_sensitive=True,
    )
    assert sensitive["temporal_overrides"][0]["value"] == "parental_leave"
    assert sensitive["temporal_overrides"][0]["redacted"] is False


def test_load_knowledge_payload_separates_edge_labels_from_entity_ids(
    tmp_path: Path,
) -> None:
    config_path = tmp_path / "config.json"
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    db_path = tmp_path / "knowledge.db"
    config_path.write_text(
        json.dumps(
            {
                "agents": {"defaults": {"workspace": str(workspace)}},
                "knowledge": {"enabled": True, "dbPath": str(db_path)},
            }
        ),
        encoding="utf-8",
    )
    store = KnowledgeStore(db_path)
    try:
        backend = KnowledgeBackend(store)
        _remember_graph(
            backend,
            entities=[{"ref": "child", "type": "person", "name": "Baby Example"}],
            relations=[
                {
                    "subject_ref": "self",
                    "relation_type": "family.child",
                    "object_ref": "child",
                }
            ],
        )
    finally:
        store.close()

    payload = load_knowledge_payload(config_path=config_path, include_sensitive=True)
    family_relation = next(
        item for item in payload["relations"] if item["relation_type"] == "family.child"
    )

    assert family_relation["subject_entity_id"].startswith("person:")
    assert family_relation["object_entity_id"].startswith("person:")
    assert family_relation["object_label"] == "Baby Example"
    assert family_relation["object_name"] == "Baby Example"


def test_load_knowledge_payload_sorts_knowledge_rows_newest_first(
    tmp_path: Path,
) -> None:
    config_path = tmp_path / "config.json"
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    db_path = tmp_path / "knowledge.db"
    config_path.write_text(
        json.dumps(
            {
                "agents": {"defaults": {"workspace": str(workspace)}},
                "knowledge": {"enabled": True, "dbPath": str(db_path)},
            }
        ),
        encoding="utf-8",
    )
    store = KnowledgeStore(db_path)
    try:
        backend = KnowledgeBackend(store)
        _remember_graph(
            backend,
            entities=[
                {"ref": "home", "type": "place", "name": "Home"},
                {"ref": "baby", "type": "person", "name": "Baby Example"},
            ],
            properties=[
                {"entity_ref": "home", "key": "address.city", "value": "Example City"},
                {"entity_ref": "baby", "key": "profile.name", "value": "Baby Example"},
            ],
        )
        store._conn.execute(
            "UPDATE knowledge_entities SET updated_at = ? WHERE canonical_name = ?",
            ("2026-01-01T00:00:00+00:00", "Home"),
        )
        store._conn.execute(
            "UPDATE knowledge_entities SET updated_at = ? WHERE canonical_name = ?",
            ("2026-01-02T00:00:00+00:00", "Baby Example"),
        )
        home = store.search_entities(text="Home")[0]
        baby = store.search_entities(text="Baby Example")[0]
        home_props = dict(home.properties)
        baby_props = dict(baby.properties)
        for record in home_props.values():
            if record["predicate"] == "address.city":
                record["updated_at"] = "2026-01-01T00:00:00+00:00"
        for record in baby_props.values():
            if record["predicate"] == "profile.name":
                record["updated_at"] = "2026-01-02T00:00:00+00:00"
        store._conn.execute(
            "UPDATE knowledge_entities SET properties_json = ? WHERE id = ?",
            (json.dumps(home_props), home.id),
        )
        store._conn.execute(
            "UPDATE knowledge_entities SET properties_json = ? WHERE id = ?",
            (json.dumps(baby_props), baby.id),
        )
        store._conn.commit()
    finally:
        store.close()

    payload = load_knowledge_payload(config_path=config_path)

    assert [entity["canonical_name"] for entity in payload["entities"]] == [
        "Baby Example",
        "Home",
    ]
    assert [item["key"] for item in payload["properties"]] == [
        "profile.name",
        "address.city",
    ]


def test_load_knowledge_payload_does_not_create_missing_database(
    tmp_path: Path,
) -> None:
    config_path = tmp_path / "config.json"
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    db_path = tmp_path / "missing-knowledge.db"
    config_path.write_text(
        json.dumps(
            {
                "agents": {"defaults": {"workspace": str(workspace)}},
                "knowledge": {"enabled": True, "dbPath": str(db_path)},
            }
        ),
        encoding="utf-8",
    )

    payload = load_knowledge_payload(config_path=config_path)

    assert payload["enabled"] is True
    assert payload["db_exists"] is False
    assert payload["counts"] == {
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
    }
    assert payload["entity_cards"] == []
    assert payload["changes"] == []
    assert not db_path.exists()


def test_load_knowledge_doctor_report_payload_does_not_run_doctor(
    tmp_path: Path,
) -> None:
    config_path = tmp_path / "config.json"
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    db_path = tmp_path / "missing-knowledge.db"
    config_path.write_text(
        json.dumps(
            {
                "agents": {"defaults": {"workspace": str(workspace)}},
                "knowledge": {"enabled": True, "dbPath": str(db_path)},
            }
        ),
        encoding="utf-8",
    )

    payload = load_knowledge_doctor_report_payload(config_path=config_path)

    assert payload["enabled"] is True
    assert payload["db_exists"] is False
    assert payload["report_exists"] is False
    assert payload["report"] is None
    assert not db_path.exists()


def test_run_knowledge_doctor_payload_persists_latest_report(tmp_path: Path) -> None:
    config_path = tmp_path / "config.json"
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    db_path = tmp_path / "knowledge.db"
    config_path.write_text(
        json.dumps(
            {
                "agents": {"defaults": {"workspace": str(workspace)}},
                "knowledge": {"enabled": True, "dbPath": str(db_path)},
            }
        ),
        encoding="utf-8",
    )
    store = KnowledgeStore(db_path)
    try:
        store.upsert_entity(
            Entity(
                id="person:one",
                entity_type="person",
                canonical_name="Example Person",
                aliases=["Example Person"],
            )
        )
        store.upsert_entity(
            Entity(
                id="person:two",
                entity_type="person",
                canonical_name="Example Person",
                aliases=["Example Person"],
            )
        )
    finally:
        store.close()

    payload = run_knowledge_doctor_payload(
        config_path=config_path,
        include_info=True,
    )
    report_payload = load_knowledge_doctor_report_payload(config_path=config_path)

    assert payload["report_exists"] is True
    assert payload["report"]["summary"]["warning"] >= 1
    assert payload["report"]["include_info"] is True
    assert any(
        issue["kind"] == "duplicate_entity_candidate"
        for issue in payload["report"]["issues"]
    )
    assert Path(payload["latest_path"]).exists()
    assert Path(payload["report"]["report_path"]).exists()
    assert report_payload["report_exists"] is True
    assert report_payload["report"]["generated_at"] == payload["report"]["generated_at"]


def test_hard_delete_knowledge_entity_payload_cascades_attached_items(
    tmp_path: Path,
) -> None:
    config_path = tmp_path / "config.json"
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    db_path = tmp_path / "knowledge.db"
    config_path.write_text(
        json.dumps(
            {
                "agents": {"defaults": {"workspace": str(workspace)}},
                "knowledge": {"enabled": True, "dbPath": str(db_path)},
            }
        ),
        encoding="utf-8",
    )
    store = KnowledgeStore(db_path)
    try:
        backend = KnowledgeBackend(store)
        _remember_graph(
            backend,
            entities=[{"ref": "child", "type": "person", "name": "Baby Example"}],
            properties=[
                {"entity_ref": "child", "key": "profile.name", "value": "Baby Example"},
                {"entity_ref": "child", "key": "profile.gender", "value": "male"},
            ],
            relations=[
                {
                    "subject_ref": "self",
                    "relation_type": "family.child",
                    "object_ref": "child",
                }
            ],
        )
        child = backend.search_entities(query="Baby Example", entity_types=["person"])[0]
    finally:
        store.close()

    result = hard_delete_knowledge_entity_payload(
        child.entity_id,
        config_path=config_path,
    )
    payload = load_knowledge_payload(config_path=config_path, include_sensitive=True)

    assert result["deleted"] is True
    assert result["counts"] == {"entities": 1, "properties": 2, "relations": 2}
    assert payload["counts"]["entities"] == 1
    assert payload["counts"]["properties"] == 1
    assert payload["counts"]["relations"] == 0
    assert payload["counts"]["entity_cards"] == 1
    assert payload["counts"]["predicates"] > 0
    assert payload["counts"]["changes"] >= 1
    assert [item["key"] for item in payload["properties"]] == ["account.user_id"]


def test_hard_delete_knowledge_item_payload_removes_one_property(
    tmp_path: Path,
) -> None:
    config_path = tmp_path / "config.json"
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    db_path = tmp_path / "knowledge.db"
    config_path.write_text(
        json.dumps(
            {
                "agents": {"defaults": {"workspace": str(workspace)}},
                "knowledge": {"enabled": True, "dbPath": str(db_path)},
            }
        ),
        encoding="utf-8",
    )
    store = KnowledgeStore(db_path)
    try:
        backend = KnowledgeBackend(store)
        _remember_graph(
            backend,
            entities=[{"ref": "home", "type": "place", "name": "Home"}],
            properties=[
                {"entity_ref": "home", "key": "address.city", "value": "Example City"},
            ],
        )
        item = backend.list_items(
            subject="home",
            predicates=["address.city"],
        )[0]
    finally:
        store.close()

    result = hard_delete_knowledge_item_payload(item.item_id, config_path=config_path)
    payload = load_knowledge_payload(config_path=config_path, include_sensitive=True)

    assert result["deleted"] is True
    assert payload["counts"]["entities"] == 1
    assert payload["counts"]["properties"] == 0
    assert payload["counts"]["relations"] == 0
    assert payload["counts"]["entity_cards"] == 1
    assert payload["counts"]["predicates"] > 0
    assert payload["counts"]["changes"] == 0


def test_load_sessions_payload_lists_sessions(tmp_path: Path) -> None:
    store, config_path, workspace = _make_store(tmp_path)
    _add_session(
        store,
        "ws:chat-1",
        [
            [
                {"role": "user", "content": "How is the weather today at Example City?"},
                {"role": "assistant", "content": "Sunny and mild."},
            ]
        ],
    )
    _add_session(
        store,
        "ws:chat-2",
        [[{"role": "user", "content": "Show me the latest trace output"}]],
    )

    payload = load_sessions_payload(config_path=config_path, workspace_path=workspace)

    sessions = payload["sessions"]
    assert payload["workspace_path"] == str(workspace.resolve())
    assert len(sessions) == 2
    keys = [s["key"] for s in sessions]
    assert "ws:chat-1" in keys
    assert "ws:chat-2" in keys
    chat2 = next(s for s in sessions if s["key"] == "ws:chat-2")
    assert chat2["title"] == "Show me the latest trace output"


def test_load_session_payload_returns_full_entries(tmp_path: Path) -> None:
    store, config_path, workspace = _make_store(tmp_path)
    _add_session(
        store,
        "ws:chat-1",
        [
            [
                {
                    "role": "user",
                    "message_id": "msg-1",
                    "content": [
                        {"type": "text", "text": "Look at this image"},
                        {"type": "image_url", "image_url": {"url": "/tmp/demo.png"}},
                    ],
                },
                {"role": "assistant", "content": "I can see the image."},
            ]
        ],
    )

    payload = load_session_payload("ws:chat-1", config_path=config_path)

    session = payload["session"]
    assert session["key"] == "ws:chat-1"
    assert session["message_count"] == 2
    assert session["title"] == "Look at this image"
    assert len(session["entries"]) == 2
    assert session["entries"][0]["message_id"] == "msg-1"
    assert session["entries"][0]["content"][1]["image_url"]["url"] == "/tmp/demo.png"


def test_load_session_payload_stitches_multiple_turns(tmp_path: Path) -> None:
    store, config_path, workspace = _make_store(tmp_path)
    _add_session(
        store,
        "ws:chat-1",
        [
            [
                {"role": "user", "content": "day one user"},
                {"role": "assistant", "content": "day one assistant"},
            ],
            [
                {"role": "user", "content": "day two user"},
                {"role": "assistant", "content": "day two assistant"},
            ],
        ],
    )

    payload = load_session_payload("ws:chat-1", config_path=config_path)

    session = payload["session"]
    assert session["message_count"] == 4
    assert [entry["content"] for entry in session["entries"]] == [
        "day one user",
        "day one assistant",
        "day two user",
        "day two assistant",
    ]
    assert session["title"] == "day one user"


def test_load_memory_payload_returns_memory_lineage(tmp_path: Path) -> None:
    store, config_path, workspace = _make_store(tmp_path)
    session_id = _add_session(
        store,
        "ws:chat-memory",
        [
            [
                {"role": "user", "content": "I prefer short morning briefings."},
                {"role": "assistant", "content": "Got it."},
            ]
        ],
    )
    source = store.list_source_items(
        user_id="local",
        session_id=session_id,
        limit=1,
        order="desc",
    )[0]
    store.add_memory_items(
        items=[
            StoreMemoryItem(
                user_id="local",
                session_id=session_id,
                source_item_id=source.id,
                memory_kind="conversation",
                memory_level="L2",
                text="The user prefers short morning briefings.",
                metadata={"confidence": 0.9},
            )
        ]
    )
    _write_compression_trace(workspace, "ws:chat-memory", "cmp-memory")

    payload = load_memory_payload(config_path=config_path, workspace_path=workspace)

    assert payload["enabled"] is True
    assert payload["db_exists"] is True
    assert payload["counts"]["sessions"] == 1
    assert payload["counts"]["source_items"] == 1
    assert payload["counts"]["memory_items"] == 1
    assert payload["counts"]["compression_runs"] == 1
    assert payload["sessions"][0]["session_key"] == "ws:chat-memory"
    assert (
        payload["source_items"][0]["preview"]
        == "user: I prefer short morning briefings. / assistant: Got it."
    )
    memory = payload["memory_items"][0]
    assert memory["text"] == "The user prefers short morning briefings."
    assert memory["memory_level"] == "L2"
    assert memory["source_item_id"] == source.id
    assert (
        memory["source_preview"]
        == "user: I prefer short morning briefings. / assistant: Got it."
    )
    compression = payload["compression_runs"][0]
    assert compression["compression_id"] == "cmp-memory"
    assert compression["has_trace"] is True
    assert compression["trace_status"] == "available"
    assert (
        compression["target_preview"]
        == "user: I prefer short morning briefings. / assistant: Got it."
    )
    assert compression["produced_preview"] == "item-0 / item-1"
    assert compression["filtered_item_count"] == 1
    assert compression["filtered_preview"] == "Current weather is sunny."
    assert compression["prev_turns"][0]["source_item_id"] == "s0"
    assert compression["target_turns"][0]["source_item_id"] == "s1"
    assert compression["lookahead_turns"][0]["source_item_id"] == "s2"
    assert compression["l2_context"][0]["text"] == "Previous memory"
    assert compression["prompt_messages"][0]["content"] == "compress system prompt"
    assert compression["raw_llm_output"] == '[{"text": "item-0"}]'


def test_load_memory_payload_exposes_value_free_compression_quality(
    tmp_path: Path,
) -> None:
    store, config_path, workspace = _make_store(tmp_path)
    _add_session(
        store,
        "ws:quality",
        [[{"role": "user", "content": "Please remember this."}]],
    )
    graph_result = {
        "status": "written",
        "entities": [
            {
                "ref": "child",
                "status": "resolved",
                "entity": {
                    "entity_id": "person-child",
                    "entity_type": "person",
                    "canonical_name": "Private Example Name",
                },
            }
        ],
        "predicates": [
            {
                "predicate": "healthcare.pediatrician",
                "status": "existing",
                "record": {
                    "value_type": "entity_ref",
                    "cardinality": "single_edge",
                    "default_sensitivity": "private",
                    "description": "A private provider relationship.",
                },
            }
        ],
        "results": [
            {
                "input": {
                    "kind": "property",
                    "predicate": "profile.birth_date",
                    "predicate_source": "existing",
                    "value": "2024-11-20",
                },
                "status": "written",
                "predicate": "profile.birth_date",
                "value": "2024-11-20",
                "item_id": "item-birth-date",
                "subject_entity_id": "person-child",
                "sensitivity": "private",
            },
            {
                "input": {
                    "kind": "relation",
                    "predicate": "healthcare.pediatrician",
                    "predicate_source": "existing",
                    "object": "doctor",
                },
                "status": "written",
                "predicate": "healthcare.pediatrician",
                "item_id": "item-pediatrician",
                "subject_entity_id": "person-child",
                "object_entity_id": "person-doctor",
                "sensitivity": "private",
            },
        ],
        "delete_results": [],
    }
    confirm_result = {
        "status": "written",
        "predicate": "contact.phone",
        "value": "555-0100",
        "item_id": "item-phone",
        "subject_entity_id": "person-child",
        "sensitivity": "secret",
    }
    trace = TurnCompressionTrace(
        session_key="ws:quality",
        compression_id="cmp-quality",
        target_turns=[
            {
                "source_item_id": "source-quality",
                "messages": [
                    {"role": "user", "content": "Please remember this."},
                    {
                        "role": "assistant",
                        "tool_calls": [
                            {
                                "id": "call-graph",
                                "function": {"name": "remember_graph"},
                            },
                            {
                                "id": "call-confirm",
                                "function": {"name": "confirm_knowledge_write"},
                            },
                        ],
                    },
                    {
                        "role": "tool",
                        "tool_call_id": "call-graph",
                        "content": json.dumps(graph_result),
                    },
                    {
                        "role": "tool",
                        "tool_call_id": "call-confirm",
                        "content": json.dumps(confirm_result),
                    },
                ],
            }
        ],
        produced_items=[{"text": "A pediatrician relationship was recorded."}],
        filtered_items=[
            {"text": "The current weather is sunny.", "drop_reason": "volatile_weather"}
        ],
        success=True,
    )
    TurnCompressionTraceStore(workspace).save(trace)

    payload = load_memory_payload(config_path=config_path, workspace_path=workspace)

    quality = payload["compression_runs"][0]["quality"]
    assert quality["available"] is True
    assert quality["target_turns"] == [
        {"source_item_id": "source-quality", "preview": "user: Please remember this."}
    ]
    assert quality["produced_memories"] == [
        {"text": "A pediatrician relationship was recorded."}
    ]
    assert quality["filtered_candidates"] == [
        {"text": "The current weather is sunny.", "drop_reason": "volatile_weather"}
    ]
    writes = quality["related_knowledge_writes"]
    assert [write["predicate"] for write in writes if "predicate" in write] == [
        "healthcare.pediatrician",
        "profile.birth_date",
        "healthcare.pediatrician",
        "contact.phone",
    ]
    assert writes[0]["entity_type"] == "person"
    assert writes[1]["operation"] == "predicate"
    assert writes[2]["kind"] == "property"
    assert writes[3]["kind"] == "relation"
    assert writes[4]["operation"] == "confirm"
    rendered = json.dumps(quality)
    assert "Private Example Name" not in rendered
    assert "2024-11-20" not in rendered
    assert "555-0100" not in rendered


def test_load_memory_payload_defaults_to_latest_session(tmp_path: Path) -> None:
    store, config_path, workspace = _make_store(tmp_path)
    old_session_id = _add_session(
        store,
        "ws:old",
        [[{"role": "user", "content": "old session"}]],
    )
    old_source = store.list_source_items(
        user_id="local",
        session_id=old_session_id,
        limit=1,
        order="desc",
    )[0]
    store.add_memory_items(
        items=[
            StoreMemoryItem(
                user_id="local",
                session_id=old_session_id,
                source_item_id=old_source.id,
                memory_kind="conversation",
                memory_level="L2",
                text="Old session memory.",
            )
        ]
    )

    latest_session_id = _add_session(
        store,
        "ws:latest",
        [[{"role": "user", "content": "latest session"}]],
    )
    latest_source = store.list_source_items(
        user_id="local",
        session_id=latest_session_id,
        limit=1,
        order="desc",
    )[0]
    store.add_memory_items(
        items=[
            StoreMemoryItem(
                user_id="local",
                session_id=latest_session_id,
                source_item_id=latest_source.id,
                memory_kind="conversation",
                memory_level="L2",
                text="Latest session memory.",
            )
        ]
    )

    payload = load_memory_payload(config_path=config_path, workspace_path=workspace)

    assert payload["default_session_key"] == "ws:latest"
    assert payload["selected_session_key"] == "ws:latest"
    assert payload["session_scope"] == "session"
    assert [item["text"] for item in payload["memory_items"]] == [
        "Latest session memory."
    ]
    assert [item["session_key"] for item in payload["source_items"]] == ["ws:latest"]


def test_load_memory_payload_can_load_all_sessions(tmp_path: Path) -> None:
    store, config_path, workspace = _make_store(tmp_path)
    for session_key in ("ws:one", "ws:two"):
        session_id = _add_session(
            store,
            session_key,
            [[{"role": "user", "content": f"{session_key} source"}]],
        )
        source = store.list_source_items(
            user_id="local",
            session_id=session_id,
            limit=1,
            order="desc",
        )[0]
        store.add_memory_items(
            items=[
                StoreMemoryItem(
                    user_id="local",
                    session_id=session_id,
                    source_item_id=source.id,
                    memory_kind="conversation",
                    memory_level="L2",
                    text=f"{session_key} memory.",
                )
            ]
        )

    payload = load_memory_payload(
        config_path=config_path,
        workspace_path=workspace,
        session_key="all",
    )

    assert payload["selected_session_key"] == "all"
    assert payload["session_scope"] == "all"
    assert {item["session_key"] for item in payload["memory_items"]} == {
        "ws:one",
        "ws:two",
    }
    assert {item["session_key"] for item in payload["source_items"]} == {
        "ws:one",
        "ws:two",
    }


def test_load_memory_payload_handles_missing_compression_trace_detail(
    tmp_path: Path,
) -> None:
    store, config_path, workspace = _make_store(tmp_path)
    _add_session(
        store,
        "ws:chat-memory",
        [[{"role": "user", "content": "hello"}]],
    )
    _write_compression_trace(workspace, "ws:chat-memory", "cmp-missing")
    for path in (workspace / "debug" / "memory_traces").rglob("cmp-missing.json"):
        path.unlink()

    payload = load_memory_payload(config_path=config_path, workspace_path=workspace)

    compression = payload["compression_runs"][0]
    assert compression["compression_id"] == "cmp-missing"
    assert compression["has_trace"] is False
    assert compression["trace_status"] == "missing"
    assert compression["prompt_messages"] == []
    assert compression["target_turns"] == []


def test_load_memory_payload_handles_disabled_memstore(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    config_path = tmp_path / "config.json"
    db_path = tmp_path / "memory.db"
    config_path.write_text(
        json.dumps(
            {
                "agents": {"defaults": {"workspace": str(workspace)}},
                "memstore": {"enabled": False, "dbPath": str(db_path)},
            }
        ),
        encoding="utf-8",
    )

    payload = load_memory_payload(config_path=config_path)

    assert payload["enabled"] is False
    assert payload["db_exists"] is False
    assert payload["memory_items"] == []
    assert payload["source_items"] == []
    assert payload["counts"]["memory_items"] == 0


def test_load_memory_payload_does_not_create_missing_database(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    config_path = tmp_path / "config.json"
    db_path = tmp_path / "missing-memory.db"
    _write_test_config(config_path, workspace, db_path)

    payload = load_memory_payload(config_path=config_path)

    assert payload["enabled"] is True
    assert payload["db_exists"] is False
    assert not db_path.exists()
    assert payload["counts"]["source_items"] == 0
    assert payload["counts"]["memory_items"] == 0


def test_delete_session_payload_removes_session_and_traces(tmp_path: Path) -> None:
    store, config_path, workspace = _make_store(tmp_path)
    _add_session(
        store,
        "ws:chat-1",
        [[{"role": "user", "content": "hello"}]],
    )
    _write_trace(
        workspace,
        session_key="ws:chat-1",
        trace_id="trace-1",
        created_at="2026-04-03T18:10:00+00:00",
        request_summary="hello",
    )

    payload = delete_session_payload("ws:chat-1", config_path=config_path)

    assert payload["deleted"] is True
    assert payload["deleted_session"] is True
    assert payload["deleted_traces"] is True
    assert not (workspace / "debug" / "turn_traces" / "ws_chat-1").exists()


def test_delete_session_payload_is_idempotent_for_missing_session(
    tmp_path: Path,
) -> None:
    _, config_path, workspace = _make_store(tmp_path)

    payload = delete_session_payload("ws:missing", config_path=config_path)

    assert payload["deleted"] is False
    assert payload["deleted_session"] is False
    assert payload["deleted_traces"] is False


def test_load_traces_payload_lists_recent_traces_for_one_session(
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "workspace"
    _write_trace(
        workspace,
        session_key="ws:chat-1",
        trace_id="trace-1",
        created_at="2026-04-03T18:10:00+00:00",
        request_summary="first",
    )
    _write_trace(
        workspace,
        session_key="ws:chat-1",
        trace_id="trace-2",
        created_at="2026-04-03T19:10:00+00:00",
        request_summary="second",
    )

    payload = load_traces_payload(workspace_path=workspace, session_key="ws:chat-1")

    assert payload["workspace_path"] == str(workspace.resolve())
    assert [item["trace_id"] for item in payload["traces"]] == ["trace-1", "trace-2"]
    assert payload["traces"][1]["request_summary"] == "second"
    assert payload["session_key"] == "ws:chat-1"


def test_load_traces_payload_filters_by_session_key(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    _write_trace(
        workspace,
        session_key="ws:chat-1",
        trace_id="trace-1",
        created_at="2026-04-03T18:10:00+00:00",
        request_summary="first",
    )
    _write_trace(
        workspace,
        session_key="ws:chat-2",
        trace_id="trace-2",
        created_at="2026-04-03T19:10:00+00:00",
        request_summary="second",
    )

    payload = load_traces_payload(
        workspace_path=workspace, session_key="ws:chat-1", limit=10
    )

    assert payload["session_key"] == "ws:chat-1"
    assert [item["trace_id"] for item in payload["traces"]] == ["trace-1"]


def test_load_traces_payload_requires_session_key(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"

    with pytest.raises(ValueError, match="session_key is required"):
        load_traces_payload(workspace_path=workspace, session_key="")  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# load_compression_traces_payload / load_compression_trace_detail_payload
# ---------------------------------------------------------------------------


def _write_compression_trace(
    workspace: Path,
    session_key: str,
    compression_id: str,
    success: bool = True,
    produced_count: int = 2,
) -> TurnCompressionTrace:
    trace = TurnCompressionTrace(
        session_key=session_key,
        compression_id=compression_id,
        model="test-model",
        prev_turns=[
            {
                "source_item_id": "s0",
                "messages": [{"role": "user", "content": "previous context"}],
            }
        ],
        target_turns=[
            {
                "source_item_id": "s1",
                "messages": [
                    {"role": "user", "content": "I prefer short morning briefings."},
                    {"role": "assistant", "content": "Got it."},
                ],
            }
        ],
        lookahead_turns=[
            {
                "source_item_id": "s2",
                "messages": [{"role": "user", "content": "future correction"}],
            }
        ],
        l2_context=[{"id": "m0", "text": "Previous memory"}],
        prompt_messages=[
            {"role": "system", "content": "compress system prompt"},
            {"role": "user", "content": "## Target conversation\n[C1] ..."},
        ],
        raw_llm_output='[{"text": "item-0"}]',
        produced_items=[{"text": f"item-{i}"} for i in range(produced_count)],
        filtered_items=[
            {"text": "Current weather is sunny.", "drop_reason": "volatile_weather"}
        ],
        success=success,
        latency_ms=42.0,
    )
    store = TurnCompressionTraceStore(workspace)
    store.save(trace)
    return trace


def test_load_compression_traces_payload_lists_recent(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    _write_compression_trace(workspace, "chat-1", "c-1", success=True)
    _write_compression_trace(workspace, "chat-1", "c-2", success=False)

    payload = load_compression_traces_payload(
        workspace_path=workspace, session_key="chat-1"
    )

    assert payload["session_key"] == "chat-1"
    assert payload["workspace_path"] == str(workspace)
    ids = [t["compression_id"] for t in payload["traces"]]
    assert "c-1" in ids
    assert "c-2" in ids


def test_load_compression_traces_payload_filters_by_session(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    _write_compression_trace(workspace, "chat-1", "c-1")
    _write_compression_trace(workspace, "chat-2", "c-2")

    payload = load_compression_traces_payload(
        workspace_path=workspace, session_key="chat-1"
    )

    ids = [t["compression_id"] for t in payload["traces"]]
    assert ids == ["c-1"]


def test_load_compression_traces_payload_requires_session_key(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    with pytest.raises(ValueError, match="session_key is required"):
        load_compression_traces_payload(workspace_path=workspace, session_key="")  # type: ignore[arg-type]


def test_load_compression_traces_payload_empty_when_no_traces(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    payload = load_compression_traces_payload(
        workspace_path=workspace, session_key="chat-1"
    )
    assert payload["traces"] == []


def test_load_compression_trace_detail_returns_trace(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    _write_compression_trace(workspace, "chat-1", "c-abc", produced_count=3)

    payload = load_compression_trace_detail_payload(
        workspace_path=workspace, session_key="chat-1", compression_id="c-abc"
    )

    assert payload["found"] is True
    assert payload["trace"]["compression_id"] == "c-abc"
    assert payload["trace"]["session_key"] == "chat-1"
    assert len(payload["trace"]["produced_items"]) == 3


def test_load_compression_trace_detail_missing_returns_not_found(
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "workspace"
    payload = load_compression_trace_detail_payload(
        workspace_path=workspace, session_key="chat-1", compression_id="nonexistent"
    )
    assert payload["found"] is False
    assert payload["trace"] is None
