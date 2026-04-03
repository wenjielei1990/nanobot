"""Local static server and upload staging endpoint for the debug web UI."""

from __future__ import annotations

import argparse
import json
import mimetypes
import os
from functools import partial
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Mapping
from uuid import uuid4
from urllib.parse import parse_qs, urlparse

from nanobot.agent.context import DefaultContextAssembler
from nanobot.config.loader import get_config_path, load_config

MAX_UPLOAD_BYTES = 10 * 1024 * 1024
DEFAULT_UPLOAD_DIR = Path.home() / ".nanobot" / "debug_uploads"
ALLOWED_IMAGE_TYPES: Mapping[str, str] = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/gif": ".gif",
    "image/webp": ".webp",
}
_SENSITIVE_KEY_MARKERS = (
    "api_key",
    "apikey",
    "token",
    "secret",
    "password",
    "authorization",
)


def _detect_suffix(filename: str | None, content_type: str) -> str:
    if filename:
        suffix = Path(filename).suffix.lower()
        if suffix:
            return suffix
    return ALLOWED_IMAGE_TYPES.get(content_type) or mimetypes.guess_extension(content_type) or ".bin"


def stage_upload(
    *,
    filename: str | None,
    content_type: str,
    body: bytes,
    upload_dir: Path,
) -> Path:
    """Persist an uploaded debug asset and return its absolute path."""
    if content_type not in ALLOWED_IMAGE_TYPES:
        raise ValueError(f"Unsupported content type: {content_type}")
    if not body:
        raise ValueError("Empty upload body")
    if len(body) > MAX_UPLOAD_BYTES:
        raise ValueError("Upload exceeds size limit")

    upload_dir.mkdir(parents=True, exist_ok=True)
    suffix = _detect_suffix(filename, content_type)
    staged_path = upload_dir / f"{uuid4().hex}{suffix}"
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
            key: _redact_sensitive(item, parent_key=key)
            for key, item in value.items()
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


class DebugWebUiHandler(SimpleHTTPRequestHandler):
    """Serve static UI files and stage local debug uploads."""

    server_version = "nanobot-webui/1.0"

    def __init__(self, *args, ui_root: Path, upload_dir: Path, **kwargs):
        self._ui_root = ui_root
        self._upload_dir = upload_dir
        super().__init__(*args, directory=str(ui_root), **kwargs)

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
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
            self._send_json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"error": "Upload too large"})
            return

        content_type = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip()
        query = parse_qs(parsed.query)
        filename = (
            self.headers.get("X-Filename")
            or (query.get("filename") or [None])[0]
        )
        body = self.rfile.read(content_length)

        try:
            staged_path = stage_upload(
                filename=filename,
                content_type=content_type,
                body=body,
                upload_dir=self._upload_dir,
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

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        if parsed.path == "/debug/settings":
            self._send_json(HTTPStatus.OK, load_settings_payload())
            return
        return super().do_GET()

    def _send_json(self, status: HTTPStatus, payload: dict[str, object]) -> None:
        encoded = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(encoded)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(encoded)

    def log_message(self, format: str, *args) -> None:  # noqa: A003
        del format, args
        return


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Local debug web UI server for nanobot.")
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
    server = ThreadingHTTPServer((args.host, args.port), handler)
    print(f"nanobot web UI available at http://{args.host}:{args.port}")
    print(f"staging uploads in {upload_dir}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
