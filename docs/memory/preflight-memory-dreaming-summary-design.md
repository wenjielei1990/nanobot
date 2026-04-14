# Preflight / Memory / Dreaming Summary Design

Status: Draft  
Date: 2026-04-07  
Purpose: Summarize the current system direction across query-time preflight, memory architecture, per-turn memory ingest, and Dreaming Mode, and turn recent discussion into a practical next-step plan.

## 1. Why This Summary Exists

Recent discussion covered several linked subsystems:

1. query-time preflight
2. memory retrieval
3. exact internal reference search
4. per-turn memory ingest
5. current-state vs historical-state retrieval
6. Dreaming Mode as background consolidation

These topics were discussed across multiple documents.

This summary is meant to answer one practical question:

**what is the current overall system design, and what should we implement next?**

Related detailed docs:

1. [Reference Search Policy V1 Design](./reference-search-policy-design.md)
2. [Temporal Memory Backend Design](./temporal-memory-backend-design.md)
3. [Per-Turn Memory Ingest And Consolidation](./per-turn-memory-ingest-and-consolidation-design.md)
4. [Dreaming Mode Design](./dreaming-mode-design.md)
5. [Memory System Design](./memory-system-design.md)

## 2. High-Level Picture

The system should be understood as two connected planes:

1. `query-time plane`
   - fast path
   - answers the current user query
2. `maintenance-time plane`
   - slow path
   - updates and consolidates memory in the background

At a high level:

1. `preflight`
   - lightly interprets the query
   - prepares cheap grounding
2. `agent loop`
   - does deeper semantic understanding and tool-driven retrieval
3. `transcript`
   - remains exact source of truth
4. `memory backend`
   - stores derived temporal facts/events plus higher-level views
5. `Dreaming`
   - consolidates history into better long-term memory and better current views

## 3. Query-Time Design

### 3.1 Core principle

The agreed top-level rule is:

**preflight = lightweight semantic sketching + cheap grounding**  
**loop = deep semantic understanding + adaptive retrieval**

This means:

1. `preflight` should stay cheap
2. `preflight` should not try to solve the whole query
3. `loop` should retain the ability to refine retrieval and ask for more evidence

### 3.2 Evidence model

At query time, we are not just choosing "memory or search engine".

We are choosing among:

1. `Abstract Memory`
   - helps interpret the query
   - not exact evidence
2. `Internal Reference`
   - exact internal facts
   - transcript, workspace, internal stores
3. `External Reference`
   - exact external facts
   - future web/docs path

### 3.3 Query understanding in preflight

Preflight should do a shallow sketch, not full semantic parsing.

Its job is to answer:

1. is this `internal`, `external`, or `mixed`?
2. does it need `abstract` or `exact` evidence?
3. is there a clear referent?
4. is this a present-state question or a historical-state question?
5. is cheap internal grounding worth doing before the first LLM call?

This shallow sketch is intentionally small and frequency-oriented.

### 3.4 Query understanding in loop

The loop should be able to go deeper than preflight.

If the query is complex, ambiguous, mixed, or time-sensitive, the loop should be able to:

1. refine the query
2. choose between memory, internal reference, and external reference
3. call tools
4. produce more structured retrieval requests

This is especially important for:

1. long queries
2. mixed queries
3. historical queries
4. iterative verification

## 4. Query-Time View Selection

One of the most important conclusions is that query-time retrieval should not always prefer one memory view.

It should prefer the view that matches the question.

### 4.1 Two query views

The memory system should expose at least two retrieval views:

1. `current view`
   - best projection of what is true now
2. `historical view`
   - time-aware record of facts, events, and changes

### 4.2 View-selection rule

1. present-state questions
   - prefer `current view`
2. explicit time-scoped questions
   - prefer `historical view`
3. change-over-time questions
   - prefer `historical view`

Examples:

1. "what music do I like?"
   - current view
2. "what music did I like last year?"
   - historical view
