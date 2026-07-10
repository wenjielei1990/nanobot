#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

VENV_PYTHON=".venv/bin/python"
VENV_NANOBOT=".venv/bin/nanobot"
SERVER_PORT=18791
WEBUI_PORT=8765

if [[ ! -x "$VENV_NANOBOT" ]]; then
  echo "error: $VENV_NANOBOT not found. Run 'uv sync' first." >&2
  exit 1
fi

if ! command -v lsof >/dev/null 2>&1; then
  echo "error: lsof is required to check development ports." >&2
  exit 1
fi

check_port_available() {
  local port="$1"
  local service="$2"
  local pids
  local pid_args
  pids="$(lsof -tiTCP:"$port" -sTCP:LISTEN 2>/dev/null || true)"

  if [[ -z "$pids" ]]; then
    return 0
  fi

  echo "error: $service cannot start because 127.0.0.1:$port is already in use." >&2
  while IFS= read -r pid; do
    [[ -z "$pid" ]] && continue
    local command
    command="$(ps -p "$pid" -o command= 2>/dev/null || true)"
    echo "  PID $pid: ${command:-<command unavailable>}" >&2
  done <<< "$pids"
  pid_args="${pids//$'\n'/ }"
  echo "Stop the listener(s), then rerun this script:" >&2
  echo "  kill -TERM $pid_args" >&2
  echo "If a process does not exit cleanly:" >&2
  echo "  kill -KILL $pid_args" >&2
  return 1
}

port_conflict=0
check_port_available "$SERVER_PORT" "WebSocket server" || port_conflict=1
check_port_available "$WEBUI_PORT" "Web UI" || port_conflict=1
if [[ "$port_conflict" -ne 0 ]]; then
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

"$VENV_NANOBOT" serve --host 127.0.0.1 --port "$SERVER_PORT" &
PIDS+=($!)

"$VENV_PYTHON" webui/server.py --host 127.0.0.1 --port "$WEBUI_PORT" &
PIDS+=($!)

wait
