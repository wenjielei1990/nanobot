# Nanobot Core Modular Architecture Design

Status: Draft  
Audience: Maintainers / Core contributors  
Purpose: Make memory and context systems replaceable with minimal impact on agent loop, including external context/memory systems such as OpenViking.

## 1. Background

Current agent core evolves fast, especially around:

1. memory management
2. context assembly
3. retrieval strategy

If these concerns stay tightly coupled inside runtime flow, every upgrade becomes high-risk and hard to test.

## 2. Problem Statement

Current implementation works, but key concerns are still mixed:

1. session persistence details leak into runtime orchestration.
2. memory consolidation and storage format are tightly bound.
3. context construction and retrieval policy are not cleanly separated.
4. replacing one subsystem risks regressions across the whole loop.

## 3. Goals

1. Introduce stable module contracts for session, memory, and context assembly.
2. Keep current behavior unchanged in phase 1 (compatibility-first).
3. Allow future plug-in backends (DB/RAG, remote services, alternate context builders).
4. Improve testability with explicit contract tests.
5. Expose a single `MemoryBackend` facade for all out-of-session memory (L2/L3).
6. Ensure compatibility with external memory engines without changing `AgentLoop`.

## 4. Non-Goals

1. Rewriting all runtime logic in one PR.
2. Immediate switch to DB/vector memory backend.
3. Changing end-user behavior in the first modularization phase.
4. Coupling memory contract to file-specific artifacts (`MEMORY.md`, `HISTORY.md`) as required API.

## 5. Design Principles

1. Behavior-preserving refactor first.
2. Dependency inversion: `AgentLoop` depends on interfaces, not concrete files.
3. One concern per module, clear ownership.
4. Small interfaces over heavy frameworks.
5. Co-located unit tests for each module (`nanobot/**/test_*.py`).

## 6. Target Architecture

`AgentLoop` keeps orchestration only, and delegates to three contracts:

1. `SessionStore`: session lifecycle and history slicing.
2. `MemoryBackend`: unified external memory facade (L2/L3 read + consolidation/write).
3. `ContextAssembler`: build final LLM input package.

High-level flow:

1. inbound message arrives
2. `SessionStore` loads state and L1 history
3. `MemoryQueryPlanner` decides retrieval strategy for this turn
4. `MemoryBackend` executes the retrieval plan and returns context memory items
5. `ContextAssembler` creates final prompt/messages from `L1 + external memory`
6. model execution runs
7. new turns appended through `SessionStore`
8. turns are ingested into `MemoryBackend` (sync or async)
9. optional consolidation via `MemoryBackend` (refreshes L2 and archives older context)

## 6.1 Retrieval Planning vs Backend Execution

`MemoryBackend` is the only out-of-session memory entrypoint exposed to `AgentLoop`.

However, `AgentLoop` should not hardcode a single static retrieval mode or assume that
the raw user message is always the only search query. Retrieval needs a planning step.

Recommended split:

1. `MemoryQueryPlanner`
   - inspects current user message, recent L1 history, and runtime constraints
   - decides whether this turn should stay on `L2` or expand into `L3`
   - may derive one or more search queries from the turn
2. `MemoryBackend`
   - executes the planned retrieval tasks
   - merges, reranks, filters, and returns `MemoryItem`s

Recommended retrieval scopes:

1. `l2_only`
   - return only the default session-level summary/context path
   - best for low latency and predictable behavior
2. `l2_l3`
   - return session summary plus optional long-term retrieval
   - best for long-horizon queries

How retrieval works is internal to backend and user-configurable:

1. rule-based retrieval strategy
2. embedding/vector retrieval strategy
3. hybrid strategy (rules + vector)

The planner should output a retrieval plan rather than a single top-level mode.
This is important because different derived queries may need different scopes. For example,
one task may search only `L2`, while another task for the same turn expands into `L3`.

The current runtime uses a lightweight `MemoryQuery` object as a transitional step.
Longer term, this should evolve into a richer `MemoryRetrievalPlan`.

Optional `memory-agent` support:

1. A dedicated small LLM/agent may be used inside `MemoryQueryPlanner` to decide whether to expand retrieval and to derive search queries.
2. Use deterministic heuristics as the default baseline; add model judgment only when it materially improves trigger quality.
3. A separate LLM/agent can still be used inside `MemoryBackend` for consolidation, fact extraction, and conflict resolution.
4. Keep the read path lightweight by default; avoid requiring planner-LLM calls on every turn.

## 6.2 External Backend Compatibility (OpenViking-Oriented)

Why this compatibility matters:

1. We may replace current file-based memory with an external context engine later.
2. Agent runtime should not change when backend changes.
3. Read path latency and write-path reliability requirements differ by backend.

