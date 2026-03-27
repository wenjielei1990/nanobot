# Nanobot Memory System Design (Extensible L1/L2/L3 + External Backend)

Status: Draft  
Topic: Better Memory System  
Scope: Replace file-only long-term memory with a scalable and replaceable memory backend while preserving current behavior during migration.

## 1. Background

Current memory implementation is file-based:

1. `MEMORY.md` for long-term memory summary.
2. `HISTORY.md` for append-only log.
3. Session messages stored in JSONL and periodically consolidated by LLM.

Relevant code:

1. `nanobot/agent/memory.py`
2. `nanobot/agent/context.py`
3. `nanobot/agent/loop.py`
4. `nanobot/session/manager.py`

## 2. Problem Statement

File-based memory is simple and robust, but has scaling limits:

1. `MEMORY.md` growth increases prompt size and retrieval noise.
2. `HISTORY.md` is grep-friendly but not semantic-search friendly.
3. No structured metadata for ranking, decay, confidence, privacy class.
4. No clean support for hybrid retrieval (keyword + vector + recency).
5. Interface semantics are still biased toward local files, which makes external backend replacement harder.

## 3. Goals

1. Support long-lived personal-agent memory at larger scale.
2. Keep context window bounded with top-k retrieval.
3. Improve recall quality via semantic retrieval + reranking.
4. Support incremental migration from current file-based memory.
5. Keep local-first developer experience.
6. Prioritize memory quality over memory size with explicit admission, ranking, and cleanup rules.
7. Introduce a three-tier memory system (L1/L2/L3) for better latency and recall balance.
8. Keep `AgentLoop` backend-agnostic so memory engine can be swapped by configuration.
9. Support external context engines (for example, OpenViking) through adapter-based integration.

## 3.1 Design Principle: Memory Quality Over Memory Size

This design treats memory as a precision system, not a storage-maximization system:

1. Storing more memories is not a goal by itself.
2. Retrieved memories must be relevant, recent enough, and trustworthy.
3. Low-quality memories should be downgraded, superseded, or excluded.
4. The prompt context budget should favor high-signal memories over larger memory volume.

## 4. Non-Goals

1. No full distributed memory service in v1.
2. No cross-user shared memory in v1.
3. No hard real-time streaming memory ingestion in v1.
4. No requirement that memory writes are immediately queryable (allow eventual consistency).

## 5. High-Level Architecture

Memory layers:

1. L1 Immediate memory (fast path):
   - recent turns from current session (for example, last 10 user-aligned turns).
2. L2 Session summary memory (warm path):
   - structured rolling summaries of earlier messages in the same session.
3. L3 Long-term memory (cold/deep path):
   - DB-backed structured memory + hybrid retrieval (keyword + vector + recency).

Core components:

1. `MemoryBackend` facade (single out-of-session memory entrypoint for `AgentLoop`)
2. `SessionStore` (L1 session history source)
3. `ContextAssembler` (injects `L1 + external memory items`)
4. `FileMemoryBackend` adapter (compatibility default)
5. `RagMemoryBackend` adapter (DB + vector retrieval)
6. `OpenVikingMemoryBackend` adapter (external context engine integration)

Internal (backend-private) components:

1. retrieval strategy (rule/vector/hybrid)
2. memory consolidator (extract/update memory)
3. session summarizer (L1 -> L2)
4. promotion/conflict policy (L2 -> L3)
5. optional memory-agent/LLM worker (for extraction and conflict resolution)

## 5.1 Three-Tier Memory Design

### L1: Immediate conversation context

1. Default source for fastest response and lowest latency.
2. Contains only recent turns; no heavy retrieval needed.
3. Optimized for in-progress conversation coherence.

### L2: Same-session historical summary

1. Captures older content from the current session as structured summary blocks.
2. Should be segmented by topic/task/decision (not one giant summary blob).
3. Injected into prompt with strict token budget and priority rules.

### L3: Long-term DB + RAG memory

1. Stores durable facts/preferences/episodes/tasks across sessions and time horizons.
2. Triggered when L1+L2 are insufficient or query indicates long-horizon recall.
3. Returns top-k reranked items only; supports privacy and safety filtering.

## 6. Data Model (Proposed)

Main table: `memory_items`

1. `id` (uuid)
2. `user_id` / `agent_id`
3. `session_key`
4. `memory_type` (`fact`, `preference`, `episode`, `task_context`)
5. `content` (canonical memory text)
6. `summary` (short form for prompt injection)
7. `importance` (0-1)
8. `confidence` (0-1)
9. `privacy_level` (`public`, `private`, `sensitive`)
10. `created_at`, `updated_at`, `last_accessed_at`
11. `source_turn_id`, `source_trace_id`
12. `ttl_at` (optional expiration)
13. `is_active` (soft delete / superseded memory)
14. `quality_state` (`candidate`, `accepted`, `deprecated`, `rejected`)
15. `supersedes_memory_id` (nullable; points to older/conflicting memory)
16. `usage_success_count`, `usage_negative_count` (feedback signals for quality tuning)

Embedding table (or columns):

