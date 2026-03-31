# Cron Session Lock And Execution Modes

## Goal

Record the current runtime behavior for cron-triggered agent execution and the
trade-offs around session locking, scheduling precision, and state consistency.

This document exists so future design discussions do not have to reconstruct:

1. why cron currently goes through `process_direct()`
2. why cron can still be serialized behind an existing session lock
3. when that behavior is desirable
4. when a future isolated execution mode may be needed


## Current Behavior

Today cron-triggered work is executed through `AgentRunner.process_direct(...)`.

In the current server path:

1. cron fires a job callback
2. the callback calls `runner.process_direct(...)`
3. `process_direct(...)` constructs an `InboundMessage`
4. the message is executed under the same per-session lock model used by normal dispatch

This means cron is **not** treated as a completely separate execution lane.

Instead, it participates in the same session-level serialization model as
normal user messages for the same `session_key`.


## Why This Is Reasonable

The current model optimizes for **session consistency**.

If a cron-triggered task shares a session with foreground user work, then
serializing them under the same lock prevents:

- concurrent writes into the same session history
- overlapping session resets and consolidation
- duplicated or interleaved tool side effects
- prompt construction from partially-updated session state

For tasks that are conceptually part of the same conversation or same
assistant thread, this is usually the correct trade-off.


## The Trade-Off

Per-session locking also means cron is **not hard-real-time**.

If a cron job shares a `session_key` with an already-running task, the cron job
must wait for that task to release the session lock.

So the practical guarantee is:

- “run as soon as the session is available”

not:

- “run at the exact scheduled time regardless of in-flight work”

This is an intentional trade-off:

- stronger state consistency
- weaker timing precision


## Important Distinction

The key design question is not simply:

- “should cron use `process_direct()`?”

The more important question is:

- “should this cron task be serialized with a particular session at all?”

Different cron jobs have different semantics.


## Two Useful Cron Categories

### 1. Session-Bound Cron

These jobs are conceptually part of a specific session or assistant thread.

Examples:

- reminders delivered into an existing chat thread
- follow-up work that should see the same session history
- session-specific memory maintenance
- user-visible scheduled tasks tied to a conversation

For these jobs, using the same session lock is desirable.

The cost of slight scheduling delay is usually acceptable because preserving
session coherence matters more.


### 2. Session-Independent Cron

These jobs are background tasks that do not semantically belong to the active
foreground session.

Examples:

- periodic global memory re-indexing
- external data fetch / sync
- housekeeping work
- offline analysis
- any task where timing precision matters more than session continuity

For these jobs, sharing a foreground session lock is often the wrong model.


## Recommendation

The recommended long-term direction is **not** to remove per-session locking.

Instead, introduce explicit execution modes for cron jobs.

### Proposed modes

#### `serialized`

Meaning:

- execute under the normal per-session lock
- share the session key / session state model
- preserve full ordering with user turns

Use for:

- session-bound cron work

#### `isolated`

Meaning:

- execute outside the foreground session lock
- use an isolated session key or isolated execution context
- do not block on unrelated foreground work

Use for:

- background tasks
- precision-sensitive automation
- tasks that do not require strict session continuity


## Why This Is Better Than Simply Removing The Lock

Removing the session lock entirely for cron would weaken important guarantees:

- no ordering between user and cron writes
- increased risk of concurrent session mutation
- harder reasoning about reset / consolidation / tool execution

By introducing explicit execution modes, the runtime can preserve safety for
session-bound tasks while still allowing isolated execution where appropriate.


## Current Recommendation For The Repo

Short-term:

1. keep cron on the current `process_direct()` path
2. keep per-session locking as the default
3. document clearly that cron is session-consistent, not hard-real-time

Medium-term:

1. add a job-level execution mode
2. default to `serialized`
3. allow `isolated` for tasks that do not need session continuity


## Summary

Current behavior:

- cron uses `process_direct()`
- `process_direct()` participates in per-session locking
- cron may wait behind existing work for the same session

Design interpretation:

- this is correct for session-bound automation
- this is limiting for precision-sensitive background jobs

Recommended evolution:

- keep the current serialized default
- add an explicit isolated mode later instead of weakening session locking globally