3. "when did my taste change?"
   - historical view

So the more precise rule is:

**query-time should prefer the view that matches the question; current view is the default only for present-state questions.**

## 5. Memory System Design

### 5.1 Transcript remains source of truth

This remained stable throughout the discussion:

1. transcript should stay exact
2. transcript should not be replaced by semantic memory
3. transcript is the final fallback for exact wording, events, and provenance

### 5.2 Memory should not be one flat bucket

The current direction is not to collapse all memory into one undifferentiated backend.

Instead, memory should be understood as:

1. exact transcript truth
2. temporal fact/event log
3. current-state projection
4. higher-level long-term memory

### 5.3 What we borrow from Mem0

The strongest idea to borrow is:

1. every completed turn can produce a few lightweight facts/events
2. those can be written continuously
3. heavier consolidation can happen later

### 5.4 What we should not borrow from Mem0

Two things should not be copied directly:

1. current-state overwrite as the primary durable model
2. treating time/history as a secondary audit concern only

For nanobot, history must stay queryable.

## 6. Per-Turn Memory Ingest

### 6.1 Main idea

After each completed turn:

1. persist transcript
2. extract lightweight `atomic facts / events`
3. append them into a temporal fact/event log

This is not the same as long-term consolidation.

It is the continuous write path into derived memory.

### 6.2 Why append-only matters

We should not delete old user state as the main representation.

If a user changes their preference, we want to preserve:

1. the old state
2. the new state
3. the time of change
4. provenance back to transcript

This is necessary for:

1. present-state retrieval
2. historical-state retrieval
3. change-over-time retrieval

### 6.3 Bottom layer vs upper layer

The bottom layer should store:

1. facts
2. events
3. timestamps
4. scope
5. transcript provenance

The upper layer should store:

1. current-state summaries
2. medium-term patterns
3. durable profile memory

In one sentence:

**the bottom layer stores time-aware facts/events; the upper layer stores projections and abstractions.**

## 7. Current View Strategy

The discussion refined this a lot.

The right framing is not "a more advanced second layer."

It is:

1. one `historical view`
2. one `current view`
3. both derived from the same transcript-rooted temporal substrate

### 7.1 Two-stage current view

Current view should be maintained in two stages:

1. `provisional current view`
   - updated after each completed turn
   - cheap, incremental, possibly imperfect
2. `reconciled current view`
   - updated by Dreaming
   - slower, more careful, more globally consistent

This gives us:

1. good read-after-write freshness
2. low hot-path latency
3. a way to correct mistakes later

### 7.2 Practical runtime shape

At runtime, current-state retrieval can come from:

1. `base current snapshot`
2. plus recent deltas
3. plus transcript fallback if needed

This is better than rewriting the whole current-state memory after every message.

## 8. Temporal Semantics

This is where the system goes beyond Mem0.

### 8.1 Why time must be first-class

Mem0 has timestamps and history, but time is not really a first-class retrieval concept in the default path.

For nanobot, time needs to be first-class because we want to answer:

1. "what is true now?"
2. "what was true last month?"
3. "when did this change?"

### 8.2 Time fields

Recommended time fields include:

1. `occurred_at`
2. `mentioned_at`
3. `ingested_at`
4. `valid_from`
5. `valid_to`

These fields support:

1. event retrieval
2. historical windows
3. current-state reconstruction
4. validity intervals

### 8.3 Relative time handling

Relative time should be split across layers:

1. `preflight / loop`
   - extract temporal intent
   - for example `time_scope = last_month`
2. `time normalization`
   - convert to absolute windows
3. `backend`
   - execute temporal filters

This keeps natural-language understanding and deterministic retrieval separate.

## 9. Scope Model

We agreed that Mem0's scope idea is useful and worth adopting:

1. `user_id`
2. `agent_id`
3. `session_id`

These should be shared across:

1. per-turn ingest
2. memory retrieval
3. internal reference retrieval
4. Dreaming jobs

