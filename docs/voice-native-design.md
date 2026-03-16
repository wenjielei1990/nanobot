# Voice Native Design (Streaming, Low Latency)

Status: Draft  
Topic: Voice Native  
Scope: Add real-time voice input first, then voice output, on top of the existing backend architecture.

## 1. Background

The current system is text-first. The goal is to support natural voice conversation while keeping latency low and behavior safe.

Priority:

1. Voice input first.
2. Voice output second.
3. Keep architecture compatible with the current WebSocket transport and agent loop.

## 2. Terms (First Mention with Full Names)

1. WebSocket (WS): full-duplex network connection used for real-time events.
2. Automatic Speech Recognition (ASR): speech-to-text system.
3. Voice Activity Detection (VAD): logic that detects when a user is speaking or silent.
4. Text-to-Speech (TTS): text-to-audio synthesis.
5. End-to-End latency (E2E latency): total delay from user speech to assistant response.

## 3. Goals

1. Real-time voice input with low latency.
2. Streaming partial transcripts to let the agent think early.
3. Safe action policy: do not execute high-risk actions on unstable partial transcripts.
4. Smooth interruption handling (user can cut in while assistant is speaking).

## 4. Non-Goals (v1)

1. No advanced emotional speech synthesis in v1.
2. No speaker diarization for multi-speaker rooms in v1.
3. No perfect transcript guarantee under noisy conditions.

## 5. High-Level Architecture

## 5.1 Data flow

1. Client microphone captures audio frames.
2. Client sends frames over WebSocket (WS) using `audio.chunk`.
3. Automatic Speech Recognition (ASR) returns `asr.partial` and `asr.final`.
4. Agent starts early reasoning on partial text.
5. Agent emits text stream (`assistant.delta`, `assistant.final`).
6. Optional later phase: Text-to-Speech (TTS) emits `tts.chunk`.

## 5.2 Processing principle

Use “early think, late commit”:

1. Early think:
   - draft understanding and possible response while user is speaking.
2. Late commit:
   - commit tool actions / final response only after transcript stability or final transcript.

## 5.3 Voice session and context management

Do not treat one voice transport channel as one memory context.

1. `channel` identifies transport only (for example, `voice_ws`).
2. `session_id` identifies conversation context and memory boundary.
3. One user in one voice channel may have multiple sessions over time.
4. Context should be scoped by `session_id`, not by channel alone.

Recommended segmentation rules (new session or new segment):

1. long silence timeout (for example, 2-5 minutes)
2. explicit user cue ("new topic", "let's switch")
3. semantic shift (low similarity with recent context)
4. task completion boundary

Storage policy:

1. `asr.partial` is for live UX and draft thinking; do not persist as durable memory.
2. `asr.final` is eligible for turn persistence and memory pipeline.
3. segment-level summary can be written to warm session memory after segment close.

## 6. Transport Protocol (Voice Events)

All events use a shared envelope with `protocol_version`, `session_id`, `turn_id`, `seq`, `event_type`.

Inbound events:

1. `session.start`
2. `audio.chunk`
3. `audio.end`
4. `interrupt` (user barge-in)
5. `ping`

Outbound events:

1. `session.ack`
2. `asr.partial`
3. `asr.final`
4. `assistant.delta`
5. `assistant.final`
6. `tts.chunk` (phase 2+)
7. `error`
8. `pong`

Recommended event payload fields:

1. `audio.chunk`
   - `codec` (for example: `pcm16`, `opus`)
   - `sample_rate_hz`
   - `channels`
   - `chunk_ms`
   - `audio_base64`
2. `asr.partial`
   - `text`
   - `stability` (0 to 1)
3. `asr.final`
   - `text`
   - `confidence` (0 to 1)

## 7. Audio Format Recommendations

Phase 1 default:

1. Codec: `PCM16` (simple and robust)
2. Sample rate: `16000 Hz`
3. Channels: mono
4. Chunk size: `20-40 ms`

Why:

1. Easy debugging.
2. Good compatibility with many Automatic Speech Recognition (ASR) models.
3. Lower implementation complexity.

