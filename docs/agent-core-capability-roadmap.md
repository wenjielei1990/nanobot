# Agent Core Capability Roadmap

Status: Draft  
Date: 2026-04-04  
Purpose: Update the next-phase roadmap for nanobot after core persistence/debug plumbing is in place, with concrete capability priorities informed by Claude Code borrowing notes.

## 1. Why a roadmap update now

Recent work has materially changed the base layer:

1. `TranscriptStore` is now the durable source of truth for chat history.
2. `SessionStore` has been narrowed toward active checkpoint / working-set semantics.
3. trace persistence, recent trace listing, and debug UI are now good enough for day-to-day local diagnosis.
4. Web UI can recover chats and delete session artifacts, so local operator experience is no longer the primary blocker.

This changes the bottleneck.

The next major gains are no longer in:

1. basic persistence
2. basic debug plumbing
3. basic local UI affordances

The next major gains are in:

1. long-chat context quality
2. memory retrieval quality
3. runtime routing and cost-aware execution
4. multi-step task competence

## 2. Core judgment

Claude Code is most useful here not as a blueprint to copy, but as a source of runtime design principles.

The most important borrowings are:

1. query-time context governance should be a first-class runtime subsystem
2. compact / token cleanup and long-term memory promotion are different problems
3. usage / budget / routing should become official runtime capabilities, not side metadata
4. capability growth should happen around stable subsystems, not by turning `AgentLoop` back into a giant class

The most important thing **not** to borrow is:

1. a fat monolithic `QueryEngine`
2. a full Claude-Code-style compact stack all at once
3. a premature rewrite of current `runner/loop` layering

So the roadmap below keeps nanobot's current modular direction:

1. `AgentRunner` remains the outer runtime shell
2. `AgentLoop` remains the turn-level cognitive loop
3. new capability work should primarily deepen:
   - `QueryPreflightPipeline`
   - memory planning / memory backend behavior
   - runtime accounting and routing
   - workflow state handling

## 3. What matters most for capability

If the goal is "make the agent actually better," the strongest levers are:

### 3.1 Memory and context quality

This is the highest-leverage area.

The main problem is not "nanobot stores too little."  
The main problem is "query-time context selection is still too shallow."

Symptoms this roadmap should target:

1. long chats get noisier over time
2. tool outputs can crowd out high-signal context
3. retrieval scope is still too coarse
4. older same-session knowledge is not shaped aggressively enough at query time

### 3.2 Runtime routing and budget-awareness

The current runtime is still basically a single reasoning path.

That means:

1. simple tasks pay too much latency/cost
2. complex tasks do not yet get a more explicit "slow / careful" path
3. future cost policy is blocked by weak accounting

### 3.3 Workflow / long-task competence

nanobot already has a decent single-turn foundation, but long-task ability is still comparatively thin.

Important gaps:

1. task state is not explicit enough
2. multi-step progress is still fragile
3. recovery from tool failure is still mostly local rather than workflow-aware

## 4. Recommended priority order

## Phase 1: Query-Time Context Governance

Priority: P0  
Goal: Improve answer quality and long-chat stability before adding more ambitious autonomy.

This phase is the most important immediate capability upgrade.

### Scope

1. tool-result budget stage in `QueryPreflightPipeline`
2. section-level context accounting
3. assembled-context size estimation before provider call
4. lightweight compact hints in preflight
5. better memory retrieval planning than today's cue-only baseline

### Why this comes first

1. It directly affects almost every turn.
2. It improves both quality and cost.
3. It uses the architecture that is already in place instead of fighting it.
4. It is the cleanest way to borrow from Claude Code's "query preflight as subsystem" idea.

### Concrete work items

1. Extend `QueryPreflightPipeline` to produce richer metadata:
   - history count
   - estimated chars / token-ish sizes by section
   - external memory count
   - tool-result count and truncation decisions
2. Add a `tool result budget` stage:
   - identify large, older, low-value tool outputs
   - truncate or elide them conservatively
   - record the decision in trace metadata
3. Add a `context accounting` stage:
   - system section
   - history section
   - memory section
   - current user section
4. Upgrade the memory planner:
   - from simple cue matching
   - toward query-shaping plus retrieval-scope decisions

### Borrowing from Claude Code

Borrow:

1. preflight is a formal stage
2. cheap governance before expensive compaction
3. tool-result cleanup is different from semantic memory

Do not borrow yet:

1. full autocompact pipeline
2. heavy reactive compaction
3. server-side cache-edit microcompact

### Exit criteria

1. large tool-heavy chats show lower context bloat
2. traces clearly show context size by section
3. retrieval planning is meaningfully more selective than the current heuristic planner
4. no major regression in tool correctness