1. `memory_item_id`
2. `embedding_model`
3. `embedding_vector`
4. `embedded_at`

Session summary table: `session_summary_blocks` (for L2)

1. `id` (uuid)
2. `session_key`
3. `block_type` (`topic`, `decision`, `open_question`, `task_progress`)
4. `summary`
5. `source_start_turn`, `source_end_turn`
6. `importance`, `confidence`
7. `created_at`, `updated_at`
8. `is_active`

## 7. Read Path (Retrieval)

For each incoming user message:

1. Build L1 context:
   - recent turns from current session (immediate memory).
2. Run a `MemoryQueryPlanner` step:
   - inspect current message and recent history,
   - decide whether deeper retrieval is needed,
   - generate one or more retrieval tasks.
3. Call `MemoryBackend.get_context_memory(...)` with a retrieval plan:
   - each task can carry its own scope, query text, and `top_k`.
4. Backend internally performs:
   - L2 selection from same-session summaries,
   - optional L3 retrieval for tasks that request it,
   - merge/rerank/dedup,
   - source/quality filtering.
5. Safety filter:
   - privacy policy and context scope checks.
6. Inject selected context:
   - `L1 + external memory items`.
7. Enforce context budget policy:
   - prioritize higher score density (signal per token),
   - drop low-confidence/low-utility candidates first.

## 7.1 L3 Trigger Policy (Important)

Do not rely only on "model feels not enough context." Use hybrid trigger policy in the planner:

1. Deterministic rules as baseline (time cues, low lexical overlap, unresolved entities).
2. Optional model judge as secondary signal.
3. Conservative fallback:
   - if trigger confidence is low, ask clarification or continue with L1+L2 first.

## 7.2 Backend Capability Model

Expose capabilities for runtime-safe behavior:

1. generic retrieval/read features
2. `async_ingest`
3. `eventual_consistency`

`AgentLoop` should use capabilities to avoid invalid assumptions, but retrieval scope choice should come from planner output rather than fixed backend-native tiers.

## 8. Write Path (Consolidation)

1. L1 maintenance:
   - keep immediate recent-turn window for each active session.
2. Turn ingestion:
   - send new turns into `MemoryBackend.ingest_turns(...)`.
   - allow sync or async implementation.
3. L1 -> L2 summarization:
   - summarize older same-session turns into structured summary blocks.
4. L2 -> L3 promotion:
   - promote only high-value repeated/stable items into long-term DB memory.
5. Consolidator upsert:
   - write promoted items with metadata, embeddings, and source links.
6. Conflict handling:
   - use supersede/deprecate links for changed user facts/preferences.
7. Optional export:
   - keep `MEMORY.md` as human-facing snapshot if desired.
8. Retrieval backfill:
   - high-quality L3 hits can be cached into L2 for faster follow-up turns.

## 8.1 Contract Shape for Replaceability

Recommended `MemoryBackend` facade methods:

1. `capabilities()`
2. `get_context_memory(session_key, user_text, l1_history, retrieval_plan)`
3. `ingest_turns(session_key, turns)`
4. `consolidate(session, model, archive_all, memory_window)`

File-specific methods are implementation details for `FileMemoryBackend`, not required API for all backends.

## 8.2 Memory Quality Controls

### A. Admission policy

1. New memory candidates start as `candidate`.
2. Promote to `accepted` only when confidence and relevance thresholds pass.
3. Reject low-signal or redundant content.

### B. Conflict and supersede policy

1. Detect conflicts within same memory category (for example, user preference changed).
2. Mark outdated item as inactive/deprecated and link via `supersedes_memory_id`.
3. Prefer latest high-confidence item during retrieval.

### C. Decay and cleanup policy

1. Decay retrieval weight for stale and unused memories.
2. Periodically archive or remove rejected/deprecated low-value items.
3. Keep compact, high-value memory sets rather than unbounded growth.

### D. Feedback loop

1. Track whether injected memories were useful in final response quality.
2. Increase rank weight for consistently useful memories.
3. Down-rank memories correlated with irrelevant or wrong responses.

## 9. Storage/Backend Options

This section compares practical backend options.

## 9.1 Option A: SQLite + sqlite-vec (Local-first)

### Pros

1. Very simple deployment (single local file).
2. Excellent for local dev and single-user use cases.
3. No separate DB server process required.
4. Easy backup/restore by copying DB file.
5. Lower operational overhead and cost.

### Cons

1. Weaker concurrency model under heavy multi-client writes.
2. Horizontal scaling is limited.
3. Operational features (replication/failover) are weaker than Postgres.
4. Advanced observability and multi-tenant controls are limited.

### Best fit

1. Personal/local agent.
2. Early product stage.
3. Developer-first and offline-capable workflows.

## 9.2 Option B: Postgres + pgvector (Service-first)

### Pros

1. Strong concurrency and production reliability.
2. Better multi-user/multi-tenant support.
3. Rich ecosystem for migrations, backups, observability.
4. Easier integration with existing cloud infra.
5. Clearer path to horizontal/operational scaling.

### Cons

1. Higher deployment and ops complexity.
2. Requires running and maintaining DB service.
3. Less convenient for single-user local usage.
4. Higher infra cost at small scale.

