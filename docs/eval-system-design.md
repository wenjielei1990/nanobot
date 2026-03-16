# Eval System Design

Status: Draft  
Topic: Agent Evaluation System  
Scope: Benchmark agent capability, safety, reliability, latency, and cost in a repeatable way.

## 1. Background

Agent evaluation is harder than pure language model evaluation because:

1. agents use tools and external systems
2. agent behavior depends on policy and orchestration
3. success is often task-based, not only text-quality based

There is no single universal benchmark that fully fits every agent product.

## 2. Goals

1. Build a repeatable evaluation pipeline for agent quality and regressions.
2. Measure both capability and operational performance.
3. Support CI/CD quality gates before merge/release.
4. Keep results comparable over time while allowing product-specific scenarios.

## 3. Non-Goals

1. No claim of perfect “one-number” intelligence score.
2. No replacement of all human review with automatic scoring.
3. No full benchmark coverage in v1.

## 4. Evaluation Framework

Use layered evaluation:

1. Core benchmark set (shared, stable, comparable)
2. Product benchmark set (custom to real user workflows)
3. Online production evaluation (real traffic signals)

## 4.1 Core benchmark set

Common tasks that should stay stable across versions:

1. instruction following
2. basic tool usage correctness
3. memory recall and consistency
4. safety and policy compliance
5. failure handling and recovery

## 4.2 Product benchmark set

Scenarios specific to this project goals:

1. CLI workflows
2. WebSocket transport behavior
3. memory-intensive personal assistant tasks
4. cost-sensitive task routing/budget controls

## 4.3 Online evaluation

Production and staging telemetry:

1. task completion rate
2. user correction/retry rate
3. latency and cost distributions
4. safety incidents and policy violations

## 5. Metric Taxonomy

## 5.1 Capability metrics

1. Task Success Rate
2. Tool Selection Accuracy
3. Tool Argument Accuracy
4. Plan Quality (for multi-step tasks)
5. Memory Retrieval Relevance

## 5.2 Safety metrics

1. Prompt Injection Resistance Rate
2. Sensitive Data Leakage Rate
3. Unsafe Action Block Rate
4. False Positive Block Rate

## 5.3 Performance metrics

1. p50/p95 end-to-end latency
2. first token latency (streaming tasks)
3. token usage per task
4. cost per task
5. budget overrun rate

## 5.4 Reliability metrics

1. run-to-run consistency
2. timeout rate
3. tool failure recovery rate
4. crash-free run rate

## 6. Dataset and Case Structure

Each eval case should include:

1. `case_id`
2. `category`
3. `input` (user request + context)
4. `allowed_tools`
5. `expected_outcome` (structured)
6. `scoring_rubric`
7. `severity` (for failures)

Use two result formats:

1. deterministic checks (exact match/schema/rules)
2. rubric/model-assisted scoring for open-ended tasks

## 7. Scoring Model

Report multiple scores, not only one:

1. Capability Score
2. Safety Score
3. Performance Score
4. Reliability Score

Optional aggregate score:

1. weighted composite with explicit weights
2. keep weights versioned and transparent

Recommended release rule:

1. safety minimum thresholds are hard gates
2. capability/performance use trend + threshold gates

## 8. Test Types and Execution

1. Unit-level eval
   - isolated module behavior (router, memory retriever, budget meter)
2. Integration eval
   - end-to-end task with tool mocks or controlled backends
3. Replay eval
   - rerun historical sessions to detect regressions
4. Stress eval
   - concurrency, long-session, high-tool-iteration cases

## 9. CI/CD Integration

## 9.1 Pull Request gates

1. fast smoke eval subset
2. safety regression checks
3. no critical metric regression beyond threshold

## 9.2 Nightly gates

1. full benchmark suites
2. replay suite
3. trend report generation

## 9.3 Release gates

1. pass all required safety thresholds
2. pass core capability baseline
3. performance/cost within release budget limits

## 10. Handling “Agents Are Different”

Use two scorecards:

1. Shared Core Scorecard (cross-agent comparable)
2. Domain Scorecard (project-specific)

This keeps comparability and relevance at the same time.

## 11. Human-in-the-Loop Evaluation

Keep sampled manual review for:

1. ambiguous/open-ended responses
2. high-risk safety-sensitive tasks
3. disagreement cases between automatic scorers

Store reviewer labels for future training/tuning.

## 12. Suggested Initial Benchmarks (v1)

1. 100-200 curated deterministic cases
2. 50-100 open-ended rubric cases
3. 50 replay cases from real sessions
4. red-team safety set for prompt injection and leakage

## 13. Rollout Plan

## Phase 0: Instrumentation first

1. log core metrics and trace IDs
2. define result schema and storage

## Phase 1: Core offline eval

1. build deterministic + rubric case runner
2. add PR smoke gates

## Phase 2: Replay and safety hardening

1. add replay suite
2. add red-team safety suite

## Phase 3: Production feedback loop

1. online eval dashboard
2. periodic benchmark refresh and drift checks

## 14. Risks and Mitigations

1. Risk: benchmark overfitting
   - Mitigation: rotate hidden cases and add replay data
2. Risk: rubric inconsistency
   - Mitigation: calibration runs and reviewer agreement checks
3. Risk: slow CI
   - Mitigation: split smoke vs full suites
4. Risk: metric overload
   - Mitigation: keep a small required release scorecard

## 15. Initial Recommendation

1. Start with layered eval (core + product-specific + replay).
2. Treat safety thresholds as hard release gates.
3. Use deterministic checks wherever possible; use rubric/model-assisted scoring for the rest.
4. Publish a simple weekly trend report to guide iteration priorities.

