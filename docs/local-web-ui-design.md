# Local Debug Web UI Design

Status: Draft  
Audience: Maintainers / Core contributors  
Purpose: Add a minimal in-repo Web UI as a separate local service for debugging while keeping backend-first architecture.

## 1. Background

Current backend interaction modes are:

1. CLI (`nanobot agent`)
2. WebSocket transport (`nanobot serve`)

For local debugging, we need a lightweight Web UI to:

1. quickly chat with the agent
2. inspect multimodal input behavior
3. test session/context isolation (`new chat`)

## 2. Goals

1. Provide a simple local Web UI for debugging and development.
2. Support multimodal user input:
   - text now
   - image now
   - voice later (design-ready, not implemented in v1)
3. Support chat space management:
   - create new chat
   - switch chats
   - each chat has its own context window/session
4. Reuse existing backend WS contract as much as possible.
5. Keep implementation minimal and easy to remove/replace.

## 3. Non-Goals

1. Production-grade frontend framework and design system.
2. User auth and multi-user hosting in v1.
3. Full voice pipeline implementation in v1.
4. Persisting large media in a production object store.

## 4. Design Principles

1. Backend is source of truth; UI is a debug client.
2. Reuse transport contract, avoid parallel protocols.
3. Keep local-first and low dependency footprint.
4. Make voice support pluggable by event schema, not by early overbuild.
5. Run UI and backend as separate services/processes.

## 5. High-Level Architecture

Components:

1. `Web UI Service` (single-page debug client + static server)
   - text/image input
   - chat list and chat transcript
   - new chat / switch chat
2. `WS Gateway Service` (existing backend)
   - receives user events
   - emits assistant/progress/error events
3. `SessionStore` (existing backend active checkpoint store)
   - keeps bounded active conversation state
4. `TranscriptStore` (existing backend exact history log)
   - append-only raw conversation transcript

Current backend state model:

1. `SessionStore` is no longer the full-history store.
2. `TranscriptStore` is the exact-history source of truth.
3. The UI should treat backend chat execution as WS-driven, not by directly reading session files.

Flow:

1. UI connects to WS server.
2. UI creates or selects `session_id`.
3. UI sends `user.message` events with text/media refs.
4. Backend processes and streams events back.
5. UI renders progress + final response in selected chat space.

Runtime model:

1. Process A: `nanobot serve` (WebSocket backend)
2. Process B: local UI static server (independent)
3. UI talks only through WS, no in-process coupling

## 6. Session and Chat Space Model

Chat space key (recommended v1):

1. UI-generated `session_id` (uuid or timestamp-based id)
2. For simplicity, set `payload.chat_id = session_id`
3. Keep `payload.channel = "ws"`

Behavior:

1. `Create New Chat`:
   - generate new `session_id`
   - start empty transcript in UI
   - subsequent messages use that `session_id`
2. `Switch Chat`:
   - reuse existing `session_id`
   - continue conversation in that context
3. `Delete Chat` (optional v1.1):
   - local UI hide/remove only
   - backend cleanup can stay manual initially

Important v1 limitation:

1. Current backend WS surface does **not** provide transcript list / transcript load APIs.
2. That means chat switching is easy within the same browser session, but restoring old chat transcripts after a full page reload would require:
   - local client-side persistence, or
   - a future debug transcript/session query API.
3. The UI design should state this explicitly to avoid implying full server-backed chat history browsing in v1.

## 7. Multimodal Input Design

## 7.1 Text (v1)

Send standard `user.message.payload.text`.

## 7.2 Image (v1)

UI behavior:

1. user uploads local image file
2. UI can choose one of two paths:
   - A. debug upload endpoint returns backend-usable staged file path
   - B. future richer media contract (data URL / upload token / object ref)

Recommended v1 path:

1. use a small debug upload endpoint to stage browser-selected files on the backend side
2. send the staged backend-readable file path via `payload.media`
3. do **not** rely on browser local file paths directly:
   - browsers do not expose trustworthy backend-readable local paths
   - current backend image flow expects readable filesystem paths before converting them to base64

