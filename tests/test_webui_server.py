from pathlib import Path

import pytest

from nanobot.webui_server import MAX_UPLOAD_BYTES, stage_upload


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
