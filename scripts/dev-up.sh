#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

VENV_PYTHON=".venv/bin/python"
VENV_NANOBOT=".venv/bin/nanobot"

if [[ ! -x "$VENV_NANOBOT" ]]; then
  echo "error: $VENV_NANOBOT not found. Run 'uv sync' first." >&2
  exit 1
fi

PIDS=()

cleanup() {
  if [[ ${#PIDS[@]} -eq 0 ]]; then
    return
  fi
  # SIGINT goes directly to the Python processes (no uv intermediary).
  kill -INT "${PIDS[@]}" 2>/dev/null || true
  # Give them a few seconds for graceful shutdown.
  for _ in $(seq 1 30); do
    local alive=0
    for pid in "${PIDS[@]}"; do
      kill -0 "$pid" 2>/dev/null && alive=1
    done
    [[ $alive -eq 0 ]] && break
    sleep 0.2
  done
  # Force-kill anything still hanging.
  kill -9 "${PIDS[@]}" 2>/dev/null || true
}

trap cleanup EXIT
trap 'cleanup; exit 0' INT TERM

"$VENV_NANOBOT" serve --host 127.0.0.1 --port 18791 &
PIDS+=($!)

"$VENV_PYTHON" webui/server.py --host 127.0.0.1 --port 8765 &
PIDS+=($!)

wait
