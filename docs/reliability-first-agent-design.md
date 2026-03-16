# Reliability-First Agent Design

Status: Draft  
Topic: Reliability-First Agents  
Scope: Introduce a lightweight reliability baseline that protects UX while keeping rapid capability iteration.

## 1. Background

Agent reliability matters, but over-engineering too early can slow product progress.

Current project priority is:

1. capability growth
2. latency and multimodal UX
3. fast iteration speed

This design uses a staged approach:

1. apply minimal high-leverage reliability controls now
2. defer heavy orchestration and complex frameworks until scaling signals appear

## 2. Goals

1. Keep runtime behavior predictable under common failures.
2. Prevent hangs, duplicate side effects, and silent failure loops.
3. Preserve product iteration speed.
4. Build a migration path toward stronger reliability later.

## 3. Non-Goals (Current Stage)

1. No workflow-engine-level orchestration in v1.
2. No full policy DSL for every failure mode in v1.
3. No strict five-nines style availability targets in v1.

## 4. Reliability Strategy: Thin Core, Expand Later

## 4.1 Baseline Now (Required)

1. Step timeout + total task timeout.
2. Retry only transient failures with bounded attempts.
3. Idempotency key for side-effect tool calls.
4. Stable error categories and reason codes.
5. Trace IDs with step-level logs for replay/debug.

## 4.2 Later (When Needed)

1. Circuit breakers per dependency/tool.
2. Advanced fallback orchestration graphs.
3. Durable checkpoint/resume across process restarts.
4. SLO-driven auto-tuning and reliability controllers.

## 5. Failure Taxonomy (Proposed)

Use deterministic categories to avoid ad-hoc handling:

1. `timeout`
2. `transient_tool_error`
3. `dependency_unavailable`
4. `rate_limited`
5. `validation_error`
6. `permission_denied`
7. `policy_blocked`
8. `unknown_internal_error`

Rules:

1. Retry only transient classes.
2. Never blindly retry validation/policy/permission failures.
3. Surface machine-readable reason codes to users and logs.

## 6. Retry and Timeout Policy

Retry defaults:

1. max attempts: 2 to 3 (configurable by tool class)
2. backoff: exponential with jitter
3. stop early if remaining task budget is insufficient

Timeout defaults:

1. per-step timeout for model/tool operations
2. overall task timeout to bound total runtime
3. timeout transitions to explicit `failed` or `paused` state with user-facing recovery options

## 7. Deterministic Fallback Design

Fallback chain should be explicit per tool/task type:

1. primary path (best quality)
2. secondary path (cheaper or simpler dependency)
3. safe textual fallback with partial results

Constraints:

1. fallback must not introduce unsafe side effects
2. fallback decision must be logged with reason code

## 8. Idempotency and Side-Effect Safety

For side-effect tools (`send`, `write`, `delete`, `post`):

1. require `idempotency_key`
2. guard duplicate execution on retries
3. persist action outcome with traceable action ID

If idempotency cannot be guaranteed:

1. require explicit user confirmation before retry

## 9. Runtime State and Recovery

Minimal shared state model:

1. `planned`
2. `running`
3. `waiting_input`
4. `completed`
5. `failed`
6. `cancelled`

On failure:

1. return partial progress summary
2. include suggested next action (`retry`, `fallback`, `cancel`)
3. preserve trace context for replay

## 10. Integration with Current Codebase

Primary integration points:

1. `nanobot/agent/loop.py`
   - timeout guards
   - retry router by failure class
   - deterministic fallback dispatch
2. `nanobot/agent/tools/registry.py`
   - tool metadata: retryable, timeout class, side-effect class
3. transport layer
   - consistent error envelopes and trace IDs

Proposed lightweight modules:

1. `nanobot/reliability/errors.py`
2. `nanobot/reliability/retry.py`
3. `nanobot/reliability/timeouts.py`
4. `nanobot/reliability/fallback.py`

## 11. Rollout Plan

## Phase 0: Observe

1. add error taxonomy and trace IDs
2. log retryable vs non-retryable outcomes

## Phase 1: Baseline Enforcement

1. enable timeouts
2. enable bounded retries for transient classes
3. enforce idempotency keys for side-effect tool calls

## Phase 2: UX-Safe Recovery

1. add deterministic fallback paths for top failure-prone tools
2. standardize partial-result responses with reason codes

## Phase 3: Hardening (Deferred)

1. add circuit breakers and dependency health scoring
2. add durable checkpoint/resume
3. add SLO-driven tuning if production scale requires

## 12. Metrics

Core reliability metrics:

1. task success rate
2. timeout rate
3. retry recovery rate
4. fallback usage rate
5. duplicate side-effect incident rate (target near zero)
6. mean time to recover from dependency outage

Guardrail metric:

1. capability/UX velocity should not regress from reliability overhead

## 13. Risks and Mitigations

1. Risk: Premature framework complexity.
   - Mitigation: keep only baseline controls in current phase.
2. Risk: Over-retries increase latency and cost.
   - Mitigation: bounded attempts + budget-aware retry stop.
3. Risk: Inconsistent failure behavior across tools.
   - Mitigation: centralized taxonomy and wrapper policies.
4. Risk: Hidden duplicate side effects.
   - Mitigation: mandatory idempotency for side-effect actions.

## 14. Initial Recommendation

1. Adopt baseline-now controls only.
2. Keep focus on capability, latency, and multimodal UX.
3. Reassess hardening after clear scaling signals (more users, more tools, repeated incidents).
