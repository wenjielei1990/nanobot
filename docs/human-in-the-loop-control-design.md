# Human-in-the-Loop Control Design

Status: Draft  
Topic: Human-in-the-Loop Control  
Scope: Give users explicit control over risky, expensive, and long-running agent actions.

## 1. Background

As agent autonomy grows, practical product safety depends on user control points:

1. Side-effect actions can be useful but risky.
2. Long-running tasks need pause/resume/cancel control.
3. Cost can overrun without clear checkpoints and approval.
4. Users need predictable behavior and clear authority boundaries.

## 2. Goals

1. Require explicit user confirmation for high-risk or high-cost decisions.
2. Support pause/resume/cancel for long-running tasks.
3. Preserve safe progress via deterministic state transitions.
4. Provide reversible action patterns where feasible.
5. Keep behavior transport-agnostic (CLI and WebSocket).

## 3. Non-Goals

1. No full workflow engine replacement in v1.
2. No guarantee that every external action is perfectly reversible.
3. No fully automatic risk classification without deterministic policy checks.

## 4. Design Principles

1. Human authority over high-impact outcomes.
2. Deterministic policy first, model judgment second.
3. Preview before commit for side effects where possible.
4. Idempotent execution and traceable decisions.
5. Same control semantics across all clients.

## 5. Architecture Overview

Core components:

1. `ActionEnvelope` contract for every planned step.
2. `PolicyGate` that outputs `allow|confirm|block`.
3. `ExecutionStateMachine` controlling lifecycle.
4. `ApprovalManager` for user decisions and timeouts.
5. `BudgetMeter` integration for cost checkpoints.
6. `RollbackManager` for reversible actions.
7. `AuditLog` for replay and incident analysis.

Execution flow:

1. Planner emits `ActionEnvelope`.
2. Policy gate evaluates risk/cost/scope.
3. If `confirm`, task enters `waiting_approval`.
4. User responds with approve/deny/modify.
5. Executor runs approved action with idempotency key.
6. Results and policy decisions are logged with reason codes.

## 6. Action Contract (Proposed)

Each executable step should include:

1. `action_id`
2. `action_type`
3. `description`
4. `side_effect` (`none|low|high`)
5. `risk_level` (`low|medium|high`)
6. `estimated_cost` (token, tool, time estimate)
7. `reversible` (`true|false`)
8. `rollback_plan` (optional structured data)
9. `requires_approval` (`true|false`)
10. `scope` (files/network/domains/resources touched)
11. `idempotency_key`

Notes:

1. `requires_approval` is computed by policy, not trusted from planner text alone.
2. `scope` must be explicit so users can approve with clarity.

## 7. Policy and Approval Model

## 7.1 Policy Decision Output

Standard decision schema:

1. `action`: `allow|confirm|block|redact`
2. `reason_code`: stable machine-readable reason
3. `message`: user-facing summary
4. `audit`: structured policy context

## 7.2 Confirm Triggers

Require confirmation when any condition matches:

1. side-effect action (`send`, `delete`, `post`, `pay`, `modify` outside safe scope)
2. high-risk data access (secrets, private profile, sensitive memory)
3. budget threshold reached (for example 90%+)
4. low confidence + high impact
5. policy ambiguity requiring user intent clarification

## 7.3 Approval Types

1. `approve_once`
2. `approve_with_budget_delta`
3. `deny`
4. `deny_and_replan`
5. `pause`
6. `cancel`

## 8. Execution State Machine

States:

1. `planned`
2. `waiting_approval`
3. `running`
4. `paused`
5. `completed`
6. `cancelled`
7. `failed`

Allowed transitions (v1):

1. `planned -> running` (policy `allow`)
2. `planned -> waiting_approval` (policy `confirm`)
3. `waiting_approval -> running` (approved)
4. `waiting_approval -> cancelled` (denied/cancelled/timeout policy)
5. `running -> paused` (user pause or budget checkpoint)
6. `paused -> running` (resume)
7. `running -> completed|failed|cancelled`

## 9. Reversible and Two-Phase Actions

For high-impact side effects, prefer two-phase execution:

1. `prepare` phase:
   - gather targets, generate preview/diff, compute expected cost.
2. `commit` phase:
   - execute only after explicit approval.

Rollback strategy:

1. Store `undo_token` or pre-action snapshot where available.
2. Provide best-effort rollback command and status.
3. Mark non-reversible actions clearly before approval.

## 10. Budget-Aware Human Control

Integrate with budget policy:

1. at 70% budget: warning event
2. at 90% budget: pause and require user decision
3. at 100% budget: stop by default unless user explicitly extends budget

User options:

1. continue with increased budget
2. continue in cheaper mode
3. cancel and keep partial results

## 11. Transport and Event Contracts

Expose uniform control events over CLI and WebSocket:

1. `approval_requested`
2. `approval_resolved`
3. `task_paused`
4. `task_resumed`
5. `task_cancelled`
6. `budget_warning`
7. `action_prepared`
8. `action_committed`
9. `rollback_available`

Event payload requirements:

1. `trace_id`, `task_id`, `action_id`
2. `reason_code`
3. `state_before`, `state_after`
4. concise user message and machine-readable metadata

## 12. Integration with Current Codebase

Primary insertion points:

1. `nanobot/agent/loop.py`
   - policy check before tool/model steps
   - state transitions + checkpoint events
2. `nanobot/agent/tools/registry.py`
   - per-tool side-effect/risk metadata
3. `nanobot/transport/*`
   - user approval and control commands
4. budget modules
   - checkpoint-triggered pause/confirm

Proposed modules:

1. `nanobot/control/state_machine.py`
2. `nanobot/control/contracts.py`
3. `nanobot/control/approval.py`
4. `nanobot/control/rollback.py`

## 13. Rollout Plan

## Phase 0: Observe

1. emit would-confirm signals only
2. log policy decisions and false positives

## Phase 1: Soft Control

1. enable confirm for high-risk side effects
2. enable budget overrun approval flow

## Phase 2: Runtime Control

1. add pause/resume/cancel lifecycle
2. add timeout and expiration behavior for pending approvals

## Phase 3: Reversibility

1. introduce two-phase commit for selected tools
2. add rollback metadata and user-facing undo pathways

## 14. Metrics

Control effectiveness:

1. unsafe action prevented rate
2. approval request precision (low false-positive annoyance)
3. user cancel/resume usage rates
4. budget overrun reduction
5. task success rate after human intervention

Operational quality:

1. average approval latency
2. stuck-in-waiting-approval rate
3. duplicate side-effect rate (idempotency failures)

## 15. Risks and Mitigations

1. Risk: Too many confirmations degrade UX.
   - Mitigation: risk-tiered thresholds and policy tuning from telemetry.
2. Risk: Approval deadlocks in async clients.
   - Mitigation: explicit timeout policy and safe cancellation behavior.
3. Risk: Inconsistent behavior across transports.
   - Mitigation: shared contracts and state machine in core layer.
4. Risk: Irreversible actions still occur.
   - Mitigation: explicit irreversible warnings and pre-commit preview.

## 16. Initial Recommendation

1. Implement policy-backed approval gates first.
2. Add pause/resume/cancel next to improve controllability.
3. Introduce two-phase/rollback patterns incrementally per tool class.
4. Keep all decisions auditable with stable reason codes.