## 7.3 Voice (future-ready, v2+)

Reserve event schema now:

1. `modality = "audio"` support in inbound envelope
2. optional `payload.audio` object:
   - `codec`
   - `sample_rate`
   - `chunk_id`
   - `is_final`

v1 implementation:

1. no voice processing
2. schema reserved so UI/backend can evolve without breaking major contract

## 8. WS Contract Usage

Reuse current events:

Inbound:

1. `session.start`
2. `user.message`
3. `ping`

Outbound:

1. `session.ack`
2. `message.accepted`
3. `progress`
4. `assistant.final`
5. `turn.complete`
6. `error`
7. `pong`

Reserved / future-facing:

1. `assistant.delta` exists in the transport contract, but is not the current primary UI contract and should be treated as optional/reserved unless backend streaming starts emitting it consistently.

Contract notes for UI:

1. always send explicit `session_id`
2. include `turn_id` and `trace_id` for debugging/replay
3. render `progress` separately from final answer
4. treat `turn.complete` as the authoritative signal that a turn is finished even when there is no additional final text
5. treat `nanobot/transport/contracts.py` as the protocol source of truth

## 9. UI Pages and States

Single page with three zones:

1. left: chat space list
2. center: transcript view
3. bottom: multimodal composer

Required states:

1. disconnected / connecting / connected
2. sending / accepted / streaming / final
3. upload pending / upload error

## 10. Service Boundary and Backend Changes (Minimal)

1. keep existing `nanobot serve` WS runtime
2. do not add UI hosting to `nanobot serve`
3. no change to core agent loop required for v1

Recommended helper endpoint (still backend-separate):

1. `POST /debug/upload` for media staging
2. return local temp path reference usable by current media flow

Optional future debug endpoints:

1. transcript/session list for browser chat restoration
2. transcript/session load for inspection and replay

## 11. File Layout Proposal

```text
nanobot/
  webui/                  # independent UI service files
    index.html
    app.js
    styles.css
    protocol.js
    server.py             # optional minimal static server
  scripts/
    dev-up.sh             # optional: start backend + UI together
  transport/
    contracts.py
    ws_gateway.py
```

Notes:

1. keep frontend dependency-free in v1 (vanilla JS)
2. no build tool required initially
3. UI service can use `python -m http.server` or a tiny dedicated script

## 12. Rollout Plan

## Phase 0: Contract alignment

1. validate WS contract fields needed by UI (`session_id`, `turn_id`, `trace_id`)
2. add missing tests for multi-chat routing behavior
3. explicitly document that v1 does not include server-backed chat transcript browsing

## Phase 1: Basic local UI

1. text chat
2. create/switch new chat spaces
3. progress and final rendering
4. local UI server startup docs and env (`WS_URL`)

## Phase 2: Image input

1. image picker
2. call debug upload endpoint and send staged media refs in WS events
3. transcript preview for image attachments

## Phase 3: Voice-ready scaffolding

1. reserve voice event shapes
2. add UI placeholders and feature flags
3. no ASR/TTS integration yet

## 13. Testing Strategy

1. unit tests for WS chat-space routing in `nanobot/transport/`
2. browser smoke checklist:
   - create new chat -> isolated response context
   - switch back old chat -> context preserved
   - image message reaches backend through staged upload path
3. contract tests to avoid protocol drift
4. startup smoke test:
   - backend and UI can start independently
   - UI can connect to backend WS URL from config

## 14. Risks and Mitigations

1. Risk: UI and backend protocol drift.
   - Mitigation: keep backend contract as source of truth and add contract tests.
2. Risk: media path assumptions differ across environments.
   - Mitigation: use staged upload path in browser mode; keep raw local-path assumptions out of the browser client.
3. Risk: scope creep turns debug UI into full product frontend.
   - Mitigation: enforce v1 constraints and dependency-light implementation.
4. Risk: two-process startup is inconvenient for local users.
   - Mitigation: provide one helper script while keeping services decoupled.
