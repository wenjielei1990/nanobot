# Session Checkpoint Batch Flush Design

Status: Draft
Date: 2026-04-04

## Problem

Every completed turn triggers a full rewrite of the session checkpoint file
(`session_store.save(session)` in `TurnPersistencePipeline.persist_completed_turn`).

Since transcript is already the durable source of truth and session checkpoint
only serves as a warm-resume cache, this per-turn rewrite is unnecessary write
amplification on the hot path.

## Context

Current write ordering per turn:

1. Transcript append (durable, append-only)
2. Session in-memory update (`persist_turn_messages`)
3. Session checkpoint rewrite (`save`) — **this is the target**

If the process crashes before step 3, `SessionRecoveryLoader` rebuilds the
session from transcript on next startup. No conversation history is lost.

The checkpoint file is already bounded to 500 messages (~100-500KB), so each
individual write is cheap. The issue is frequency, not size.

## Approach Comparison

### Option A: Debounce Flush Coordinator

Introduce a `SessionCheckpointFlushCoordinator` that:
- Tracks dirty sessions with generation counters
- Spawns per-session `asyncio.Task` with configurable delay (e.g. 5s)
- Merges rapid successive turns into a single flush
- Coordinates with runner's per-session lock for safe writes
- Handles retry with exponential backoff on failure

Pros:
- Time-based merging is optimal for bursty traffic patterns
- Decoupled from turn cadence

Cons:
- ~150-200 lines of new async coordination code
- Introduces background tasks with lifecycle/cancellation concerns
- Cross-layer lock coordination (coordinator ↔ runner session lock)
- Session object reference may be mutated between mark_dirty and flush
- Harder to test (time-dependent, async tasks)
- Complexity disproportionate to the problem size

### Option B: Turn Counter Batching (recommended)

Add a counter to `TurnPersistencePipeline`: save every N turns instead of
every turn.

Pros:
- ~15 lines of change, zero new files
- No async tasks, no lock coordination, no new component
- Same crash safety as Option A (transcript is truth)
- Trivially testable
- Write reduction proportional to interval (interval=3 → 67% fewer writes)

Cons:
- Fixed interval, not adaptive to traffic shape
- Slightly less optimal than time-based merging under sustained bursts

For the current scale (local JSONL, single process, bounded 500-message
checkpoint), Option B provides the same practical benefit at a fraction of
the complexity.

## Recommended: Option B

### Design

`TurnPersistencePipeline` gains two new attributes:

- `checkpoint_save_interval: int` — save every N turns (default 3)
- `_turns_since_save: dict[str, int]` — per-session counter

Turn-end behavior changes from:

```
transcript append → session memory update → save(session)
```

to:

```
transcript append → session memory update → increment counter
                                           → if counter >= interval: save + reset counter
```

All other save paths remain immediate:
- `SessionRecoveryLoader.maybe_recover` — cold path, at most once per session per startup
- `apply_consolidation_result` — infrequent, semantically sensitive
- `reset` / `/new` — explicit user action

### Shutdown

`AgentRunner.close()` calls `TurnPersistencePipeline.flush_pending_checkpoints()`
to save all sessions with pending (unsaved) turns before exit.

### Crash Behavior

Identical to current architecture:
1. Checkpoint may be 1-2 turns behind transcript
2. On restart, `SessionRecoveryLoader` reconciles from transcript
3. No conversation data is lost

### Observability

Log at debug level when checkpoint save is deferred:
```
checkpoint_deferred(session_key=..., turns_pending=N)
checkpoint_flushed(session_key=..., turns_batched=N)
```

## Implementation Plan

### Step 1: Add batching to TurnPersistencePipeline

File: `nanobot/agent/turn_persistence.py`

- Add `checkpoint_save_interval` param to `__init__` (default 3)
- Add `_turns_since_save: dict[str, int]` instance state
- In `persist_completed_turn`: replace unconditional `save()` with
  counter check
- Add `flush_pending_checkpoints(session_store)` method for shutdown

### Step 2: Wire shutdown flush in AgentRunner

File: `nanobot/agent/runner.py`

- In `close()`, call `self._loop.turn_persistence_pipeline.flush_pending_checkpoints(...)`
  after cancelling active tasks and before final cleanup

### Step 3: Tests

File: `tests/test_checkpoint_batch_flush.py`

- Multiple turns within interval produce zero save calls
- Reaching interval triggers exactly one save
- Different session keys have independent counters
- `flush_pending_checkpoints` saves all dirty sessions
- Counter resets after save

### Step 4: Config (optional)

If needed, expose `checkpoint_save_interval` through agent config so it can
be tuned per deployment. Default of 3 is a reasonable starting point.

## Future Considerations

If traffic patterns later demand time-based merging (e.g. sustained high-
frequency turns where even interval=10 is too many writes), the natural
next step is append-only delta writes (change the file format) rather than
adding a debounce coordinator on top of full-file rewrites.
