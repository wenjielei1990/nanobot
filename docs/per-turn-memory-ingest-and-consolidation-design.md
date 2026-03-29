# Per-Turn Memory Ingest And Consolidation

## Goal

Clarify the division of responsibilities between:

1. `SessionStore`
2. `MemoryBackend.ingest_turns(...)`
3. `MemoryBackend.consolidate(...)`

This design is intended to avoid a common failure mode:

- treating consolidation as the only way memory ever sees conversation data
- or, in the opposite direction, collapsing `SessionStore` and `MemoryBackend` into one overly broad abstraction too early

The recommended direction is:

- keep `SessionStore` as the source of truth for `L1`
- send every completed turn into `MemoryBackend.ingest_turns(...)`
- keep `consolidate(...)` as a separate summarization / archival / promotion mechanism


## Current Mental Model

Today the runtime roughly behaves like this:

1. `SessionStore` owns recent exact conversation history
2. `ContextAssembler` builds the prompt from:
   - `L1` recent session history
   - external memory returned by `MemoryBackend`
3. when session history grows beyond a threshold, `AgentLoop` triggers `MemoryBackend.consolidate(...)`
4. consolidation writes summary artifacts into file-backed memory

This is workable, but it can accidentally imply:

- memory only learns about conversation through consolidation
- fresh turns are visible to memory only after compression

That implication is too narrow for a modular memory system.


## Recommended Direction

The system should distinguish two memory write paths:

1. **Per-turn ingest**
2. **Periodic consolidation**

These are related, but they are not the same thing.


## 1. SessionStore Responsibility

`SessionStore` should continue to own `L1`.

`L1` means:

- exact recent transcript
- message ordering
- tool call / tool result sequence
- immediate next-turn context
- reset / clear / session lifecycle semantics

`SessionStore` is the right place for:

- `get_history(...)`
- `persist_turn_messages(...)`
- `reset(...)`
- `build_consolidation_state(...)`
- `apply_consolidation_result(...)`

`SessionStore` should remain the source of truth for exact recent conversation state.

Even if memory ingest becomes richer, `SessionStore` should still be responsible for:

- low-latency exact replay
- deterministic turn slicing
- immediate read-after-write availability for next-turn prompting


## 2. Per-Turn Ingest Responsibility

`MemoryBackend.ingest_turns(...)` should be the continuous write path into external / derived memory.

Per-turn ingest should happen after a turn is persisted into `SessionStore`.

Typical flow:

1. run turn
2. persist turn to `SessionStore`
3. asynchronously or synchronously call `MemoryBackend.ingest_turns(session_key, turns)`

### Purpose of per-turn ingest

Per-turn ingest is for:

- indexing
- feature extraction
- candidate fact detection
- pending memory updates
- backend-specific buffering
- event logging for future retrieval systems

Per-turn ingest is **not** required to produce user-visible summaries immediately.

### Important property

Per-turn ingest means:

- memory sees every new turn
- consolidation is no longer the only opportunity for memory to observe conversation

This is especially important for future backends such as:

- DB/RAG backends
- OpenViking-style context engines
- backends with async indexing or delayed materialization


## 3. Consolidation Responsibility

`MemoryBackend.consolidate(...)` should remain a separate path with a different job.

Consolidation is for:

- compressing old `L1` conversation state
- generating `L2` summaries
- writing archival history
- promoting important material toward longer-term memory
- reducing prompt pressure from long exact transcripts

Consolidation should be viewed as:

- summarization
- archival
- promotion

not as:

- basic memory ingestion

### Consequence

If consolidation is delayed, skipped, or temporarily disabled:

- `SessionStore` still works
- `MemoryBackend.ingest_turns(...)` still sees new turns
- retrieval backends can still accumulate raw or semi-structured signals


## 4. Why SessionStore Should Not Be Merged Into MemoryBackend Yet

It may be tempting to let `MemoryBackend` fully absorb `SessionStore`, especially if every turn is already being ingested.

This is not recommended yet.

### Reason 1: different semantics

`SessionStore` owns exact transcript semantics.

`MemoryBackend` owns derived / external memory semantics.

Those are not the same:

- transcript storage needs strong consistency
- memory retrieval may be async, delayed, or approximate

### Reason 2: different latency expectations

`L1` needs immediate exact availability for the next turn.

External memory may support:

- async ingest
- eventual consistency
- slower retrieval
- approximate ranking

### Reason 3: better backend extensibility

Not every `MemoryBackend` is a good transcript store.

Forcing all backends to also implement:

- session reset
- recent history slicing
- exact tool/result replay

would make the memory contract too broad.


## 5. Recommended Runtime Flow

### Read path

1. `SessionStore.get_history(...)` provides `L1`
2. `MemoryQueryPlanner` decides whether to fetch external memory
3. `MemoryBackend.get_context_memory(...)` returns external memory items
4. `ContextAssembler` builds final prompt from:
   - `L1`
   - external memory

### Write path

1. `SessionStore.persist_turn_messages(...)`
2. `MemoryBackend.ingest_turns(...)`
3. optional `MemoryBackend.consolidate(...)` when policy triggers


## 6. Contract Interpretation

### SessionStore

Keep this as:

- exact conversation state
- deterministic lifecycle owner

### MemoryBackend.ingest_turns(...)

Interpret this as:

- “observe new turns”
- “update backend-specific derived state”

not necessarily:

- “produce final summary now”

### MemoryBackend.consolidate(...)

Interpret this as:

- “compress and promote older session material”

not:

- “the only memory write path”


## 7. Practical Guidance For The Current Repo

Short-term recommendation:

1. keep `SessionStore` and `MemoryBackend` separate
2. keep `AgentLoop` responsible for calling both
3. start treating `ingest_turns(...)` as the normal per-turn path
4. keep `consolidate(...)` as optional compression/promotion

This gives the repo a cleaner evolution path:

- today: file-backed memory can keep `ingest_turns(...)` minimal or even no-op
- later: richer backends can implement real per-turn indexing without changing `AgentLoop`


## 8. Future Evolution

If a future backend can truly support both:

- exact transcript semantics
- external memory semantics

then the system could eventually evolve toward a higher-level abstraction, for example:

- `ConversationStore`
  - transcript facet
  - memory facet

But that should come after:

- per-turn ingest semantics are stable
- consolidation semantics are stable
- multiple backend styles have been tried

Not before.


## 9. Recommendation

The recommended design is:

1. **Do not merge `SessionStore` into `MemoryBackend` yet**
2. **Do send every completed turn into `MemoryBackend.ingest_turns(...)`**
3. **Keep consolidation as a distinct summarization / archival / promotion mechanism**

Short version:

- `SessionStore` owns exact recent conversation
- `ingest_turns(...)` lets memory observe every turn
- `consolidate(...)` compresses and promotes older material
