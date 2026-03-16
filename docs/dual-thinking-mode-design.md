# Dual-Thinking Mode Design

Status: Draft  
Topic: Dual-thinking mode (fast vs slow reasoning paths)  
Scope: Add routing and escalation between local/fast model and external/slow model.

## 1. Background

Goal is to mimic dual-process behavior:

1. Fast path:
   - low-latency
   - low-cost
   - suitable for simple, low-risk tasks
2. Slow path:
   - deeper reasoning
   - better reliability on complex/high-risk tasks
   - higher latency/cost

## 2. Goals

1. Reduce average latency and token cost for simple turns.
2. Preserve or improve quality on complex/high-risk turns.
3. Avoid unsafe tool actions from underpowered fast-path decisions.
4. Keep architecture pluggable and observable.

## 3. Non-Goals

1. No full multi-agent planner in this phase.
2. No voice-specific routing logic in this phase.
3. No model-fine-tuning requirement for v1.

## 4. Core Design

## 4.1 Components

1. Router
   - classifies each turn into one of:
     - `FAST_OK`
     - `FAST_THEN_VERIFY`
     - `SLOW_REQUIRED`
2. Fast model provider
   - local/smaller model
3. Slow model provider
   - external/larger model
4. Escalation manager
   - transfers context/trace from fast path to slow path

## 4.2 Decision Policy

Use a gate pipeline:

1. Hard gates (force slow):
   - high-risk tool action (send message, write/delete, payment-like actions)
   - safety-sensitive content
   - external freshness required (web/news/time-sensitive answer)
   - long-context dependency above threshold
2. Soft gates:
   - intent complexity score
   - ambiguity score
   - fast-model confidence
3. Final decision:
   - `SLOW_REQUIRED` if hard gate hit
   - else `FAST_OK` or `FAST_THEN_VERIFY`

## 4.3 Execution Modes

1. `FAST_OK`
   - run only fast model
   - optional no-op post-check
2. `FAST_THEN_VERIFY`
   - fast model drafts answer/plan
   - lightweight verifier checks constraints
   - escalate if verifier rejects
3. `SLOW_REQUIRED`
   - bypass fast model
   - run slow model directly

## 4.4 Escalation Rules

Escalate to slow when any condition is met:

1. fast model returns low confidence
2. verifier rejects result
3. tool invocation is non-idempotent/high-risk
4. repeated clarification loops exceed threshold
5. user explicitly requests high-accuracy/deep-reasoning mode

## 5. Integration with Current Nanobot Flow

Current primary execution path:

1. `AgentLoop._run_agent_loop(...)` in `nanobot/agent/loop.py`
2. provider call from loop with message list
3. tool execution loop

Proposed integration:

1. Add `ReasoningRouter` before provider call in agent loop.
2. Store routing decision in per-turn metadata:
   - `decision_path`: `fast|fast_verify|slow|escalated`
   - `decision_reason`: short code list
3. Keep existing tool/session interfaces unchanged.

## 6. Config Design

Add configuration group:

1. `agents.dual_thinking.enabled: bool`
2. `agents.dual_thinking.fast_model: str`
3. `agents.dual_thinking.slow_model: str`
4. `agents.dual_thinking.mode: conservative|balanced|aggressive`
5. `agents.dual_thinking.max_escalations_per_turn: int`
6. `agents.dual_thinking.verify_enabled: bool`
7. `agents.dual_thinking.force_slow_for_tools: [tool_names]`

Mode presets:

1. conservative:
   - bias to slow path (safety first)
2. balanced:
   - moderate fast-path usage
3. aggressive:
   - maximize fast-path usage for cost/latency

## 7. Telemetry and Observability

Track per turn:

1. route decision
2. escalation count
3. end-to-end latency
4. model token usage/cost
5. tool success/failure
6. user correction signals (implicit quality proxy)

Required metrics:

1. `fast_path_rate`
2. `escalation_rate`
3. `wrong_fast_route_rate` (via eval labels)
4. `p50/p95 latency` by route
5. `cost_per_turn` by route

## 8. Safety Policy

V1 policy:

1. High-risk tool actions default to slow path.
2. Fast path initially limited to read-only and low-risk intents.
3. Any uncertainty in risk classification -> slow path.
4. For irreversible actions, require explicit confirmation.

## 9. Evaluation Plan

Offline eval set:

1. simple routine tasks
2. complex reasoning tasks
3. safety-sensitive tasks
4. tool-heavy tasks

Primary KPIs:

1. route accuracy (simple vs complex classification)
2. response quality parity vs slow-only baseline
3. latency reduction vs slow-only baseline
4. cost reduction vs slow-only baseline
5. safety regression count (must not increase)

Acceptance criteria for rollout:

1. >= 25% latency reduction on eligible turns
2. >= 20% cost reduction on eligible turns
3. quality drop <= 2% relative on benchmark set
4. no increase in high-severity safety failures

## 10. Rollout Plan

1. Phase 0:
   - shadow routing only (decision logged, no execution change)
2. Phase 1:
   - fast path enabled for read-only/low-risk intents
3. Phase 2:
   - enable `FAST_THEN_VERIFY` for selected tool-lite tasks
4. Phase 3:
   - broaden intent coverage with continuous monitoring

Rollback strategy:

1. feature flag disable -> immediate slow-only mode
2. preserve logs for postmortem and threshold tuning

## 11. Risks and Mitigations

1. Risk: incorrect fast routing causes bad answers
   - Mitigation: conservative gates + verifier + escalation
2. Risk: model behavior inconsistency
   - Mitigation: prompt/format harmonization and regression tests
3. Risk: latency spikes due to repeated escalations
   - Mitigation: cap escalation attempts per turn
4. Risk: hidden tool-side regressions
   - Mitigation: require tool-path contract tests by route type

## 12. Initial Recommendation

Start conservative:

1. enable routing in shadow mode first
2. limit fast path to low-risk intents
3. collect 2-4 weeks telemetry before widening scope

This gives measurable latency/cost gains while minimizing safety and quality regressions.

