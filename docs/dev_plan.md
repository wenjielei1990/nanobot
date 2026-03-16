# Nanobot-Brain

## Motivation
Create a new repo (initially sourced from the Nanobot repo) and split:

1. Frontend integrations (channels/chat apps)
2. Backend core (the "brain")

Communication between frontend and backend can use WebSocket or gRPC with a predefined contract (schema/proto).

In the backend repo, we should keep only:

1. WebSocket interface
2. CLI mode

All external app integrations should be moved to a separate repo.

Advantages:

1. The backend can focus on agent-core development, which should be the primary priority.
2. Frontend integration is comparatively simpler and can be delegated to another group/team.

Questions:

1. How do we keep communication contracts in sync across frontend and backend?
2. How do we keep deployment simple after splitting repos?

Reason for splitting:

1. Better focus on the agent core (the "brain").

## Features / Proposals

### Better Memory System

Current Nanobot memory is simple:

1. `MEMORY.md`
2. `HISTORY.md`
3. Append-only updates

Question:

1. Can we provide a quick summary of how memory currently works end-to-end in this repo?

Proposed direction:

1. Use database + Retrieval-Augmented Generation (RAG)
2. Store richer memory data in the database
3. Use vector retrieval to construct context

Expected benefit:

1. Better scalability and retrieval quality
2. Memory growth will not blow up the context window

Goal:

1. Build an external/reusable memory system.

### Dual-Thinking Mode

Inspired by dual-process theory:

1. Fast thinking: automatic, intuitive, low-latency
2. Slow thinking: deliberate, logical, more expensive

Proposed design:

1. Use a local/smaller model for fast mode
2. Use an external/larger model for slow mode

Fast-mode examples:

1. "Tell me the weather today"
2. "Set an alarm at 3 PM"
3. "Play music" / "Turn off the living room light"

These are routine, low-context tasks (Siri-like requests).

Expected benefit:

1. Lower token cost (more local routing)
2. Lower latency for simple tasks

Question:

1. What is the percentage of simple vs complex tasks in daily personal-agent usage?
2. How should we estimate this distribution in practice?

### Voice Native

Voice often has higher information bandwidth than typing (especially for some user groups).

Proposed direction:

1. Native voice support
2. Low-latency pipeline
3. Voice input first, voice output second

Interaction goal:

1. Streaming reasoning while the user is speaking (human-like turn-taking)

Priority:

1. Build proof-of-concept first; optimize token cost later.

### Trust and Safety

The agent should be trustworthy and safe.

Requirements:

1. Avoid unintended personal data leakage
2. Resist prompt injection and related attacks
3. Combine:
   - LLM-based safety judgment
   - rule-based safeguards

Additional concern: cost explosion

1. Some queries can trigger unexpectedly high cost.
2. We should add runtime budget measurement.
3. One idea: use an LLM judge to assign budget level to tasks.
4. If execution exceeds budget, stop and ask the user whether to continue.

### Agent Swarm or Agent Group

Open question:

1. What is the likely future architecture?
   - one super-capable single agent
   - or one top-level coordinator with specialist sub-agents

I see pros/cons in both approaches.

Questions:

1. Which direction has stronger long-term potential?
2. If no clear decision now, can we list concrete pros/cons and decision criteria?

Note:

1. This is an open-ended topic; if there is community consensus, I want to know it.

### Self-Evolution

The agent should not be static.

Proposed direction:

1. Agent improves over time from user interactions and feedback
2. A simple starting point is a nightly cron job (for example, 2:00-4:00 AM)
3. Analyze that day’s interactions
4. Propose or apply updates to markdown guidance files (for example, `SOUL.md` or related files)

Question:

1. What should be safe for auto-update, and what should always require review?

### Eval System

Current gap:

1. The agent lacks a robust evaluation system.

Goal:

1. Build a proper benchmark/eval pipeline for capability and performance,
   similar in rigor to LLM/foundation-model evaluation.

Questions:

1. Is there a standard benchmark for agents?
2. Since each agent differs by product and tooling, what is a practical evaluation approach?

## Discussion

Questions:

1. What other high-impact directions/hot topics for agent core should we consider?
2. Are there topics/features popular in the Claw community that I may have missed?
3. What long-term hard problems should we track early, even if we cannot solve them now?
