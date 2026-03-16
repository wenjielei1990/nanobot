# Agent Swarm / Agent Group Design

Status: Draft  
Topic: Single super-agent vs coordinator with sub-agents  
Scope: Define practical architecture direction and rollout strategy for multi-agent capability.

## 1. Background

The question is whether the future should be:

1. one super-capable agent, or
2. one coordinator agent orchestrating multiple specialist sub-agents.

Current practical consensus in the ecosystem:

1. single-agent architecture is best for early-stage reliability and speed,
2. coordinator + specialists becomes beneficial as task complexity and scale grow.

## 2. Goals

1. Provide a clear decision framework for when to use multi-agent.
2. Minimize orchestration complexity in early rollout.
3. Improve capability on complex tasks without losing reliability.
4. Keep cost and latency under control.

## 3. Non-Goals

1. No fully autonomous open-ended swarm in v1.
2. No unbounded recursive agent spawning.
3. No removal of single-agent mode.

## 4. Option Comparison

## 4.1 Option A: Single Super-Agent

### Pros

1. Simpler control flow and debugging.
2. Lower coordination overhead.
3. Easier traceability and reproducibility.
4. Lower infrastructure complexity.

### Cons

1. Context and tool overload as scope grows.
2. Harder to specialize behavior per domain.
3. Reduced parallelism for multi-step workflows.
4. One policy/model prompt has to do everything.

## 4.2 Option B: Coordinator + Sub-Agents

### Pros

1. Better specialization by domain/task.
2. Natural parallel execution opportunities.
3. Clearer boundaries for policy/tool access per role.
4. Better long-term extensibility.

### Cons

1. Higher orchestration complexity.
2. More latency/cost from agent handoffs.
3. Harder observability without strong tracing.
4. Risk of inter-agent loops or duplicated work.

## 4.3 Recommended Direction

Hybrid path:

1. keep single-agent baseline as default,
2. introduce controlled sub-agents where specialization gives measurable gains,
3. keep orchestration shallow initially.

## 5. Proposed Architecture

## 5.1 Roles

1. Coordinator agent (top-level)
   - decomposes tasks
   - assigns work
   - aggregates results
   - decides final response
2. Specialist sub-agents (small fixed set)
   - each has scoped tools and policy

Suggested initial specialists:

1. Research/Retrieval sub-agent
2. Coding/Execution sub-agent
3. Safety/Budget judge sub-agent (optional)

## 5.2 Control Model

1. Coordinator receives user request.
2. Coordinator decides:
   - solve directly, or
   - delegate one or more subtasks.
3. Sub-agents return structured outputs, not free-form conversation chains.
4. Coordinator synthesizes final result.

## 5.3 Strict Boundaries

Each sub-agent must have:

1. scoped tool allowlist
2. timeout budget
3. token/cost budget
4. max iterations
5. explicit input/output schema

## 6. Decision Framework (When to Delegate)

Delegate only if at least one condition holds:

1. task requires domain specialization
2. task can be parallelized meaningfully
3. expected quality gain justifies extra cost/latency

Do not delegate when:

1. request is simple and direct
2. task has strict low-latency requirement
3. delegation overhead exceeds expected benefit

## 7. Contracts and Data Flow

Use typed task envelopes between coordinator and sub-agents:

1. `task_id`
2. `trace_id`
3. `parent_turn_id`
4. `objective`
5. `constraints`
6. `allowed_tools`
7. `budget`
8. `deadline`

Sub-agent response envelope:

1. `task_id`
2. `status` (`success|partial|failed`)
3. `result_summary`
4. `artifacts`
5. `cost_used`
6. `latency_ms`
7. `risk_flags`

## 8. Safety and Budget in Multi-Agent Mode

## 8.1 Safety

1. Coordinator enforces global policy.
2. Sub-agents enforce local scoped policy.
3. Any high-risk action must be re-authorized by coordinator.

## 8.2 Budget

1. Coordinator allocates per-subtask budget slices.
2. Sub-agents cannot exceed allocated budget.
3. Coordinator may re-allocate with explicit strategy.
4. If global budget is near limit, stop and ask user.

## 9. Observability

Required traces:

1. end-to-end trace across coordinator and sub-agents
2. per-agent latency and cost
3. delegation graph per user turn

Core metrics:

1. delegation rate
2. successful delegation completion rate
3. multi-agent quality uplift vs single-agent baseline
4. cost/latency delta vs single-agent baseline

## 10. Failure Handling

1. Sub-agent timeout:
   - coordinator retries once or falls back.
2. Sub-agent failure:
   - coordinator continues with partial plan or asks user.
3. Conflicting sub-agent outputs:
   - coordinator resolves via deterministic tie-break or verification step.

## 11. Rollout Plan

## Phase 0: Single-agent baseline hardening

1. stabilize safety, budget, and telemetry in single-agent mode.

## Phase 1: Controlled delegation pilot

1. one specialist sub-agent only
2. fixed delegation templates
3. read-only tool scope preferred

## Phase 2: Multi-specialist expansion

1. add 1-2 more specialists
2. enable selective parallel delegation

## Phase 3: Adaptive delegation

1. coordinator learns delegation policy from metrics
2. maintain strict budget and safety constraints

## 12. Risks and Mitigations

1. Risk: orchestration complexity grows quickly.
   - Mitigation: cap number of agents and delegation depth in v1.
2. Risk: cost/latency blow-up from chatter.
   - Mitigation: structured compact handoff format, strict budgets.
3. Risk: difficult debugging.
   - Mitigation: mandatory trace IDs and deterministic task envelopes.
4. Risk: unsafe emergent behavior.
   - Mitigation: coordinator as policy gatekeeper for all side effects.

## 13. Initial Recommendation

1. Keep single-agent mode as default.
2. Add coordinator + one specialist as controlled pilot.
3. Expand only when metrics show clear quality uplift with acceptable latency/cost.

This gives a practical path from reliability-first to scalable multi-agent capability.

