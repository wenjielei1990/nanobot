#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

cleanup() {
  local pids
  pids="$(jobs -p || true)"
  if [[ -n "${pids}" ]]; then
    kill ${pids} >/dev/null 2>&1 || true
  fi
}
trap cleanup EXIT INT TERM

cd "$ROOT_DIR"

uv run nanobot serve --host 127.0.0.1 --port 18791 &
uv run python webui/server.py --host 127.0.0.1 --port 8765 &

wait
