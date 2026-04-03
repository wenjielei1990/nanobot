from pathlib import Path

import pytest

from nanobot.webui_server import MAX_UPLOAD_BYTES, load_settings_payload, stage_upload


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


def test_load_settings_payload_redacts_config_and_loads_bootstrap_files(tmp_path: Path) -> None:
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
