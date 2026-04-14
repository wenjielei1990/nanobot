# Self-Evolution Design

Status: Draft  
Topic: Self-Evolution  
Scope: Let the agent improve from user interactions with strict safety and audit controls.

## 1. Background

The agent should not remain static. It should learn from daily usage and become more helpful over time.

This design can be viewed as one focused sub-pipeline inside a broader
[Dreaming Mode Design](./dreaming-mode-design.md).

In that larger framing:

1. `Dreaming Mode` is the overall low-activity background maintenance framework
2. `Self-Evolution` is the part that turns accumulated evidence into safe proposals for behavior/configuration updates

Initial proposal:

1. Run a nightly job during low-activity hours (for example, 2:00-4:00 AM local time).
2. Analyze the day’s interactions and feedback.
3. Propose updates to behavior/configuration files.

## 2. Goals

1. Improve personalization and task effectiveness over time.
2. Keep updates safe, reversible, and auditable.
3. Avoid silent drift in core principles and safety boundaries.
4. Minimize user burden while preserving user control.
5. Separate short-term emotional/context signals from long-term identity signals.
6. Ensure the agent evolves slowly and only on strong, repeated evidence.

## 3. Non-Goals

1. No autonomous self-modification of critical safety policy in v1.
2. No direct code generation/patching of core runtime in v1.
3. No hidden changes without an audit trail.

## 4. Evolution Targets

## 4.1 Safe to evolve (v1)

1. User style preferences (tone, verbosity, response format).
2. Reusable task playbooks and checklists.
3. Memory summarization heuristics and prompt examples.
4. Routing thresholds for low-risk behaviors (within bounded range).

## 4.2 Restricted / approval required

1. Tool behavior defaults.
2. Budget thresholds above conservative limits.
3. High-impact prompt instructions.

## 4.3 Never auto-evolve

1. Core safety policy.
2. Permission boundaries and allowlists.
3. Security-critical system guardrails.

## 5. File Layout Strategy

Do not directly rewrite core identity/safety files in v1.

Recommended layout:

1. `SOUL.md`
   - stable principles, rarely changed, human-reviewed
2. `USER_STYLE.md`
   - dynamic user style preferences
3. `PLAYBOOK.md`
   - dynamic task playbooks and workflows
4. `EVOLUTION_LOG.md`
   - append-only audit log
5. `evolution/PENDING.md`
   - nightly proposed diffs and rationale
6. `SESSION_STATE.md` (or equivalent runtime state store)
   - short-term context and mood-sensitive adaptations
   - expires or decays quickly

## 6. Nightly Evolution Pipeline

Run at low-activity window (local 2:00-4:00 AM):

1. Collect
   - day’s sessions
   - user corrections
   - explicit feedback signals
2. Score
   - success/failure outcomes
   - repeated friction patterns
   - temporal consistency across multiple days (not single-day spikes)
   - signal reliability class (explicit feedback > inferred mood/emotion)
3. Propose
   - candidate updates with structured rationale
   - mark each proposal as `short_term` or `long_term`
4. Validate
   - policy checks (allowed target, size limit, forbidden patterns)
   - stability checks (minimum evidence window for long-term updates)
5. Stage
   - write proposals to `evolution/PENDING.md`
6. Apply (policy-driven)
   - v1 default: suggest-only
   - optional: auto-apply low-risk updates only
7. Audit
   - append decision to `EVOLUTION_LOG.md`

## 7. Change Policy Matrix

Each proposal has:

1. `change_id`
2. `target_file`
3. `risk_level` (`low|medium|high`)
4. `confidence` (0-1)
5. `evidence_refs` (session/turn references)
6. `proposed_diff`
7. `rollback_ref`
8. `horizon` (`short_term|long_term`)
9. `evidence_window_days`

Decision rules:

1. `low risk + high confidence`:
   - can auto-apply if feature flag enabled
2. `medium risk`:
   - require user confirmation
3. `high risk`:
   - blocked for auto-apply, human review required

Long-term identity rules:

1. Do not update from a single day of data.
2. Require repeated consistent signals across a minimum rolling window (for example 7-14 days).
3. Require stronger thresholds for identity/personality-related changes than style-format changes.
4. Inferred emotion-only signals cannot directly modify long-term identity traits.

## 8. Safeguards

1. Daily change cap
   - max files changed
   - max line delta per file
2. Cooldown
   - avoid changing same section repeatedly within short window
3. Anti-drift checks
   - detect contradiction with core principles
4. Explicit rollback
   - all applied changes must carry rollback metadata
5. Horizon isolation
   - short-term adaptations go to session-scoped state only
   - long-term files require multi-day evidence gate
6. Identity stability guard
   - block high-frequency flips in tone/personality directives

## 9. Rollback and Versioning

1. Snapshot before apply (timestamped copy or git commit in managed workspace).
2. One-command rollback to previous snapshot.
3. Maintain `EVOLUTION_LOG.md` with:
   - what changed
   - why
   - who/what approved
   - rollback pointer

## 10. Integration with Existing Components

1. Use existing cron infrastructure for scheduling.
2. Reuse session history and memory consolidation data.
3. Add an evolution service module:
   - `nanobot/evolution/service.py`
   - `nanobot/evolution/policy.py`
   - `nanobot/evolution/diff.py`

## 11. Metrics

Quality:

1. reduction in user correction rate
2. increase in first-response acceptance
3. reduction in repeated clarification loops

Safety:

1. blocked unsafe proposal count
2. policy violation rate

Stability:

1. rollback frequency
2. drift incident rate
3. personality consistency score over time
4. identity flip rate (should remain low)
5. short-term vs long-term update ratio

## 12. Rollout Plan

## Phase 0: Observe only

1. Generate proposals, no automatic apply.
2. Collect acceptance/rejection statistics.

## Phase 1: Low-risk auto-apply

1. Enable auto-apply for style/playbook low-risk updates.
2. Keep strict caps and rollback.

## Phase 2: Controlled expansion

1. Expand to additional bounded parameters.
2. Keep medium/high-risk changes review-gated.

## 13. Risks and Mitigations

1. Risk: gradual personality drift.
   - Mitigation: immutable core principles + anti-drift checks.
2. Risk: bad updates from noisy feedback.
   - Mitigation: confidence thresholds + evidence requirement.
3. Risk: user trust loss due to silent changes.
   - Mitigation: transparent logs and optional confirmation.
4. Risk: unstable daily churn.
   - Mitigation: cooldowns and max-change caps.

## 14. Initial Recommendation

1. Start with nightly suggest-only mode.
2. Target only `USER_STYLE.md` and `PLAYBOOK.md` in early phases.
3. Keep `SOUL.md` human-reviewed only.
4. Enable low-risk auto-apply only after stable metrics over multiple weeks.
5. Treat inferred emotion as short-term context by default, not long-term identity evidence.