### Best fit

1. Team-hosted/shared deployment.
2. SaaS or enterprise scenarios.
3. Higher concurrency and long-running production workloads.

## 9.3 Option C: OpenViking as External Memory Backend

### Why it fits

1. Context-oriented architecture with hierarchical organization.
2. Separation of content storage and semantic/vector indexing.
3. Strong session + retrieval workflow primitives.
4. Compatible with async extraction pipelines.

### Integration model

1. Build `OpenVikingMemoryBackend` adapter implementing the same facade.
2. Map `ingest_turns` to OpenViking session commit/extraction workflow.
3. Map `get_context_memory` to OpenViking retrieval and ranking pipeline.
4. Normalize returned items into shared `MemoryItem` schema.

### Tradeoffs

1. Higher integration complexity than local file backend.
2. Different consistency and latency characteristics.
3. Requires adapter-level compatibility tests.

## 9.4 Decision Guidance

1. If primary target is personal/local assistant now: choose SQLite first.
2. If primary target is hosted multi-user product soon: choose Postgres first.
3. If external context platform is strategic: use adapter path (for example, OpenViking).
4. Hybrid strategy is valid:
   - v1 local: SQLite
   - v2 hosted: Postgres
   - optional v3 external backend (OpenViking or other)
   - keep one logical `MemoryBackend` API to avoid lock-in.

## 10. Recommended Phased Plan

## Phase 0: Baseline and instrumentation

1. Add memory retrieval quality metrics.
2. Track memory context token usage.
3. Measure current latency and answer quality baseline with file-only memory.

## Phase 1: Abstraction layer

1. Introduce `MemoryBackend` facade.
2. Keep existing file backend as default.
3. Introduce `get_context_memory` and `ingest_turns` contracts.
4. Introduce L2 summary block abstraction (in-memory/file-backed initially).

## Phase 2: L2 rollout (same-session summary)

1. Add rolling structured session summaries.
2. Keep L3 disabled by default.
3. Validate latency and quality improvement over L1-only baseline.

## Phase 3: DB backend (shadow write)

1. Implement DB backend and write in parallel with file backend.
2. Keep retrieval mostly on L1+L2.
3. Validate compatibility of capability flags and eventual consistency behavior.

## Phase 4: L3 triggered retrieval

1. Enable L3 retrieval via planner-driven trigger policy (not always-on).
2. Compare trigger precision, retrieval quality, and latency.
3. Pilot one external adapter (for example, OpenViking) in offline replay.

## Phase 5: Optimize promotion/decay and cleanup

1. Tune L2->L3 promotion thresholds and conflict policies.
2. Reduce dependence on `MEMORY.md` as source of truth.
3. Keep `MEMORY.md` as user-facing snapshot/report if desired.

## 11. Evaluation Plan

Use task-driven evaluation:

1. Recall@K for known facts/preferences.
2. Precision@K for retrieved memories (relevance quality).
3. Context token budget usage and signal-per-token score.
4. Response quality for personalization tasks.
5. Latency impact from retrieval.
6. Wrong-memory injection rate (safety metric).
7. Memory conflict resolution accuracy rate.
8. Deprecated-memory retrieval rate (should trend down).
9. L3 trigger precision/recall (did we trigger deep retrieval at the right time).
10. Tier usage profile (L1-only, L1+L2, L1+L2+L3 ratios).
11. Cross-session long-horizon question success rate.
12. Backend compatibility parity score (same prompt, comparable memory items across backends).
13. Ingest-to-query freshness lag (especially for async backends).

## 12. Risks and Mitigations

1. Risk: Stale or conflicting memories.
   - Mitigation: confidence scoring + supersede policy + source linking.
2. Risk: Privacy leakage via retrieval.
   - Mitigation: privacy tags + strict filtering before prompt injection.
3. Risk: Higher latency.
   - Mitigation: small top-k, caching, async embedding pipeline.
4. Risk: Schema churn.
   - Mitigation: versioned schema migrations and compatibility tests.
5. Risk: Over-pruning useful long-tail memories.
   - Mitigation: conservative defaults, soft-delete first, and restore path from traceable source turns.
6. Risk: L2 summaries lose nuance or introduce bias.
   - Mitigation: structured summary blocks, source-turn references, and periodic summary quality checks.
7. Risk: L3 triggered too often and hurts latency.
   - Mitigation: rule-first trigger thresholds, caching, and trigger-quality tuning.
8. Risk: External backend behavior diverges from local backend.
   - Mitigation: adapter contract tests + replay parity checks + capability-aware runtime.

## 13. Initial Recommendation

Recommended v1 approach:

1. Implement three-tier memory incrementally:
   - L1 immediate turns,
   - L2 structured same-session summaries,
   - L3 DB+RAG retrieval on triggered demand.
2. Start with `SQLite + sqlite-vec` for L3 in local-first mode.
3. Keep `Postgres + pgvector` as configuration-compatible upgrade path.
4. Keep a single `MemoryBackend` facade so backend can switch by configuration without changing agent logic.
5. Reserve adapter path for external systems such as OpenViking.
