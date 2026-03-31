# Session Persistence Optimization Design

## Goal

Compare the main options for improving `SessionStore` persistence beyond the
current "rewrite the whole session file every turn" model.

This document focuses on:

1. write amplification
2. long-lived session growth
3. recovery simplicity
4. compatibility with the current `SessionStore` contract
5. how well each option fits a long-running assistant / agent runtime


## Current Behavior

Today the default store is `JsonlSessionStore`.

The current write path is:

1. `SessionStore.persist_turn_messages(...)` appends new entries into the in-memory `Session`
2. `SessionStore.save(session)` rewrites the full `sessions/<key>.jsonl`
3. consolidation updates only `last_consolidated`
4. consolidated messages remain physically present in the JSONL file

This gives the system a very simple mental model:

- one file per session
- full snapshot on every save
- easy recovery
- append-only logical transcript

But it also creates clear costs:

- write cost grows with session length
- long-lived sessions continuously increase file size
- consolidated messages still occupy disk and rewrite bandwidth


## What We Want From a Better Design

An improved persistence design should ideally preserve:

- simple debugging
- deterministic history replay
- easy integration with `SessionStore`
- safe crash recovery

while improving:

- per-turn write cost
- physical session growth
- long-running assistant suitability


## Option 1: Keep Full Snapshot Rewrites

### Description

Keep the current design:

- load entire session into memory
- mutate in memory
- rewrite the full JSONL snapshot on every save

### Strengths

- simplest implementation
- easy to reason about
- single file is easy to inspect manually
- crash recovery is straightforward
- works well for small and medium sessions

### Weaknesses

- write cost is `O(session_size)` every turn
- disk usage keeps growing even after consolidation
- less suitable for 24-hour assistants or high-turn sessions

### Best Fit

- MVP
- single-user experimentation
- early framework bring-up

### Verdict

Good as a baseline, not ideal as the long-term default.


## Option 2: Append-Only JSONL + Metadata Checkpoint

### Description

Separate the persistence model into:

- append-only message log
- lightweight metadata checkpoint for:
  - `last_consolidated`
  - timestamps
  - session metadata

Instead of rewriting the whole file each turn:

- append new messages to the log
- update metadata separately

### Strengths

- per-turn writes become much cheaper
- preserves human-readable files
- keeps the current JSONL debugging story
- still fits the current `SessionStore` mental model

### Weaknesses

- recovery logic becomes slightly more complex
- metadata and log can drift if not written carefully
- still does not solve infinite physical growth by itself

### Best Fit

- next-step evolution from the current design
- teams that still want file-based transparency

### Verdict

The most natural low-risk upgrade if we want to stay file-backed.


## Option 3: Full Snapshot + Periodic Physical Compaction

### Description

Keep the current save model, but after consolidation:

- physically trim older consolidated messages from the session file
- rewrite a smaller session snapshot

In other words:

- logical compaction already exists through `last_consolidated`
- this option adds physical compaction

### Strengths

- low conceptual change
- keeps current contract mostly intact
- directly reduces long-term file growth
- easiest way to improve current behavior without redesigning writes

### Weaknesses

- per-turn writes are still full rewrites
- compaction timing must be chosen carefully
- transcript fidelity is reduced unless archived elsewhere

### Best Fit

- when the biggest current pain is file growth, not write latency

### Verdict

Very practical if we want a minimal improvement soon.


## Option 4: SQLite-Backed SessionStore

### Description

Move session persistence into an embedded database:

- messages stored as rows
- session metadata stored separately
- optional indexes for session lookup, timestamps, and roles

### Strengths

- much better write behavior
- easier partial reads and truncation
- natural place for compaction and archival policies
- stronger foundation for long-running assistants

### Weaknesses

- less human-readable than JSONL
- higher implementation complexity
- harder to debug with only a text editor
- requires a clear migration story

### Best Fit

- long-lived local assistants
- multi-instance runtime
- future replay / eval / audit features

### Verdict

Probably the strongest long-term storage model, but not the lowest-risk next step.


## Option 5: Hybrid Log + Archive Split

### Description

Split session persistence into two layers:

- a small active session log for recent `L1`
- a separate archive file or store for old consolidated transcript segments

This means:

- recent active session stays small
- historical transcript still exists elsewhere

### Strengths

- active write path stays cheap
- transcript is still preserved
- maps well to `L1 active` vs `archived transcript`

### Weaknesses

- lifecycle semantics get more complicated
- replay now spans multiple files/stores
- more moving parts than simple compaction

### Best Fit

- when we care about preserving exact transcript history
- but do not want active sessions to grow forever

### Verdict

Architecturally strong, but more complex than we probably need right now.


## Comparison Summary

| Option | Write Cost | Physical Growth | Simplicity | Long-Term Suitability |
|---|---|---|---|---|
| Full snapshot rewrite | Poor for long sessions | Poor | Excellent | Fair |
| Append-only + checkpoint | Good | Fair | Good | Good |
| Snapshot + physical compaction | Fair | Good | Very good | Good |
| SQLite-backed store | Very good | Very good | Fair | Excellent |
| Hybrid log + archive split | Good | Very good | Moderate | Excellent |


## Recommended Direction

### Short term

Prefer **Option 3: physical compaction after consolidation**.

Reason:

- smallest conceptual jump
- directly addresses unbounded file growth
- minimal disruption to the current `SessionStore` contract

### Medium term

Then consider **Option 2: append-only log + metadata checkpoint** if write cost becomes the next real bottleneck.

Reason:

- preserves file-based transparency
- improves per-turn write efficiency
- still keeps the current development/debugging style

### Long term

If the project really becomes a long-running personal assistant runtime, move toward **Option 4: SQLite-backed SessionStore**.

Reason:

- best overall fit for:
  - long-lived sessions
  - multiple instances
  - replay/eval/audit
  - future scaling of local runtime state


## Suggested Execution Sequence

1. Add physical compaction policy after successful consolidation
2. Keep exact transcript retention explicit:
   - either archive before compaction
   - or accept transcript loss as a policy decision
3. Measure write frequency and session growth on real usage
4. Only then decide whether append-only JSONL is enough
5. Move to SQLite only if real usage proves JSONL evolution is no longer worth it


## Practical Recommendation

If we optimize too early, we risk turning `SessionStore` into an infrastructure project.

The most balanced path is:

1. keep the current contract
2. add physical compaction first
3. observe real workload
4. upgrade storage format only when the pain is proven

That gives us the best trade-off between:

- framework stability
- implementation cost
- long-term runtime viability