OpenViking high-level reference (for design alignment):

1. OpenViking is a context-oriented system with hierarchical context organization.
2. It separates content storage and semantic/vector indexing.
3. It commonly uses asynchronous extraction/semantic pipelines.
4. Session commit and context retrieval are first-class operations.

Design implications for our `MemoryBackend` contract:

1. retrieval must be contract-first (`get_context_memory`) and backend-agnostic.
2. write path should support async ingest/eventual consistency.
3. file operations are implementation details, not required interface.
4. context items must carry source metadata (`id`, `source`, `tier`, `score`) for auditability.
5. capability flags should describe generic backend behavior, not force external systems to adopt our internal `L2/L3` naming.

## 6.3 Memory Tiers (L1/L2/L3)

This design follows a three-tier runtime memory model:

1. `L1` Immediate Conversation Context
   - What: recent raw turns in the current session.
   - Source: `SessionStore.get_history(...)`.
   - Usage: always injected into prompt.
   - Goal: preserve short-term continuity and turn-level grounding.

2. `L2` Session-Level Summary Memory
   - What: compact summary of older turns from the same session.
   - Source: consolidation output from `MemoryBackend.consolidate(...)`.
   - Typical storage in current system: `memory/HISTORY.md` plus distilled updates in `memory/MEMORY.md`.
   - Usage: injected as summarized context (not full raw transcript).
   - Goal: keep important medium-term context while controlling token cost.

3. `L3` Long-Term Retrieval Memory (DB/RAG-ready)
   - What: searchable long-term memory store (facts, events, prior decisions).
   - Source: `MemoryBackend.get_context_memory(...)` when a retrieval task expands scope into `L3`.
   - Usage: injected on demand by backend-internal retrieval strategy.
   - Goal: recover distant or sparse context (for example, "what happened months ago").

Operational rule:

1. default read order is `L1 -> L2 -> L3` (when backend mode enables L3).
2. `L3` should be trigger-based, not always-on.
3. writes first land in session turns; promotion to `L2/L3` happens via consolidation policy.

## 7. Proposed Contracts (Draft)

```python
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal, Protocol


@dataclass
class Turn:
    role: str
    content: Any
    timestamp: datetime
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class SessionState:
    key: str
    turns: list[Turn]
    last_consolidated: int = 0
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class MemoryItem:
    id: str | None = None
    tier: Literal["l2", "l3"]
    text: str
    score: float | None = None
    source: str | None = None
    timestamp: datetime | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class MemoryCapabilities:
    features: set[str] = field(default_factory=set)
    async_ingest: bool = False
    eventual_consistency: bool = False


@dataclass
class MemoryRetrievalTask:
    query_text: str
    scope: Literal["l2_only", "l2_l3"] = "l2_only"
    top_k: int = 8
    source: Literal["user", "rewrite", "expansion", "heuristic"] = "user"
    weight: float = 1.0
    metadata: dict[str, Any] = field(default_factory=dict)


class SessionStore(Protocol):
    def get_or_create(self, key: str) -> SessionState: ...
    def get_history(self, key: str, *, max_turns: int) -> list[dict[str, Any]]: ...
    def get_unconsolidated_count(self, key: str) -> int: ...
    def snapshot_unconsolidated(self, key: str) -> SessionState: ...
    def append_entries(self, key: str, entries: list[dict[str, Any]]) -> None: ...
    def append_turns(self, key: str, turns: list[Turn]) -> None: ...
    def set_last_consolidated(self, key: str, index: int) -> None: ...
    def clear(self, key: str) -> None: ...
    def save(self, key: str) -> None: ...


@dataclass
class MemoryRetrievalPlan:
    tasks: list[MemoryRetrievalTask] = field(default_factory=list)
    merge_strategy: str = "rerank"
    max_total_results: int = 8
    metadata: dict[str, Any] = field(default_factory=dict)


class MemoryQueryPlanner(Protocol):
    def plan(
        self,
        *,
        session_key: str,
        user_text: str,
        l1_history: list[dict[str, Any]],
    ) -> MemoryRetrievalPlan: ...


class MemoryBackend(Protocol):
    def capabilities(self) -> MemoryCapabilities: ...
    def get_context_memory(
        self,
        *,
        session_key: str,
        user_text: str,
        l1_history: list[dict[str, Any]],
        plan: MemoryRetrievalPlan | None = None,
    ) -> list[MemoryItem]: ...
    async def ingest_turns(
        self,
        *,
        session_key: str,
        turns: list[Turn],
    ) -> None: ...
    async def consolidate(
        self,
        session: SessionState,
        *,
        model: str,
        archive_all: bool,
        memory_window: int,
    ) -> bool: ...


class ContextAssembler(Protocol):
    def build(
        self,
        *,
        channel: str,
        chat_id: str,
        user_text: str,
        media: list[str] | None,
        l1_history: list[dict[str, Any]],
        external_memory: list[MemoryItem],
        skill_names: list[str] | None = None,
    ) -> dict[str, Any]: ...
```

