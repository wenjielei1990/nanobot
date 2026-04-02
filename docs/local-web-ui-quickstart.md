# Local Web UI Quickstart

Status: Draft  
Audience: Maintainers / Contributors  
Purpose: Explain how to start and use the local browser-based debug UI for `nanobot`.

## 1. What This Is

The local Web UI is a lightweight browser client for debugging the backend.

It is intended for:

1. text chat debugging
2. multi-chat/session debugging
3. progress / final response inspection
4. multimodal image input debugging

It is **not** intended to be a production frontend.

## 2. What You Need

Before starting, make sure:

1. you are in the repo root
2. `uv` is available
3. your `nanobot` config is already initialized
4. your model/provider configuration works in CLI mode first

Recommended sanity check:

```bash
uv run nanobot agent -m "hello"
```

If this fails, fix backend/model configuration before trying the browser UI.

## 3. Repo Paths

Relevant files:

1. UI static files:
   - `/Users/wenjielei/Projects/claw/nanobot/webui/`
2. local UI server:
   - `/Users/wenjielei/Projects/claw/nanobot/webui/server.py`
3. server implementation:
   - `/Users/wenjielei/Projects/claw/nanobot/nanobot/webui_server.py`
4. combined startup helper:
   - `/Users/wenjielei/Projects/claw/nanobot/scripts/dev-up.sh`
5. backend WS server command:
   - `uv run nanobot serve`

## 4. Start Method A: Run Backend and UI Separately

This is the clearest way to debug because backend logs and UI server logs stay separate.

### Terminal 1: Start backend WebSocket server

From repo root:

```bash
uv run nanobot serve --host 127.0.0.1 --port 18791
```

This starts the backend WebSocket gateway at:

```text
ws://127.0.0.1:18791
```

### Terminal 2: Start local Web UI server

From repo root:

```bash
uv run python webui/server.py --host 127.0.0.1 --port 8765
```

This starts the local browser UI at:

```text
http://127.0.0.1:8765
```

### Open the browser

Open:

```text
http://127.0.0.1:8765
```

In the UI:

1. keep WS URL as `ws://127.0.0.1:18791`
2. the page should auto-connect on load
3. if needed, click `Reconnect`
4. create a chat if needed
5. send a text message

## 5. Start Method B: Start Both Together

From repo root:

```bash
./scripts/dev-up.sh
```

This starts:

1. backend WS server on `127.0.0.1:18791`
2. local UI server on `127.0.0.1:8765`

Then open:

```text
http://127.0.0.1:8765
```

## 6. How Image Input Works

The browser UI does **not** send raw browser-local file paths directly to the backend.

Instead:

1. you choose an image in the browser
2. the UI uploads it to the local debug upload endpoint:
   - `POST /debug/upload`
3. the local UI server stages the file into a backend-readable path
4. the UI sends that staged path in `payload.media`
5. backend prompt assembly reads the staged file and converts it into model-ready image content

This means:

1. image testing should work in browser mode
2. backend and UI must run on the same local machine in this v1 setup

## 7. Current UI Capabilities

Currently implemented:

1. connect/disconnect state display
2. create new chat spaces
3. switch between chat spaces
4. text message sending
5. image staging + sending
6. progress rendering
7. final response rendering
8. `turn.complete` handling

## 8. Current Limitations

Current limitations of this first version:

1. it is local-only and single-user
2. it is for debugging, not production deployment
3. browser chat history is mainly client-local
4. server-backed transcript browsing is not implemented yet
5. voice input is not implemented yet
6. no auth / permission model exists for this UI

## 9. Common Troubleshooting

### 9.1 UI page opens but cannot connect

Check:

1. backend is running:

```bash
uv run nanobot serve --host 127.0.0.1 --port 18791
```

2. WS URL in the browser is:

```text
ws://127.0.0.1:18791
```

3. no local firewall or port conflict is blocking the connection

### 9.2 UI connects but messages do not get answers

Check:

1. backend logs in the `serve` terminal
2. provider/model config by retrying:

```bash
uv run nanobot agent -m "hello"
```

3. whether the issue is specific to browser media input or all messages

### 9.3 Image upload fails

Check:

1. the UI server is running, not just the backend
2. uploaded file is actually an image
3. file size is within the current debug upload limit
4. the local upload directory is writable

### 9.4 Chat switching works, but page reload loses some chat state

That is partly expected in v1.

Reason:

1. current backend does not yet expose transcript/session list/load APIs for browser restore
2. this version is optimized for active debugging, not full browser-side history restoration

## 10. Recommended Debug Workflow

For day-to-day development, the most useful workflow is:

1. start backend and UI in separate terminals
2. keep backend logs visible
3. open browser UI
4. create multiple chats to test session isolation
5. use image upload to test multimodal input behavior
6. compare browser behavior with:

```bash
uv run nanobot agent
```

This is especially useful when debugging:

1. transport contract issues
2. progress/final event behavior
3. `turn.complete` behavior
4. session isolation
5. image prompt assembly

## 11. Minimal Smoke Test

Use this checklist after starting the UI:

1. open `http://127.0.0.1:8765`
2. confirm it auto-connects to the default WS URL
3. if needed, click `Reconnect`
4. send a text message in Chat A
5. create Chat B and send a different message
6. confirm Chat B does not inherit Chat A context
7. switch back to Chat A and confirm context continues
8. attach an image and send a multimodal message
9. confirm progress messages render separately from final output
10. confirm turns still resolve cleanly when `turn.complete` arrives without extra final text

## 12. Next Likely Improvements

After this quickstart flow is stable, the next likely improvements are:

1. transcript-backed browser restore
2. better error surfacing in the UI
3. richer attachment preview state
4. optional assistant delta streaming
5. voice-ready placeholders