5. Risk: UI suggests backend transcript browsing that does not yet exist.
   - Mitigation: explicitly scope v1 chat history restoration to client-local state unless transcript query APIs are added.

## 15. Initial Recommendation

1. Build a minimal vanilla JS local debug UI in-repo.
2. Reuse existing WS protocol without introducing a second transport.
3. Implement `new chat` as client-generated `session_id` switch, with `payload.chat_id = session_id` in v1 for simplicity.
4. Support text first and image via staged upload; reserve voice protocol fields for future expansion.
5. Keep UI as a separate service from `nanobot serve` to preserve clean backend/frontend boundaries.
6. Treat transcript browsing / restore as a later extension, not a hidden v1 assumption.

## 16. Concrete Implementation Checklist

This section is intended to be directly actionable. It translates the design into a small sequence of concrete tasks, file targets, and validation checkpoints.

### 16.1 V1 Scope Freeze

Before implementation starts, explicitly keep v1 limited to:

1. local-only single-user debug UI
2. WS-based text chat
3. create/switch chat spaces in the current browser session
4. progress / final / turn completion rendering
5. image upload via staged file path

Do **not** include in v1:

1. auth
2. production hosting
3. server-backed transcript browsing
4. voice pipeline
5. product-grade frontend architecture

### 16.2 Backend Contract Checklist

Validate the existing WS transport is sufficient for the first UI slice:

1. Confirm `TransportInboundEvent` accepts:
   - `session.start`
   - `user.message`
   - `ping`
2. Confirm `TransportOutboundEvent` emits:
   - `session.ack`
   - `message.accepted`
   - `progress`
   - `assistant.final`
   - `turn.complete`
   - `error`
   - `pong`
3. Confirm UI-relevant fields survive transport mapping:
   - `session_id`
   - `turn_id`
   - `trace_id`
   - `seq`
   - `payload.media`
4. Treat `nanobot/transport/contracts.py` as the protocol source of truth.

Concrete file targets:

1. `/Users/wenjielei/Projects/claw/nanobot/nanobot/transport/contracts.py`
2. `/Users/wenjielei/Projects/claw/nanobot/nanobot/transport/ws_gateway.py`
3. `/Users/wenjielei/Projects/claw/nanobot/nanobot/transport/test_contracts.py`

Acceptance checks:

1. A browser client can send `session.start` and receive `session.ack`.
2. A browser client can send `user.message` and receive `message.accepted` immediately.
3. Final turn completion can be detected from either:
   - `assistant.final`
   - `turn.complete`

### 16.3 Session and Chat-Space Checklist

Define the simplest stable browser-side model:

1. Generate a client-local `session_id` when creating a new chat.
2. Use the same `session_id` for every later message in that chat.
3. Set `payload.channel = "ws"`.
4. Set `payload.chat_id = session_id` in v1 for simplicity.
5. Keep chat list in browser memory first.
6. Optionally mirror chat list to `localStorage` later, but do not require backend transcript browsing in v1.

Concrete UI state objects:

1. `connectionState`
2. `activeSessionId`
3. `chatList`
4. `messagesBySession`
5. `pendingTurnBySession`

Acceptance checks:

1. Creating a new chat isolates context from previous chats.
2. Switching back to an earlier chat continues the same backend session.
3. Reload persistence is allowed to be incomplete in v1, but should be documented clearly.

### 16.4 Image / Multimodal Checklist

Because browser clients cannot reliably hand the backend a readable local filesystem path, use staged upload in v1.

Required behavior:

1. User selects an image file in the browser.
2. UI uploads it to a local debug upload endpoint.
3. Endpoint writes the file to a backend-readable temp/debug path.
4. Endpoint returns a staged path string.
5. UI includes that staged path in `payload.media`.
6. Backend keeps its current image flow:
   - read file
   - convert to base64 data URL
   - include in provider request

Concrete backend/API task:

1. Add a tiny local-only upload endpoint:
   - `POST /debug/upload`
   - returns `{ "path": "..." }`

Concrete file targets (recommended):

