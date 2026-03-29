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
3. `SessionStore` (existing backend session management)
   - one chat space maps to one session id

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

Chat space key:

1. UI-generated `chat_id` (uuid or timestamp-based id)
2. transport `session_id = ws:<chat_id>`

Behavior:

1. `Create New Chat`:
   - generate new `chat_id`
   - start empty transcript in UI
   - subsequent messages use new `session_id`
2. `Switch Chat`:
   - reuse existing `session_id`
   - continue conversation in that context
3. `Delete Chat` (optional v1.1):
   - local UI hide/remove only
   - backend cleanup can stay manual initially

## 7. Multimodal Input Design

## 7.1 Text (v1)

Send standard `user.message.payload.text`.

## 7.2 Image (v1)

UI behavior:

1. user uploads local image file
2. UI can choose one of two paths:
   - A. local file path pass-through (debug mode)
   - B. base64 or upload endpoint then pass backend-usable media ref

Recommended v1 path:

1. keep debug-simple path matching current backend media handling
2. send `payload.media` with backend-readable local path in local environment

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
5. `error`
6. `pong`

Contract notes for UI:

1. always send explicit `session_id`
2. include `turn_id` and `trace_id` for debugging/replay
3. render `progress` separately from final answer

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

Optional helper endpoint (if needed, still backend-separate):

1. `POST /debug/upload` for media staging
2. return local temp path reference usable by current media flow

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

## Phase 1: Basic local UI

1. text chat
2. create/switch new chat spaces
3. progress and final rendering
4. local UI server startup docs and env (`WS_URL`)

## Phase 2: Image input

1. image picker
2. send media refs in WS events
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
   - image message reaches backend
3. contract tests to avoid protocol drift
4. startup smoke test:
   - backend and UI can start independently
   - UI can connect to backend WS URL from config

## 14. Risks and Mitigations

1. Risk: UI and backend protocol drift.
   - Mitigation: keep backend contract as source of truth and add contract tests.
2. Risk: media path assumptions differ across environments.
   - Mitigation: keep local debug mode explicit and document path requirements.
3. Risk: scope creep turns debug UI into full product frontend.
   - Mitigation: enforce v1 constraints and dependency-light implementation.
4. Risk: two-process startup is inconvenient for local users.
   - Mitigation: provide one helper script while keeping services decoupled.

## 15. Initial Recommendation

1. Build a minimal vanilla JS local debug UI in-repo.
2. Reuse existing WS protocol without introducing a second transport.
3. Implement `new chat` as session id switch (`ws:<chat_id>`).
4. Support text/image first, and reserve voice protocol fields for future expansion.
5. Keep UI as a separate service from `nanobot serve` to preserve clean backend/frontend boundaries.