Possible optimization later:

1. Move to `Opus` to reduce bandwidth.

## 8. Real-Time Conversation Logic

## 8.1 Turn state machine

1. `IDLE`
2. `LISTENING`
3. `TRANSCRIBING`
4. `THINKING_DRAFT`
5. `COMMITTING`
6. `RESPONDING`
7. `INTERRUPTED`

## 8.2 Early think / late commit rules

1. On `asr.partial`, allow:
   - intent draft
   - candidate response draft
   - read-only prefetch
2. On `asr.final` (or high stability threshold), allow:
   - final assistant response
   - tool execution with side effects (subject to safety rules)

## 8.3 Context lookup order for voice

To align with memory design and keep latency low:

1. L1 immediate context:
   - current session recent turns first.
2. L2 session summary:
   - same-session older segments summarized in compact blocks.
3. L3 long-term retrieval (DB + RAG):
   - only when L1+L2 are insufficient or long-horizon recall is requested.

## 8.4 Interruption handling

1. If user speech starts during assistant response:
   - stop active Text-to-Speech (TTS) stream
   - mark current turn interrupted
   - start new listening/transcribing cycle

## 9. Safety and Reliability

1. Never execute high-risk side-effect tools from unstable partial transcripts.
2. Require explicit confirmation for irreversible actions.
3. Apply timeout and retry policy on Automatic Speech Recognition (ASR) and Text-to-Speech (TTS) calls.
4. Use idempotency keys for tool calls to avoid duplicates on reconnect.

## 10. Model Strategy

Automatic Speech Recognition (ASR) options:

1. Cloud ASR:
   - pros: strong quality, faster to ship
   - cons: network dependency, ongoing cost
2. Local ASR:
   - pros: privacy and offline potential
   - cons: hardware constraints and deployment complexity

Recommendation for v1:

1. Start with one stable cloud Automatic Speech Recognition (ASR) provider for speed.
2. Keep adapter abstraction so local ASR can be swapped in later.

Text-to-Speech (TTS) options:

1. Add in phase 2 after voice-input quality is stable.

## 11. Performance Targets

Suggested initial targets:

1. Automatic Speech Recognition (ASR) partial delay: < 300 ms
2. First assistant text token after user stop: < 800 ms
3. End-to-End latency for short requests: < 2.0 s
4. Interruption reaction time: < 300 ms

## 12. Observability

Per-turn logs/metrics:

1. `trace_id`, `session_id`, `turn_id`
2. audio ingest duration
3. Automatic Speech Recognition (ASR) partial/final timing
4. first assistant token timing
5. final response timing
6. interruption count
7. error codes by stage

## 13. Rollout Plan

## Phase 0: Protocol and transport readiness

1. Add voice event types in WebSocket schema.
2. Add stub handlers and validation.

## Phase 1: Voice-in, text-out

1. Implement audio input + Automatic Speech Recognition (ASR).
2. Implement partial transcript updates.
3. Keep output text-only.

## Phase 2: Voice-out

1. Add Text-to-Speech (TTS) streaming (`tts.chunk`).
2. Add interruption-safe playback handling.

## Phase 3: Optimization

1. Tune Voice Activity Detection (VAD) thresholds.
2. Tune early-think thresholds.
3. Add optional local model paths.

Rollback:

1. Feature flag to disable voice path and return to text-only mode.

## 14. Risks and Mitigations

1. Risk: noisy transcripts trigger wrong actions.
   - Mitigation: late-commit safety gates and confirmation prompts.
2. Risk: latency spikes due to provider/network issues.
   - Mitigation: timeout budgets + degraded text-only fallback.
3. Risk: protocol complexity causes client bugs.
   - Mitigation: strict schema validation + replayable test fixtures.
4. Risk: user frustration from interruption bugs.
   - Mitigation: explicit interruption state machine and tests.

## 15. Initial Recommendation

1. Implement Voice input first with Automatic Speech Recognition (ASR), output as text.
2. Keep transport event model stable before adding Text-to-Speech (TTS).
3. Use conservative commit rules for tool actions until transcript stability metrics are strong.
