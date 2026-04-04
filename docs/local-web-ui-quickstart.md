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
NANOBOT_DEBUG_TRACE=1 uv run nanobot serve --host 127.0.0.1 --port 18791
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

If you want the `Turn Debug` panel to show structured trace data for every turn by default, start the backend with trace enabled:

```bash
NANOBOT_DEBUG_TRACE=1 ./scripts/dev-up.sh
```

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
9. per-turn debug trace panel via the `Debug` button on traced messages
10. transcript-backed chat recovery in the left chat list

Recovered chats:

1. the local UI now loads recoverable sessions from transcript history
2. on a fresh page load, the most recent saved chat can be restored automatically
3. clicking a recovered chat loads its saved transcript into the main view
4. sending a new message after recovery continues using the same `session_id`

## 8. Turn Debug / Trace Mode

The `Turn Debug` panel only shows full trace data for turns where trace collection was enabled.

Current enablement paths:

1. turn on the `Trace` toggle in the active chat header
2. or set environment variable `NANOBOT_DEBUG_TRACE=1` before starting `nanobot serve`

Recommended local workflow:

1. leave backend default trace off
2. turn on `Trace` only for the chat session you want to inspect
3. send the next message
4. click `Debug` on that traced turn

Example:

```bash
NANOBOT_DEBUG_TRACE=1 uv run nanobot serve --host 127.0.0.1 --port 18791
```

or:

```bash
NANOBOT_DEBUG_TRACE=1 ./scripts/dev-up.sh
```

If trace was not enabled for a given turn, that turn simply will not show a usable `Debug` trace.

If backend trace was disabled and an older turn still points at a missing trace, `Debug` may show:

```text
Trace not available.
```

because the backend did not actually collect a trace for that turn.

Request-level trace control takes precedence over the backend environment default:

1. UI `Trace Off` explicitly disables trace for future turns in that chat
2. UI `Trace On` explicitly enables trace for future turns in that chat
3. `NANOBOT_DEBUG_TRACE=1` is now just a fallback default when the request does not specify

## 9. What The Debug Panel Shows

When trace mode is enabled, the UI `Debug` button opens a right-side `Turn Debug` panel.

Current sections:

1. `Request`
   - current user input
   - media count / metadata
   - canonical request `message_id`
2. `Preflight`
   - history count
   - memory query planning
   - external memory summary
   - preflight timing metadata
3. `Assembled Context`
   - internal runtime messages
   - provider payload messages
   - system prompt preview
4. `Provider Calls`
   - one entry per LLM round-trip in the same turn
   - model, latency, usage, finish reason
   - tool call count and tool names
5. `Tool Steps`
   - one entry per executed tool call
   - tool name / tool call id
   - argument preview
   - result preview
   - duration
6. `Final Event`
   - final runtime event returned by the backend
7. `Errors`
   - trace-level errors collected during the turn

Notes:

1. one user turn can contain multiple `Provider Calls`
   - for example: read a skill file, execute a tool, then produce a final answer
2. `Rendered` and `Raw` modes are available per top-level section
3. `Assembled Context` sub-sections and message cards are individually foldable
4. the debug panel width can be resized on desktop

## 10. Current Limitations

Current limitations of this first version:

1. it is local-only and single-user
2. it is for debugging, not production deployment
3. browser chat history is mainly client-local
4. server-backed transcript browsing is not implemented yet
5. voice input is not implemented yet
6. no auth / permission model exists for this UI

## 11. Common Troubleshooting

### 11.1 UI page opens but cannot connect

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

### 11.2 UI connects but messages do not get answers

Check:

1. backend logs in the `serve` terminal
2. provider/model config by retrying:

```bash
uv run nanobot agent -m "hello"
```

3. whether the issue is specific to browser media input or all messages

### 11.3 `Debug` shows `Trace not available`

Check:

1. backend was started with:

```bash
NANOBOT_DEBUG_TRACE=1
```

2. backend was restarted after code changes
3. this turn actually completed after trace mode was enabled
4. the message you clicked really has a `Debug` button for the same traced turn

### 11.4 Image upload fails

Check:

1. the UI server is running, not just the backend
2. uploaded file is actually an image
3. file size is within the current debug upload limit
4. the local upload directory is writable

### 11.5 Chat switching works, but page reload loses some chat state

That is partly expected in v1.

Reason:

1. current backend does not yet expose transcript/session list/load APIs for browser restore
2. this version is optimized for active debugging, not full browser-side history restoration

## 12. Recommended Debug Workflow

For day-to-day development, the most useful workflow is:

1. start backend and UI in separate terminals
2. keep backend logs visible
3. enable backend trace mode
4. open browser UI
5. create multiple chats to test session isolation
6. use image upload to test multimodal input behavior
7. compare browser behavior with:

```bash
uv run nanobot agent
```

This is especially useful when debugging:

1. transport contract issues
2. progress/final event behavior
3. `turn.complete` behavior
4. session isolation
5. image prompt assembly

## 13. Minimal Smoke Test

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
11. confirm backend was started with `NANOBOT_DEBUG_TRACE=1`
12. click `Debug` on a recent user or assistant message and confirm the trace panel loads
13. confirm `Provider Calls` and `Tool Steps` appear for a tool-using request

## 14. Next Likely Improvements

After this quickstart flow is stable, the next likely improvements are:

1. transcript-backed browser restore
2. better error surfacing in the UI
3. richer attachment preview state
4. optional assistant delta streaming
5. trace list / recent trace browsing
6. voice-ready placeholders
