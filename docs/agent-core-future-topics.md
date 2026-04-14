# Agent Core Future Topics

Status: Draft  
Purpose: Summarize popular and hard problems in agent core development, with practical explanations for roadmap planning.

## 1. Reliability-First Agents

What it means:

1. Agents should behave predictably under retries, timeouts, tool failures, and partial system outages.

Why it matters:

1. Real users tolerate occasional “not smart enough” better than unstable behavior.
2. Reliability is the foundation for trust and production adoption.

Typical features:

1. retry policies by tool type
2. deterministic fallback responses
3. timeout budgets per step
4. clear error categories and recovery paths

Design linkage:

1. Covered in detail in `docs/reliability-first-agent-design.md` with a staged approach: lightweight baseline now, deeper hardening later.

## 2. Cost-Aware Orchestration

What it means:

1. Agent planning and execution should explicitly account for token/tool/runtime cost.

Why it matters:

1. Cost explosion is a common failure mode in agent systems.
2. Unbounded loops or deep reasoning chains can silently burn budget.

Typical features:

1. budget meter during execution
2. budget warnings and stop/confirm thresholds
3. route-to-cheaper-model policies for low-risk tasks
4. cost audit logs by turn and by tool

Design linkage:

1. Covered in detail in `docs/trust-safety-and-budget-design.md` (budget dimensions, runtime meter, confirmation UX, and policy model).

## 3. Memory Quality Over Memory Size

What it means:

1. Better retrieval and ranking matters more than storing a huge amount of data.

Why it matters:

1. Large memory stores without ranking increase noise and degrade answers.
2. Context windows are limited; only relevant memory should be injected.

Typical features:

1. hybrid retrieval (semantic + keyword)
2. metadata-aware ranking (recency, confidence, importance)
3. memory conflict resolution (supersede/deprecate)
4. memory quality evaluation (not only retrieval count)

Design linkage:

1. Covered in detail in `docs/memory/memory-system-design.md` (principle, quality controls, schema fields, and evaluation metrics).

## 4. Structured Contracts Everywhere

What it means:

1. Use explicit schemas between planner, tools, transports, and sub-agents.

Why it matters:

1. Unstructured text handoffs create brittle behavior and hidden failures.
2. Contracts improve debuggability, testability, and cross-team development.

Typical features:

1. typed envelopes for input/output
2. strict validation at boundaries
3. versioned protocol compatibility rules
4. deterministic error codes

## 5. Human-in-the-Loop Control

What it means:

1. Give users explicit controls for risky and expensive decisions.

Why it matters:

1. Full autonomy is attractive but risky for practical products.
2. User approvals reduce safety and cost incidents.

Typical features:

1. confirm-before-side-effect actions
2. pause/resume/cancel long-running tasks
3. budget overrun approvals
4. reversible actions where possible

Design linkage:

1. Covered in detail in `docs/human-in-the-loop-control-design.md` (approval policy, execution state machine, budget checkpoints, and rollback patterns).

## 6. Observability and Replay Debugging

What it means:

1. Every important decision and step should be traceable and replayable.

Why it matters:

1. Without traces, agent bugs are expensive to diagnose.
2. Replay is critical for regression testing and incident response.

Typical features:

1. end-to-end trace IDs
2. step-level logs (model/tool/policy decisions)
3. replay tool for historical sessions
4. diff reports across model/prompt/policy versions

## 7. Long-Horizon Autonomy (Hard Problem)

What it means:

1. Agent handles goals spanning hours/days without losing intent.

Why it is hard:

1. goals drift over time
2. environment and constraints change
3. small planning mistakes compound

Current direction:

1. checkpointed plans
2. periodic re-planning with constraints
3. explicit progress models and stop criteria

## 8. Uncertainty Calibration (Hard Problem)

What it means:

1. Agent should know when it is uncertain and ask for clarification early.

Why it is hard:

1. model confidence signals are often weak or miscalibrated.
2. uncertainty varies by domain and tool context.

Current direction:

1. uncertainty heuristics + verifier models
2. ask-user thresholds for ambiguous cases
3. eval sets focused on ambiguity handling

## 9. Safe Self-Evolution (Hard Problem)

What it means:

1. Agent improves itself over time without damaging core safety or behavior.

Why it is hard:

1. learning from noisy feedback can create drift.
2. hidden self-modifications can erode trust.

Current direction:

1. suggest-first pipelines
2. bounded auto-apply only on low-risk targets
3. full audit + rollback for every change

Design linkage:

1. Covered in `docs/memory/self-evolution-design.md`, including short-term vs long-term signal isolation and multi-day evidence gating for identity changes.

## 10. Prompt-Injection Robustness (Hard Problem)

What it means:

1. Agent should resist malicious instructions embedded in user/tool/web content.

Why it is hard:

1. attacks can be indirect via retrieved content.
2. language-based attacks evolve quickly.

Current direction:

1. untrusted-content isolation
2. policy gates before tool actions
3. red-team evaluation suites

## 11. Reproducibility and Determinism

What it means:

1. Similar inputs should produce meaningfully consistent outputs for critical workflows.

Why it matters:

1. non-deterministic behavior hurts debugging and enterprise adoption.

Typical features:

1. deterministic mode for critical tasks
2. controlled randomness and fixed config snapshots
3. replay against frozen dependencies

## 12. Interruptibility and Real-Time Control

What it means:

1. Users can interrupt and redirect a running task safely.

Why it matters:

1. real users change their mind mid-task.
2. interruption support improves UX and cost control.

Typical features:

1. stop/pause/resume primitives
2. idempotent tool execution
3. partial-result checkpointing

## 13. Local-First + Cloud-Hybrid Architecture

What it means:

1. Use local capabilities when possible and cloud capabilities when needed.

Why it matters:

1. balances privacy, latency, and quality.
2. supports offline and constrained environments.

Typical features:

1. local model path for simple tasks
2. cloud escalation for complex/high-risk tasks
3. policy-based routing by task and environment

## 14. Evaluation as a Product Capability

What it means:

1. Evaluation should be continuous and integrated, not occasional.

Why it matters:

1. agents evolve rapidly; regression risk is high.
2. safety and cost controls need ongoing verification.

Typical features:

1. CI smoke eval + nightly full eval
2. replay benchmarks from real sessions
3. release gates for safety and budget metrics

## 15. Suggested Priority for This Project

Near-term (high impact, lower risk):

1. reliability-first execution hardening
2. trust/safety + budget governance
3. observability + replay debugger
4. memory quality improvements

Mid-term:

1. dual-thinking routing
2. voice-native pipeline
3. controlled coordinator + specialist sub-agents

Long-term hard research:

1. safe self-evolution
2. robust long-horizon autonomy
3. stronger uncertainty calibration