1. `/Users/wenjielei/Projects/claw/nanobot/nanobot/transport/` for any helper endpoint wiring
2. or a small separate debug helper under `/Users/wenjielei/Projects/claw/nanobot/nanobot/webui_backend/`
3. `/Users/wenjielei/Projects/claw/nanobot/nanobot/agent/context.py` should remain unchanged in v1 except for consuming staged paths

Acceptance checks:

1. A selected image reaches backend as a staged path.
2. The prompt assembly path still works without changing the provider contract.
3. UI shows a local preview thumbnail and the staged attachment state.

### 16.5 UI Skeleton Checklist

Create the minimum browser app with no build system.

Recommended file layout:

1. `/Users/wenjielei/Projects/claw/nanobot/webui/index.html`
2. `/Users/wenjielei/Projects/claw/nanobot/webui/app.js`
3. `/Users/wenjielei/Projects/claw/nanobot/webui/styles.css`
4. `/Users/wenjielei/Projects/claw/nanobot/webui/protocol.js`
5. `/Users/wenjielei/Projects/claw/nanobot/webui/server.py` or use `python -m http.server`
6. `/Users/wenjielei/Projects/claw/nanobot/scripts/dev-up.sh`

UI feature checklist:

1. connection status banner
2. left-side chat list
3. center transcript panel
4. bottom composer with:
   - text input
   - send button
   - image picker
   - new chat button
5. message rendering for:
   - user text
   - user image placeholder/preview
   - assistant final
   - progress
   - error

Acceptance checks:

1. UI can connect to configurable WS URL.
2. UI can create a new session and send a message.
3. UI renders progress separately from final answer.
4. UI handles a `turn.complete` event without duplicating a final message.

### 16.6 Protocol Helper Checklist

Keep protocol shaping out of raw DOM handlers as much as possible.

`protocol.js` should own:

1. building `session.start` events
2. building `user.message` events
3. parsing outbound events by `event_type`
4. extracting:
   - `session_id`
   - `turn_id`
   - `trace_id`
   - `payload.text`
   - `payload.media`

Suggested helper functions:

1. `makeSessionStart(sessionId)`
2. `makeUserMessage({ sessionId, text, media, turnId, traceId })`
3. `isTurnTerminal(event)`
4. `isRenderableMessage(event)`

Acceptance checks:

1. Event construction logic is not duplicated across UI handlers.
2. UI can tolerate optional fields being absent.

### 16.7 Debug Upload Endpoint Checklist

If a dedicated upload helper is implemented, keep it explicitly local/debug-only.

Rules:

1. bind to localhost only
2. small file-size cap
3. image-only accept list in v1
4. write into a predictable temp/debug directory
5. return only a local filesystem path or later an opaque debug token

Acceptance checks:

1. invalid file types are rejected
2. oversized files are rejected
3. returned path is readable by backend process

### 16.8 Browser Smoke Checklist

Minimum manual verification flow:

1. start backend WS server
2. start local UI static server
3. open browser and connect
4. create chat A and send a text message
5. create chat B and confirm isolated context
6. switch back to chat A and confirm context continuity
7. upload an image and confirm:
   - local preview shows
   - upload succeeds
   - backend receives message
8. verify progress and final render separately
9. verify a turn with no extra final body still resolves from `turn.complete`

### 16.9 Suggested Delivery Order

Recommended implementation order:

1. WS contract validation and tests
2. minimal HTML/JS/CSS shell
3. chat create/switch state
4. text message send/receive
5. progress + turn completion rendering
6. debug upload endpoint
7. image picker + staged media flow
8. helper startup script and docs

### 16.10 Definition of Done for V1

The first UI milestone is complete when all of the following are true:

1. A developer can run backend and local UI independently.
2. A browser client can open multiple local chat spaces and switch between them.
3. Text messages work over the existing WS protocol.
4. Image messages work through staged upload plus `payload.media`.
5. Progress and final response events are visually distinguishable.
6. Turn completion is reliable even when no additional final text is emitted.
7. The UI does not require any changes to core `AgentLoop` behavior.