## 8. Adapter Mapping (Current -> Modular)

Default adapters should preserve current behavior:

1. `JsonlSessionStore`
   - wraps current `nanobot/session/manager.py`
   - implementation may keep `SessionManager` as a temporary compatibility alias during migration
2. `FileMemoryBackend`
   - wraps current `nanobot/agent/memory.py`
   - provides unified `get_context_memory(...)` with `L2`-only behavior in v1
   - maps `ingest_turns` to local append/consolidation behavior
   - implementation may keep `MemoryStore` as a temporary compatibility alias during migration
3. `OpenVikingMemoryBackend` (future adapter)
   - maps retrieval to OpenViking context search
   - maps `ingest_turns`/`consolidate` to OpenViking commit/extraction workflow
4. `DefaultContextAssembler`
   - wraps current `nanobot/agent/context.py`
   - formats provided `external_memory` items only; it does not read backend storage directly

## 9. Layering Rules

1. `AgentLoop` can depend on contracts only.
2. adapters can depend on legacy implementations.
3. retrieval strategy is internal to `MemoryBackend` and cannot bypass memory write policy.
4. context assembler should be side-effect free.
5. `AgentLoop` should not assume memory write is immediately queryable.
6. New session, memory, retrieval-policy, and prompt-assembly logic should be added to `SessionStore`, `MemoryBackend`, `MemoryQueryPlanner`, or `ContextAssembler` first; `AgentLoop` should remain an orchestration shell.
7. Code review rule: if a change adds component-specific history slicing, persistence semantics, retrieval policy, or prompt-shaping logic directly into `AgentLoop`, it should be pushed down behind one of the four contracts unless there is a compelling orchestration-only reason.

## 10. Migration Plan

## Phase 0: Contract introduction (no behavior change)

1. add contract types and protocol interfaces
2. add default adapters wrapping existing modules
3. keep old code paths as implementation internals

## Phase 1: `AgentLoop` dependency inversion

1. inject interfaces into `AgentLoop` constructor
2. keep default wiring to current adapters
3. run regression tests to ensure parity

## Phase 2: Retrieval and memory extension points

1. stabilize `get_context_memory(...)` behavior across backends
2. add optional DB/RAG backend behind `MemoryBackend`
3. keep file backend as default
4. expose runtime mode switch: `l2_only` vs `l2_l3`
5. add capability-aware behavior (`features`, `async_ingest`, `eventual_consistency`)

## Phase 3: Hardening and observability

1. add contract-level metrics (latency, hit rate, failures)
2. add replay tests across adapter combinations
3. enforce compatibility checks in CI

## 11. Testing Strategy

Follow repo policy: unit tests should live near source modules.

1. contract tests for each interface implementation
   These should verify call semantics and boundaries rather than implementation internals.
   Example coverage:
   - `SessionStore`: append/history/reset semantics
   - `MemoryBackend`: consolidation consumes `ConsolidationState`, not raw session internals
   - `MemoryQueryPlanner`: key cue handling and scope choice
   - `ContextAssembler`: prompt assembly depends only on provided external memory, not backend storage side effects
2. adapter parity tests (old path vs adapter path)
3. end-to-end smoke tests through `AgentLoop` with default adapters
4. negative tests for fallback and error behavior

Suggested initial test files:

1. `nanobot/core/test_contracts.py`
2. `nanobot/session/test_jsonl_session_store.py`
3. `nanobot/agent/test_file_memory_backend.py`
4. `nanobot/agent/test_default_context_assembler.py`
5. `nanobot/agent/test_memory_backend_modes.py`
6. `nanobot/agent/test_memory_backend_capabilities.py`
7. `nanobot/agent/test_memory_backend_eventual_consistency.py`

## 12. Risks and Mitigations

1. Risk: over-abstraction slows iteration.
   - Mitigation: keep top-level contracts minimal in v1.
2. Risk: hidden behavior drift during adapter wrapping.
   - Mitigation: adapter parity tests and replay checks.
3. Risk: migration touches too many files at once.
   - Mitigation: phase-by-phase PRs, each independently releasable.
4. Risk: external backend semantics differ (async ingest, delayed index updates).
   - Mitigation: define capability contract and eventual-consistency-safe runtime behavior.

## 13. Initial Recommendation

1. Start with Phase 0 and Phase 1 only.
2. Do not change runtime behavior until contract tests are green.
3. Begin DB/RAG experiments only after modular baseline is stable.
