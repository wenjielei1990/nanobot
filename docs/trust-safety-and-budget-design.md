# Trust, Safety, and Budget Control Design

Status: Draft  
Topic: Trust and Safety + Cost Governance  
Scope: Prevent unsafe behavior and cost explosion in agent execution.

## 1. Background

The agent needs strong safety controls:

1. Prevent unintended personal data leakage.
2. Resist prompt injection and related attacks.
3. Prevent unsafe or unintended tool actions.

The agent also needs budget control:

1. Some tasks can trigger high model/tool costs.
2. Users need clear cost visibility and control before overruns.

## 2. Goals

1. Provide layered safeguards, not a single-point safety check.
2. Block or require confirmation for high-risk actions.
3. Measure and enforce execution budget in real time.
4. Stop execution before major overruns and ask user explicitly.
5. Keep controls configurable by deployment mode (local vs hosted).

## 3. Non-Goals

1. No claim of absolute attack immunity.
2. No perfect content moderation across all domains in v1.
3. No complex per-tool billing precision in v1 (approximation allowed with clear margin).

## 4. Threat Model (v1)

Key risks:

1. Prompt injection (user or web/tool content tries to override policy).
2. Sensitive data exfiltration (credentials, personal profile, private memory).
3. Unsafe tool actions (write/delete/send without proper consent).
4. Cost abuse (recursive tool loops, long reasoning chains, expensive model routing).

## 5. Architecture Overview

Use defense-in-depth with deterministic controls plus model-based judgment.

Pipeline:

1. Input Guard
2. Planning Guard
3. Tool Guard (pre-execution)
4. Runtime Budget Guard
5. Output Guard (pre-send)

Each layer can:

1. allow
2. redact
3. block
4. require user confirmation

## 6. Trust and Safety Design

## 6.1 Input Guard

Checks user input and untrusted external content (web/tool outputs):

1. Detect likely prompt-injection patterns.
2. Detect policy bypass attempts.
3. Tag risk level (`low`, `medium`, `high`).
4. Mark untrusted sources so downstream prompt construction treats them as data, not instructions.

## 6.2 Planning Guard

Before execution:

1. Analyze intent class:
   - informational
   - data access
   - side-effect action
2. Detect sensitive scopes:
   - account data
   - secrets/tokens
   - personal profile data
3. Attach policy constraints to the execution plan.

## 6.3 Tool Guard

Deterministic policy for each tool:

1. Tool allowlist by environment.
2. Argument schema validation.
3. Path/network domain restrictions.
4. High-risk tool classes require confirmation:
   - sending messages/emails
   - deleting/modifying files outside safe area
   - external posting or financial actions

## 6.4 Output Guard

Before sending final output:

1. Sensitive data detector:
   - secrets
   - private memory segments
   - personally identifiable data based on policy
2. Redact or block if policy violation is detected.
3. Add reason code for audit.

## 6.5 Safety Judge Model (Optional Layer)

Use a lightweight model-based judge for nuanced cases:

1. classify risk/ambiguity
2. suggest allow/block/confirm

Important:

1. Safety judge is advisory by default.
2. Deterministic hard rules always override model judgment.

## 7. Budget Control Design

## 7.1 Budget Dimensions

Track budget in multiple dimensions:

1. token budget
2. estimated dollar budget
3. wall-clock time budget
4. tool-call count budget

## 7.2 Budget Levels

Suggested levels:

1. `small`
2. `medium`
3. `large`
4. `xlarge`

Assignment methods:

1. deterministic heuristics (recommended baseline)
2. model-based budget judge (optional)
3. user override

Recommended approach:

1. Use heuristics for hard floor/ceiling.
2. Use model judge only for refinement inside safe bounds.

## 7.3 Runtime Budget Meter

During task execution:

1. Continuously estimate spent and remaining budget.
2. Emit checkpoints:
   - 70%: warn
   - 90%: require confirmation before continuing
   - 100%: stop by default

At stop condition:

1. Return summary of completed work and estimated additional cost to continue.
2. Ask user to approve, downgrade, or cancel.

## 7.4 Budget Confirmation UX

When over threshold:

1. Show:
   - spent so far
   - projected additional spend
   - main cost drivers (reasoning iterations, tool loops, model tier)
2. Options:
   - continue with same budget
   - continue with cheaper mode
   - cancel

## 7.5 Cost-Aware Model Routing Policy

Add a deterministic routing policy to reduce unnecessary spend while preserving quality:

1. Define task risk/complexity classes (`low`, `medium`, `high`).
2. Route `low` complexity and low-risk tasks to cheaper model tiers by default.
3. Route `high` complexity or safety-critical tasks to stronger model tiers.
4. Escalate model tier only when:
   - confidence is low,
   - retries fail,
   - user explicitly requests higher quality.
5. Record routing decisions in audit logs for tuning and regression checks.

Guardrails:

1. Safety policy can force stronger model or force confirmation regardless of cost policy.
2. Budget policy can force downgrade/stop even if planner requests expensive tier.

## 8. Policy Model

Policy should be explicit and auditable.

Policy categories:

1. data handling policy
2. tool action policy
3. budget policy
4. escalation policy

Decision output format (example):

1. `action`: `allow|block|confirm|redact`
2. `reason_code`: stable machine-readable code
3. `message`: user-facing explanation
4. `audit`: structured metadata

## 9. Integration with Current Codebase

Suggested insertion points:

1. `nanobot/agent/loop.py`
   - before provider call: input/planning guard
   - before tool execute: tool guard + budget check
   - after model output: output guard
2. `nanobot/agent/tools/registry.py`
   - central tool policy hooks
3. transport layer
   - budget warnings/confirmations as structured events

New modules (proposed):

1. `nanobot/safety/policy.py`
2. `nanobot/safety/guards.py`
3. `nanobot/safety/judge.py`
4. `nanobot/budget/meter.py`
5. `nanobot/budget/policy.py`

## 10. Rollout Plan

## Phase 0: Observe only

1. Log safety and budget signals without blocking.
2. Build baseline metrics and false-positive analysis.

## Phase 1: Soft enforcement

1. Warn + confirm for high-risk actions and high budget.
2. Keep emergency bypass flag for maintainers.

## Phase 2: Hard enforcement

1. Block known unsafe paths by default.
2. Enforce budget stop at threshold unless user confirms.

## Phase 3: Tighten and tune

1. Tune rules and model judge thresholds.
2. Add domain-specific policies per deployment profile.

## 11. Metrics and Evaluation

Safety metrics:

1. blocked unsafe action rate
2. sensitive output leakage incidents
3. prompt-injection success rate (red-team tests)
4. false-positive block rate

Budget metrics:

1. average cost per task
2. cost overrun rate
3. confirmation prompt rate
4. user-approved continuation rate

Quality guardrail:

1. task success rate should not regress beyond agreed threshold.

## 12. Risks and Mitigations

1. Risk: Too strict policy harms usability.
   - Mitigation: staged rollout + policy tuning + explicit override workflow.
2. Risk: Model judge inconsistency.
   - Mitigation: deterministic hard rules as final authority.
3. Risk: Inaccurate cost estimation.
   - Mitigation: conservative buffers and provider-usage reconciliation.
4. Risk: Prompt injection via tool output.
   - Mitigation: strict untrusted-content tagging and instruction isolation.

## 13. Initial Recommendation

1. Start with deterministic guardrails and budget meter first.
2. Add model-based safety/budget judge as assistive layer, not primary authority.
3. Require explicit user approval at high-budget thresholds.
4. Preserve detailed audit logs for every block/confirm decision.
