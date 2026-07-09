# Nanobot Brain Design Master Index

Status: Draft
Purpose: Single entry point for all design docs and recommended implementation sequence.

## 1. Core Input

1. [Dev Plan](./dev_plan.md)
   Source discussion notes and high-level goals.

## 2. Architecture and Foundation

1. [Repo Split and Refactor Master Plan](./repo-split-and-refactor-plan.md)
   Unified strategy + detailed PR-by-PR execution plan for backend/frontend split, contract sync, deployment simplicity, and repo refactor.

## 3. Capability Design Topics

Memory-related design documents are grouped under [`./memory/`](./memory/README.md).

1. [Memory System Design (DB + RAG)](./memory/memory-system-design.md)
   Scalable memory architecture with `SQLite + sqlite-vec` and `Postgres + pgvector` options.
2. [Temporal Memory Backend Design](./memory/temporal-memory-backend-design.md)
   Transcript-rooted temporal memory backend with per-turn fact/event log, Dreaming-based promotion, and current-state vs historical-state retrieval.
3. [Dual-Thinking Mode Design](./dual-thinking-mode-design.md)
   Fast/slow routing policy and escalation model.
4. [Voice Native Design](./voice-native-design.md)
   Streaming voice input/output architecture and latency strategy.
5. [Trust, Safety, and Budget Control Design](./trust-safety-and-budget-design.md)
   Layered safety controls plus runtime cost governance.
6. [Reliability-First Agent Design](./reliability-first-agent-design.md)
   Thin reliability baseline (timeouts, bounded retries, idempotency, stable errors) with staged hardening later.
7. [Human-in-the-Loop Control Design](./human-in-the-loop-control-design.md)
   Explicit approval gates, pause/resume/cancel lifecycle, and reversible-action patterns for risky or expensive actions.
8. [Agent Swarm / Agent Group Design](./agent-swarm-design.md)
   Single-agent vs coordinator/sub-agent direction and rollout.
9. [Self-Evolution Design](./memory/self-evolution-design.md)
   Nightly improvement loop with strict audit and rollback controls.
10. [Dreaming Mode Design](./memory/dreaming-mode-design.md)
   Low-activity background maintenance framework covering reflection, memory cleanup, short-term state decay, and staged self-evolution proposals.
11. [Eval System Design](./eval-system-design.md)
   Core/product/replay evaluation framework and CI/CD gates.
12. [Local Debug Web UI Design](./local-web-ui-design.md)
   Minimal in-repo Web UI for local debugging with multimodal-ready input and chat-space isolation.
13. [Chat Turn UI Projection Design](./chat-turn-ui-projection-design.md)
   Unified turn-level chat rendering for real-time updates and transcript-backed recovery, with collapsible intermediate process display.
14. [Tool Gating and Dynamic Exposure Design](./tool-gating-and-dynamic-exposure-design.md)
   Layered tool exposure strategy to reduce fixed `tool_schemas` prompt cost while preserving tool discovery, safety, and future large-tool ecosystems.
15. [Commute Traffic Design](./feature/commute-traffic-design.md)
   Google Routes API based commute ETA and traffic summary feature for daily assistant workflows.

## 4. Future Topics

1. [Agent Core Future Topics](./agent-core-future-topics.md)
   Additional popular and hard problems, with suggested project priorities.
2. [Runtime Task And Idea Log](./runtime-task-and-idea-log.md)
   Living backlog for runtime tasks, follow-up items, and discussion ideas that should not be lost.
3. [Session Checkpoint Dirty + Debounce Flush Design](./session-checkpoint-debounce-flush-design.md)
   Debounced checkpoint persistence strategy that reduces hot-path session rewrites while keeping transcript as the only durable truth.
4. [Trace Persistence V1 Design](./trace-persistence-v1-design.md)
   Minimal file-backed debug trace persistence with memory-first lookup and session-scoped trace retrieval.
5. [Agent Core Capability Roadmap](./agent-core-capability-roadmap.md)
   Updated next-phase roadmap focused on memory/context quality, routing, and workflow competence after the persistence/debug foundation work.
6. [Query-Time Context Governance Design](./query-time-context-governance-design.md)
   Detailed Chinese design for the next capability phase: tool-result budgeting, context accounting, retrieval planning, and assembled-context guards.
7. [Abstract Memory vs Reference Design](./memory/abstract-memory-vs-reference-design.md)
   Discussion record and design direction for separating abstract memory, exact reference snippets, and future scope-aware memory boundaries.
8. [Reference Search Policy V1 Design](./memory/reference-search-policy-design.md)
   Detailed Chinese implementation design for when query-time must search exact references from transcript/workspace instead of relying only on abstract memory.

## 5. Recommended Implementation Sequence

Recommended sequence balances risk reduction first, then capability expansion.

## Phase A: Foundations

1. Repo split / contract strategy
2. Agent-focused refactor execution
3. Observability baseline (trace IDs, replayable logs)

## Phase B: Safety + Cost + Eval (Before aggressive feature growth)

1. Trust/safety/budget controls
2. Eval system (offline + replay + CI gates)

## Phase C: Memory + Routing

1. Memory system upgrade
2. Dual-thinking routing

## Phase D: Real-time and Multi-Agent Expansion

1. Voice-native pipeline
2. Controlled coordinator + specialist sub-agent pilot

## Phase E: Adaptive Systems

1. Dreaming mode / background reflection
2. Self-evolution (suggest-first)
3. Gradual low-risk auto-apply with strict policy gates

## 6. Dependency Map (High Level)

1. Trust/safety and eval should precede broad autonomous behavior expansion.
2. Memory upgrade should be in place before long-horizon autonomy improvements.
3. Multi-agent and self-evolution depend on strong observability and budget control.
4. Voice rollout should reuse the same transport contracts and safety policies.

## 7. Suggested Next Step

For immediate execution:

1. Continue with the PR sequence from [Repo Split and Refactor Master Plan](./repo-split-and-refactor-plan.md).
2. In parallel, implement Phase B guardrails (safety + budget + eval gates) to protect later feature rollout.
