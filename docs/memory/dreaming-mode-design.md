# Dreaming Mode Design

Status: Draft  
Topic: Dreaming Mode / Background Reflection  
Scope: Use low-activity time to run background maintenance, reflection, and safe adaptation work outside the hot user-response path.

## 1. Background

The idea of "dreaming mode" is to give the agent a sleep-like maintenance window.

This does not mean literally simulating human sleep.

It means using idle time, such as late night or long inactivity windows, to do work that is valuable but should not block normal turns:

1. consolidate and clean up memory
2. reflect on important events and patterns
3. decay short-term noise
4. prepare safe proposals for future improvement

The human analogy is useful at a high level:

1. some memories are consolidated
2. some details are replayed and reorganized
3. some emotional/context signals fade
4. the system becomes a bit more stable for the next day

But this should remain an engineering design, not an anthropomorphic feature.

## 2. Core Idea

`Dreaming Mode` should be treated as a background maintenance framework, not a single feature.

It is best understood as an umbrella over several existing or planned subsystems:

1. memory consolidation
2. episodic reflection
3. short-term state repair / decay
4. self-evolution proposals

In that sense:

1. `Self-Evolution` is one sub-pipeline inside `Dreaming Mode`
2. `Dreaming Mode` is the larger orchestration layer

## 3. Goals

1. Improve memory quality without slowing normal turns.
2. Turn raw daily interaction history into more useful structured signals.
3. Keep short-term emotion/context signals separate from long-term identity.
4. Create safe, auditable improvement proposals rather than silent drift.
5. Reuse low-activity windows for maintenance work that is too expensive for the hot path.

## 4. Non-Goals

1. No hidden self-rewrite of core safety policy.
2. No uncontrolled code modification of the runtime in v1.
3. No requirement to exactly mimic biological sleep.
4. No assumption that every night must produce visible changes.
5. No replacement of query-time context governance.

## 5. Relationship To Existing Designs

`Dreaming Mode` should sit above several existing designs rather than replace them.

### 5.1 Query-time systems stay separate

Query-time systems still decide what happens during an active user turn:

1. what context enters the prompt
2. whether reference lookup is needed
3. whether fast or slow reasoning is needed

`Dreaming Mode` is not a hot-path planner.

It is a post-turn / off-turn maintenance layer.

### 5.2 Memory ingest and consolidation remain valid

Per-turn ingest and periodic consolidation still keep their current responsibilities:

1. per-turn ingest
   - memory observes new turns continuously
2. consolidation
   - summarize, compress, archive, promote

`Dreaming Mode` can orchestrate or schedule these more intelligently, but it does not replace their contracts.

### 5.3 Self-evolution becomes one sub-pipeline

The current [Self-Evolution Design](./self-evolution-design.md) can be treated as a focused child design of `Dreaming Mode`.

That document answers:

1. what kinds of agent changes are safe
2. how proposals are validated
3. how updates are audited and rolled back

This document answers a broader question:

1. what should the agent do during low-activity "sleep" windows overall

## 6. Proposed Nightly Pipeline

Run during a low-activity window, for example local 2:00-4:00 AM, or whenever the system detects a safe idle interval.

### 6.1 Collect

Gather the day's materials:

1. session transcripts
2. user corrections
3. explicit feedback
4. memory consolidation artifacts
5. traces and failure signals
6. unresolved tasks or repeated friction patterns

### 6.2 Repair and cleanup

Perform low-risk background maintenance:

1. finish delayed memory maintenance work
2. check for failed or partial summarization/indexing tasks
3. detect contradictory or stale short-term state
4. prepare a maintenance report

### 6.3 Memory consolidation and promotion

Promote useful information upward while reducing noise:

1. compress old exact session material
2. update abstract memory
3. preserve important internal exact facts as episodic candidates
4. mark items that should decay or be dropped

### 6.4 Episodic reflection

Extract important concrete events from the day.

Examples:

1. commitments the user made
2. decisions reached in a session
3. recurring unresolved issues
4. notable internal exact facts worth preserving

This is different from abstract memory:

1. abstract memory captures stable meaning
2. episodic reflection captures important concrete happenings

### 6.5 Emotional/context reflection

The system may also derive short-term mood or friction signals, but these should be handled conservatively.

Recommended rule:

1. inferred emotion should update short-term state
2. inferred emotion should not directly rewrite long-term identity

Examples of valid outputs:

1. "user seems frustrated with repeated clarification today"
2. "task fatigue increased late in the session"

These are useful for short-term adaptation, but should decay quickly.

### 6.6 Self-evolution proposals

Only after the above steps should the system generate evolution proposals.

These proposals should follow the rules in [Self-Evolution Design](./self-evolution-design.md):

1. suggest-only by default
2. bounded targets only
3. explicit audit trail
4. stronger evidence requirements for long-term updates

### 6.7 Stage outputs

The nightly pipeline may produce several outputs:

1. daily reflection report
2. memory maintenance report
3. episodic candidate set
4. short-term state updates
5. self-evolution proposals

Not every run needs to produce every output.

## 7. Execution Model

`Dreaming Mode` should use existing scheduling infrastructure.

Recommended direction:

1. use cron or equivalent low-activity scheduling
2. prefer isolated/background execution mode by default
3. avoid sharing active foreground session locks unless the task is explicitly session-bound

This matters because most dreaming tasks are:

1. background
2. maintenance-oriented
3. not user-visible in real time

So they should usually behave more like session-independent cron work than like a foreground message.

## 8. Safety Model

V1 should be intentionally conservative.

### 8.1 Default mode

Start with `observe / suggest-only`.

That means:

1. generate reports and proposals
2. do not silently apply high-impact changes
3. keep rollback and audit data for everything that would affect durable behavior

### 8.2 What can safely happen in v1

1. memory maintenance
2. daily reflection reports
3. short-term state cleanup
4. proposals for style/playbook updates

### 8.3 What should not auto-happen in v1

1. core safety policy changes
2. permission or sandbox changes
3. hidden personality rewrites
4. irreversible runtime changes without review

## 9. Human Analogy

At a high level, human sleep does several things relevant to this design:

1. memory consolidation
2. selective replay
3. emotional recalibration
4. forgetting / decay of less useful noise

That analogy is helpful because it suggests a healthy split:

1. do not keep every detail equally active
2. do not turn every strong emotion into long-term identity
3. use off-hours to turn raw experience into better future behavior

But the system should not overfit the analogy.

For nanobot, the important question is practical:

**What valuable maintenance work should happen outside the hot path, and how do we keep it safe?**

## 10. Initial Recommendation

Start with a narrow V1:

1. nightly or low-activity cron job
2. isolated execution mode
3. generate a daily reflection report
4. run memory maintenance and episodic extraction
5. stage self-evolution proposals without auto-apply

This gives nanobot a useful "sleep cycle" without requiring risky autonomous change.