## Phase 2: Memory Quality System

Priority: P0  
Goal: Make memory retrieval meaningfully better, not just bigger.

This phase overlaps with Phase 1 conceptually, but it is a separate capability focus.

### Scope

1. strengthen per-turn memory ingest
2. improve retrieval ranking and scope selection
3. make L2/L3 semantics more explicit in practice
4. start treating memory as a quality system instead of a storage dump

### Concrete work items

1. improve `MemoryQueryPlanner` output shape:
   - query intent
   - scope selection
   - top-k policy
   - optional subqueries
2. enrich memory item metadata:
   - importance
   - confidence
   - recency
   - source turn / trace links
3. improve backend retrieval ranking:
   - semantic match
   - lexical overlap
   - recency
   - confidence / quality state
4. keep exact L1 and external memory clearly separated in assembly

### Borrowing from Claude Code

Borrow:

1. memory should not be the only answer to context pressure
2. session-level context shaping and long-term memory promotion should stay conceptually distinct

Do not borrow:

1. a giant unified "memory + compact + runtime state" object

### Exit criteria

1. long-horizon recall gets noticeably better on eval prompts
2. irrelevant memory injections decrease
3. memory retrieval decisions are traceable and explainable in debug traces

## Phase 3: Usage, Budget, and Dual-Thinking Routing

Priority: P1  
Goal: Turn cost/latency tradeoffs into an explicit runtime capability.

This phase is the right next step once context shaping is no longer blind.

### Scope

1. per-turn usage accounting
2. per-session cumulative usage
3. model breakdown
4. routing in shadow mode
5. conservative fast/slow execution policy

### Why after Phases 1-2

1. Routing without context governance is risky.
2. Budget policy without accounting is fake.
3. Fast/slow decisions need traceable signals from preflight and usage.

### Concrete work items

1. start a runtime usage ledger:
   - model usage
   - tool usage
   - session accumulation
2. add routing metadata to turns:
   - `decision_path`
   - `decision_reason`
   - escalation count
3. implement shadow routing first
4. only then enable conservative fast path for low-risk turns

### Borrowing from Claude Code

Borrow:

1. usage and cost are runtime concerns, not optional logging
2. routing should sit around the loop, not inside random helpers

Do not borrow:

1. complex planner trees too early
2. broad autonomy escalation before eval and accounting exist

### Exit criteria

1. shadow routing produces interpretable route decisions
2. usage is visible per turn and per session
3. conservative fast path can be turned on for low-risk tasks without quality collapse

## Phase 4: Workflow and Long-Task Competence

Priority: P1  
Goal: Improve "can it finish the task?" rather than only "can it answer one turn?"

### Scope

1. explicit workflow state tracking
2. better tool failure recovery semantics
3. checkpointable multi-step tasks
4. more stable progress and resumability

### Concrete work items

1. define a lightweight task/workflow state model
2. track active plan / open subgoals separately from raw chat history
3. improve retry / fallback policy by failure type
4. make interruption / resume semantics more predictable

### Why this is not Phase 1

1. It depends on stronger context and memory quality.
2. It benefits from usage/budget tracking.
3. It is higher leverage after the runtime becomes more self-aware.

## 5. Capability work explicitly deprioritized for now

These are still valuable, but should not lead the roadmap.

1. more debug UI polish
2. full trace HTTP fallback and other observability niceties
3. full Claude-Code-style multi-layer compact engine
4. large memory backend rewrite before query-time governance matures
5. aggressive multi-agent orchestration

The reason is simple:

1. these can all help
2. but they do not move core answer quality and task completion as directly as the top roadmap items

## 6. Recommended implementation sequence

If executed pragmatically, the sequence should be:

1. Query Preflight Phase 2
   - tool-result budgeting
   - context accounting
   - lightweight compact hints
2. Memory quality uplift
   - better planner
   - better ranking
   - stronger per-turn ingest semantics
3. Usage ledger
   - per-turn
   - per-session
4. Dual-thinking routing
   - shadow only
   - conservative enablement
5. Workflow competence
   - explicit task state
   - stronger recovery rules

## 7. Success metrics

The roadmap should be judged by capability outcomes, not by architectural elegance alone.

Recommended evaluation axes:

1. long-chat answer quality
2. memory recall precision
3. context budget stability under tool-heavy chats
4. task completion rate for multi-step tasks
5. latency / cost for low-risk turns
6. failure recovery quality

## 8. One-sentence summary

Now that nanobot's persistence and debug foundations are strong enough, the roadmap should pivot from infrastructure toward **query-time context governance, memory quality, runtime routing, and workflow competence**—borrowing Claude Code's subsystem thinking without copying its monolithic or fully mature runtime stack.