They help separate:

1. long-lived user memory
2. agent-specific lanes
3. current-session context

## 10. Dreaming Mode

### 10.1 Dreaming is not just self-evolution

Dreaming should be treated as a broader background maintenance framework.

It should include:

1. memory cleanup
2. temporal repair
3. current-view reconciliation
4. promotion to higher-level memory
5. self-evolution proposals

### 10.2 Dreaming must read historical view

One important principle became very clear:

**maintenance-time should always look at the historical view, not only the current view.**

That means Dreaming should read:

1. recent historical facts/events
2. older long-cycle memory
3. current projections as optional inputs

And then decide how to:

1. consolidate
2. repair
3. promote
4. refresh the reconciled current view

### 10.3 Why this matches the mental model

This is close to the desired "sleep-like" behavior:

1. hot path forms quick working memory
2. background maintenance replays and reorganizes history
3. current-state memory gets corrected and stabilized
4. long-term memory is updated more conservatively

## 11. Technology Direction

### 11.1 Main recommendation

For the next real memory backend step, the current recommendation is:

1. `PostgreSQL`
2. `pgvector`

as the canonical structured + temporal + semantic memory backend.

### 11.2 Why

The hardest problems in our design are not pure ANN retrieval.

They are:

1. transcript grounding
2. temporal windows
3. historical-state reconstruction
4. current-state projection
5. append-only fact/event storage
6. scope filtering

Because of that, a relational system should be the primary system of record.

`PostgreSQL + pgvector` is the best current balance because it gives us:

1. structured tables
2. time filtering
3. JSON metadata
4. SQL views / materialized views
5. vector search
6. a good path to a standalone backend service

### 11.3 Why not jump straight to split databases

`PostgreSQL + Qdrant` or another dedicated vector DB may still make sense later.

But it is probably too early right now because it introduces:

1. dual-write complexity
2. sync complexity
3. backfill complexity
4. more operational overhead than we need in this phase

## 12. What Feels Decided

These points feel relatively stable now:

1. transcript remains exact source of truth
2. preflight stays lightweight
3. loop keeps deeper adaptive retrieval power
4. memory should support both `current view` and `historical view`
5. bottom-layer memory should be append-only
6. Dreaming should reconcile and promote, not be the only place memory exists
7. scope should use `user_id / agent_id / session_id`
8. `PostgreSQL + pgvector` is the best next-step backend choice

## 13. What Is Still Open

These questions still feel open enough to leave flexible:

1. exact boundary between `L0 / L1 / L2`
2. how much of the temporal fact/event log should be vectorized
3. whether current view should be a SQL view, materialized view, or maintained table
4. how aggressive hot-path fact extraction should be
5. how much semantic reasoning should happen in preflight vs loop for temporal queries

These are implementation-shape questions, not architecture blockers.

## 14. Recommended Next Steps

The most practical next steps are:

1. finalize the shared contracts
   - `RetrievalScope`
   - temporal fact/event schema
   - current-view retrieval contract
2. write a concrete `PostgreSQL schema draft`
   - transcript refs
   - temporal fact/event log
   - current-state view
   - higher-layer memory tables
3. implement per-turn fact/event ingest
   - lightweight extraction only
   - append-only writes
4. implement provisional current-view updates
   - cheap and incremental
5. wire preflight and loop to use:
   - `current view`
   - `historical view`
   according to query semantics
6. implement Dreaming reconciliation
   - validity repair
   - current-view refresh
   - promotion to higher-layer memory
7. add evaluation cases for:
   - present-state queries
   - historical-state queries
   - change-over-time queries

## 15. One-Line Summary

The current system direction is:

**query-time stays light first and adaptive later; transcript remains truth; per-turn memory ingest writes append-only temporal facts/events; current-state memory becomes a projection rather than the only truth; and Dreaming becomes the background engine that reconciles history into stable long-term memory.**
