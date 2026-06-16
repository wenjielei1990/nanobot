import json
from pathlib import Path

import pytest

from nanobot.core.json_trace_store import JsonTraceStore
from nanobot.core.turn_trace import TurnTrace
from nanobot.session.jsonl_session_store import JsonlSessionStore
from nanobot.webui_server import (
    MAX_UPLOAD_BYTES,
    delete_session_payload,
    load_session_payload,
    load_sessions_payload,
    load_settings_payload,
    load_traces_payload,
    stage_upload,
)


def _write_transcript_shard(
    workspace: Path,
    session_key: str,
    day: str,
    entries: list[dict[str, object]],
) -> None:
    safe_key = session_key.replace(":", "_")
    path = workspace / "transcripts" / safe_key / f"{day}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        json.dumps(
            {"_type": "metadata", "key": session_key, "day": day}, ensure_ascii=False
        ),
        *[json.dumps(entry, ensure_ascii=False) for entry in entries],
    ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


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
        """
        {
          "agents": {
            "defaults": {
              "workspace": "%s",
              "model": "gemini/gemini-2.5-flash"
            }
          },
          "providers": {
            "gemini": {
              "apiKey": "super-secret"
            }
          }
        }
        """
        % workspace.as_posix(),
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


def test_load_sessions_payload_lists_recoverable_transcripts(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    _write_transcript_shard(
        workspace,
        "ws:chat-1",
        "2026-04-03",
        [
            {
                "role": "user",
                "message_id": "msg-1",
                "content": "How is the weather today at Santa Clara?",
                "timestamp": "2026-04-03T18:10:00+00:00",
            },
            {
                "role": "assistant",
                "content": "Sunny and mild.",
                "timestamp": "2026-04-03T18:10:02+00:00",
            },
        ],
    )
    _write_transcript_shard(
        workspace,
        "ws:chat-2",
        "2026-04-03",
        [
            {
                "role": "user",
                "message_id": "msg-2",
                "content": "Show me the latest trace output",
                "timestamp": "2026-04-03T19:10:00+00:00",
            }
        ],
    )

    payload = load_sessions_payload(workspace_path=workspace)

    sessions = payload["sessions"]
    assert payload["workspace_path"] == str(workspace.resolve())
    assert [item["key"] for item in sessions] == ["ws:chat-2", "ws:chat-1"]
    assert sessions[0]["title"] == "Show me the latest trace output"
    assert sessions[0]["preview"] == "Show me the latest trace output"
    assert sessions[1]["preview"] == "Sunny and mild."


def test_load_session_payload_returns_full_transcript_entries(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    _write_transcript_shard(
        workspace,
        "ws:chat-1",
        "2026-04-03",
        [
            {
                "role": "user",
                "message_id": "msg-1",
                "content": [
                    {"type": "text", "text": "Look at this image"},
                    {"type": "image_url", "image_url": {"url": "/tmp/demo.png"}},
                ],
                "timestamp": "2026-04-03T18:10:00+00:00",
            },
            {
                "role": "assistant",
                "content": "I can see the image.",
                "timestamp": "2026-04-03T18:10:02+00:00",
            },
        ],
    )

    payload = load_session_payload("ws:chat-1", workspace_path=workspace)

    session = payload["session"]
    assert session["key"] == "ws:chat-1"
    assert session["message_count"] == 2
    assert session["title"] == "Look at this image"
    assert len(session["entries"]) == 2
    assert session["entries"][0]["message_id"] == "msg-1"
    assert session["entries"][0]["content"][1]["image_url"]["url"] == "/tmp/demo.png"


def test_load_session_payload_stitches_daily_shards_in_order(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    _write_transcript_shard(
        workspace,
        "ws:chat-1",
        "2026-04-02",
        [
            {
                "role": "user",
                "message_id": "msg-1",
                "content": "day one user",
                "timestamp": "2026-04-02T23:58:00+00:00",
            },
            {
                "role": "assistant",
                "content": "day one assistant",
                "timestamp": "2026-04-02T23:58:02+00:00",
            },
        ],
    )
    _write_transcript_shard(
        workspace,
        "ws:chat-1",
        "2026-04-03",
        [
            {
                "role": "user",
                "message_id": "msg-2",
                "content": "day two user",
                "timestamp": "2026-04-03T00:01:00+00:00",
            },
            {
                "role": "assistant",
                "content": "day two assistant",
                "timestamp": "2026-04-03T00:01:02+00:00",
            },
        ],
    )

    payload = load_session_payload("ws:chat-1", workspace_path=workspace)

    session = payload["session"]
    assert session["message_count"] == 4
    assert [entry["content"] for entry in session["entries"]] == [
        "day one user",
        "day one assistant",
        "day two user",
        "day two assistant",
    ]
    assert session["title"] == "day one user"


def test_delete_session_payload_removes_all_session_artifacts(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    _write_transcript_shard(
        workspace,
        "ws:chat-1",
        "2026-04-03",
        [
            {
                "role": "user",
                "message_id": "msg-1",
                "content": "hello",
                "timestamp": "2026-04-03T18:10:00+00:00",
            }
        ],
    )
    session_store = JsonlSessionStore(workspace)
    session = session_store.get_or_create("ws:chat-1")
    session_store.append_entries(session, [{"role": "user", "content": "hello"}])
    session_store.save(session)
    _write_trace(
        workspace,
        session_key="ws:chat-1",
        trace_id="trace-1",
        created_at="2026-04-03T18:10:00+00:00",
        request_summary="hello",
    )

    payload = delete_session_payload("ws:chat-1", workspace_path=workspace)

    assert payload["deleted"] is True
    assert payload["deleted_transcript"] is True
    assert payload["deleted_session_checkpoint"] is True
    assert payload["deleted_traces"] is True
    assert not (workspace / "transcripts" / "ws_chat-1").exists()
    assert not (workspace / "sessions" / "ws_chat-1.jsonl").exists()
    assert not (workspace / "debug" / "traces" / "ws_chat-1").exists()


def test_delete_session_payload_is_idempotent_for_missing_session(
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "workspace"

    payload = delete_session_payload("ws:missing", workspace_path=workspace)

    assert payload["deleted"] is False
    assert payload["deleted_transcript"] is False
    assert payload["deleted_session_checkpoint"] is False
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
