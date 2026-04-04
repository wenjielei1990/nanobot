# Local Debug Web UI

This is a lightweight browser UI for local nanobot debugging.

## What it supports today

1. WebSocket text chat against `nanobot serve`
2. Multiple local chat spaces in one browser session
3. Progress / final / turn-complete rendering
4. Image upload via local staged file paths
5. Per-turn debug trace panel for recent in-memory traces
6. Transcript-backed chat recovery from saved sessions

## Start it manually

In one terminal:

```bash
uv run nanobot serve --host 127.0.0.1 --port 18791
```

In a second terminal:

```bash
uv run python webui/server.py --host 127.0.0.1 --port 8765
```

Then open:

```text
http://127.0.0.1:8765
```

The page should try to connect to the default WS URL automatically.
If needed, use the `Reconnect` button in the UI.

## Start both together

```bash
./scripts/dev-up.sh
```

## Current limitations

1. This is a local debug UI, not a production frontend.
2. Recovered chats are loaded from transcript history, but the UI is still a local debug surface rather than a full production conversation manager.
3. Voice input is not implemented yet.
