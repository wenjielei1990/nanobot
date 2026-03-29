# Upstream Merge Shortlist for Agent-Brain Branch

Status: Working draft
Last updated: 2026-03-24
Timezone: America/Los_Angeles

## Snapshot Metadata

This document records the current upstream merge shortlist for the backend-only / agent-brain direction.

Snapshot baseline:

1. Review date: `2026-03-24`
2. Local branch under review: `codex/backend-only-fast-plan`
3. Local branch HEAD at review time: `8d81b7b` (`docs: add consolidated design docs and memory backend architecture`)
4. Upstream branch reviewed: `upstream/main`
5. Upstream HEAD at review time: `f9ba619` (`fix: save DingTalk downloaded files to media dir instead of /tmp`)

Selection criteria:

1. Improves `agent brain` capabilities rather than channel breadth
2. Strengthens runtime stability, memory robustness, tool/policy boundaries, or observability
3. Avoids reintroducing channel-heavy or product-surface complexity
4. Keeps cherry-pick / hand-port risk explicit

## Recommended Review Order

Use this order when reviewing candidates one by one:

1. `a2acacd`
2. `b0a5435`
3. `6d3a0ab`
4. `4f77b93`
5. `411b059`
6. `a1241ee`
7. `40fad91`
8. `214693c`
9. `62ccda4`
10. `71d90de`
11. `ab087ed`

## Candidate Table

| Priority | Commit | Title | Why it is useful | Fit for agent-brain direction | Conflict risk | Current decision |
| --- | --- | --- | --- | --- | --- | --- |
| P0 | `a2acacd` | `fix: add exception handling to prevent agent loop crash` | Prevents the main loop from dying on unexpected failures; helpful for long-running runtime behavior | Very high | Low | Reviewed: recommend hand-port |
| P0 | `b0a5435` | `refactor(llm): share transient retry across agent paths` | Makes retry logic consistent across loop, memory, subagent, heartbeat, and provider paths | Very high | Medium | Reviewed: recommend adapted merge |
| P0 | `6d3a0ab` | `fix(memory): validate save_memory payload and raw-archive on repeated failure` | Hardens memory consolidation and reduces failure/pollution risk from malformed payloads | Very high | Low | Reviewed: partially recommend |
| P0 | `4f77b93` | `fix(memory): fallback to tool_choice=auto when provider rejects forced function call` | Improves provider compatibility for memory writes and consolidation | Very high | Low | Reviewed: recommend, but fold into memory/provider work |
| P1 | `62ccda4` | `refactor(memory): switch consolidation to token-based context windows` | Moves consolidation toward token-budget control, which aligns well with long-horizon memory design | Very high | High | Reviewed: strong direction, selective adoption |
| P1 | `411b059` | `refactor: replace <SILENT_OK> with structured post-run evaluation` | Replaces magic-token control flow with explicit evaluation logic; good for eval and runtime clarity | High | Medium | Reviewed: conceptually good, lower urgency |
| P1 | `a1241ee` | `fix(mcp): clarify enabledTools filtering semantics` | Makes tool allow/deny behavior clearer and safer for MCP integration | High | Low to medium | Reviewed: recommend |
| P1 | `40fad91` | `注册mcp时，支持指定tool` | Lets MCP registration bind specific tools; useful for tighter tool boundary control | High | Low | Reviewed: recommend only together with `a1241ee` |
| P1 | `214693c` | `enhance: improve filesystem & shell tools with pagination, fallback matching, and smarter output` | Improves tool UX and guardability without adding product-surface bloat | High | Medium | Reviewed: selective adoption recommended |
| P2 | `71d90de` | `feat(web): configurable web search providers with fallback` | Useful if web freshness becomes part of dual-thinking / hard-gate execution policy | Medium to high | Medium | Reviewed: useful, but roadmap-dependent |
| P2 | `ab087ed` | `Merge PR #1608: add VolcEngine/BytePlus providers and improve local provider auto-selection` | Helpful for future local-fast-mode or dual-thinking work, but not immediately core | Medium | Medium | Reviewed: low current priority |
| P3 | `dbc5180` | `refactor: implement token-based context compression mechanism` | Earlier token-compression work with good ideas, but mostly superseded by `62ccda4` | Medium | High | Keep as reference only |
| P3 | `d0c6479` | `feat: add LLM retry with exponential backoff for transient errors` | Good initial retry work, but largely superseded by `b0a5435` | Medium | Low | Keep as reference only |

## Immediate Implementation Priority

This is the reordered implementation priority for the current stage. These are
the core changes we should land before expanding scope again.

1. Runtime crash hardening
   - hand-port `a2acacd`
   - keep inbound-consume failures from killing `AgentLoop.run()`
2. Shared provider retry
   - adapted merge of `b0a5435`
   - centralize transient retry in `LLMProvider.chat_with_retry()`
   - move `loop`, `memory`, `subagent`, and `heartbeat` to the shared path
3. Safe memory write validation
   - adapted subset of `6d3a0ab`
   - reject malformed `save_memory` payloads before persistence
   - reject missing, null, or empty required fields
4. Memory provider compatibility fallback
   - fold `4f77b93` into the same memory/provider pass
   - retry consolidation with `tool_choice="auto"` when forced tool choice is unsupported

Immediate acceptance criteria:

1. Agent loop survives unexpected inbound-bus errors
2. Retry behavior is shared across runtime entry points
3. Memory consolidation cannot persist malformed payloads
4. Forced tool-choice incompatibility no longer causes direct consolidation failure

Current implementation status on 2026-03-24:

1. Batch 1 code path implemented
2. Targeted verification passed:
   - `uv run pytest tests/test_provider_retry.py`
   - `uv run pytest tests/test_memory_consolidation_types.py`
   - `uv run pytest tests/test_heartbeat_service.py`
   - `uv run pytest tests/test_message_tool_suppress.py`
   - `uv run pytest tests/test_azure_openai_provider.py`

## Implementation Batches

### Batch 1: Implement Now

These are the core changes to land first:

1. `a2acacd`
   - add inbound-consume exception guard in `AgentLoop.run()`
2. `b0a5435`
   - add shared `chat_with_retry()` at provider layer
   - move runtime call sites to the shared retry path
3. `6d3a0ab` (safe subset)
   - validate `save_memory` payload strictly
   - reject null / empty required fields
4. `4f77b93` (folded into the same pass)
   - add `tool_choice="auto"` fallback for providers that reject forced function-style tool choice

Batch 1 goal:

1. make runtime failures less fatal
2. make provider behavior more consistent
3. make memory writes safer and more compatible

### Batch 2: Implement Soon After Batch 1

These should follow once Batch 1 is stable:

1. `a1241ee` + `40fad91`
   - MCP tool filtering / explicit enabled-tools semantics
2. `214693c` (selected parts)
   - `read_file` pagination and line-numbered slices
   - stronger shell path guard behavior
   - better `edit_file` fallback matching
3. `62ccda4` (architectural subset)
   - extract consolidation policy out of `AgentLoop`
   - move toward token-based consolidation triggers

Batch 2 goal:

1. tighten tool exposure boundaries
2. improve tool runtime primitives
3. continue memory modularization without overcommitting to upstream internals

### Batch 3: Revisit Later

These remain candidates, but are not first-wave work:

1. `411b059`
   - post-run notification evaluator for background tasks
2. `71d90de`
   - multi-provider web search abstraction
3. `ab087ed`
   - provider auto-selection and additional provider breadth

## Grouped Notes

### Stability and Runtime Hardening

These are the highest-value categories for the current repo direction:

1. `a2acacd`
2. `b0a5435`

### Memory and Context Robustness

These are strong candidates because the repo is moving toward a more modular memory backend:

1. `6d3a0ab`
2. `4f77b93`
3. `62ccda4`
4. `dbc5180` as background/reference only

### Tool and Policy Boundary Control

These help the repo evolve toward safer and more explicit runtime control:

1. `a1241ee`
2. `40fad91`
3. `214693c`

### Eval, Control Flow, and Observability

These are useful because the repo is trending toward explicit agent-brain governance rather than implicit product behavior:

1. `411b059`

### Optional Near-Future Infrastructure

These are worth revisiting depending on roadmap timing:

1. `71d90de`
2. `ab087ed`

## Explicit Non-Targets for This Branch

The following upstream areas are intentionally excluded from this shortlist:

1. Telegram / Feishu / DingTalk / QQ / Slack / WhatsApp feature work
2. Channel plugin architecture
3. Onboarding or setup wizard work
4. Chat UX polish that depends on channel runtime
5. Restart-command and channel-operational features not central to agent brain

## Next Review Procedure

When reviewing new upstream work later, compare against this baseline:

1. Check whether `upstream/main` has advanced beyond `f9ba619`
2. List new commits since `f9ba619`
3. Filter out channel/product-surface changes first
4. Score remaining commits on:
   - runtime stability
   - memory architecture support
   - tool/policy control
   - eval/observability
   - provider/runtime compatibility
5. Append new candidates below with a new dated snapshot

## Future Snapshot Log

### Snapshot: 2026-03-24

1. Local branch: `codex/backend-only-fast-plan`
2. Local HEAD: `8d81b7b`
3. Upstream HEAD: `f9ba619`
4. Shortlist created

## Review Notes

### `a2acacd` reviewed on 2026-03-24

Decision:

1. Recommend merging the intent of this change
2. Prefer hand-port over direct cherry-pick

Reasoning:

1. The most valuable part is the new exception guard around `bus.consume_inbound()` inside `AgentLoop.run()`
2. This is a small but meaningful runtime hardening for a long-running backend
3. It fits the agent-brain direction because it protects orchestration stability rather than adding product-surface features
4. In the current branch, the `cli/commands.py` part should be adapted rather than copied blindly because the backend-only `serve` path differs from upstream's gateway/channel runtime

Suggested adoption scope:

1. Add the `except Exception` guard around inbound-consume in `nanobot/agent/loop.py`
2. Optionally add a broader crash log in the backend-only `serve` command if we want better operator visibility
3. Do not treat this as a raw cherry-pick candidate unless we first verify `nanobot/cli/commands.py` applies cleanly

### `b0a5435` reviewed on 2026-03-24

Decision:

1. Recommend merging this change in adapted form
2. This is more important than a one-off retry patch because it moves retry policy into the provider abstraction

Reasoning:

1. Current code calls `provider.chat()` directly from `loop`, `memory`, `subagent`, and `heartbeat`
2. The upstream refactor creates a shared `chat_with_retry()` path on `LLMProvider`, which is a better architectural fit for an agent-brain runtime
3. This keeps retry policy centralized and makes future tuning easier for budget, observability, and provider-specific behavior
4. It is aligned with long-running reliability requirements for cron, heartbeat, background work, and multi-turn execution

Recommended adoption shape:

1. Add `chat_with_retry()` to `nanobot/providers/base.py`
2. Move current chat call sites to `chat_with_retry()`:
   - `nanobot/agent/loop.py`
   - `nanobot/agent/memory.py`
   - `nanobot/agent/subagent.py`
   - `nanobot/heartbeat/service.py`
3. Port or recreate the retry tests, especially:
   - transient error retries
   - non-transient errors do not retry
   - `CancelledError` is preserved

Review caution:

1. The upstream transient detection is string-marker based; acceptable as an initial baseline, but we may later want provider-specific error classification
2. Prefer an adapted merge over blind cherry-pick so we can keep the behavior aligned with the backend-only branch

### `6d3a0ab` reviewed on 2026-03-24

Decision:

1. Recommend taking the payload-validation part
2. Treat raw-archive fallback as a policy choice, not an automatic must-merge
3. If adopted, merge in adapted form

Reasoning:

1. Requiring `history_entry` and `memory_update` to exist and be non-null/non-empty is a strong improvement
2. This protects persistent memory from malformed or partial tool-call payloads
3. That fits the agent-brain direction very well because memory quality matters more than silent success
4. The raw-archive fallback is useful as a resilience mechanism for long-running systems, but it also bakes in current file-memory assumptions
5. Since this repo is moving toward modular memory backends, raw-archive should be framed as a temporary compatibility fallback, not the future contract

Recommended adoption shape:

1. Add strict validation for `save_memory` payload shape and required fields
2. Reuse normalization helpers for string/list/dict argument handling
3. Keep failure accounting separate from long-term backend contracts
4. If we adopt raw-archive:
   - make it explicitly file-backend-specific
   - document it as degraded compatibility behavior
   - avoid letting it define future `MemoryBackend` semantics

Suggested split for implementation:

1. Safe-to-adopt now:
   - payload presence checks
   - null / empty checks
   - normalized serialization of values
2. Needs policy decision:
   - consecutive-failure counter
   - automatic raw append to `HISTORY.md`

### `4f77b93` reviewed on 2026-03-24

Decision:

1. Recommend the behavior
2. Do not treat this as an isolated cherry-pick
3. Fold it into the same implementation pass as provider retry + memory hardening

Reasoning:

1. Some providers reject forced function-style `tool_choice`, especially in certain reasoning/thinking modes
2. Retrying once with `tool_choice="auto"` is a pragmatic compatibility fallback for memory consolidation
3. This is valuable for the current repo because memory writes should degrade gracefully across providers
4. However, this commit depends on provider-layer support for passing `tool_choice` through retry paths
5. In practice, this means it should be implemented together with provider API cleanup, not as a standalone patch

Implementation note:

1. Current provider interfaces in this branch do not yet expose `tool_choice` in a general way
2. If we adopt this behavior, we should likely generalize provider chat kwargs rather than adding one-off memory-only plumbing
3. This commit is partially overlapped by `6d3a0ab`, which includes the same fallback logic plus stricter payload validation

Recommended adoption shape:

1. Keep the fallback behavior
2. Implement it during the broader provider/memory pass
3. Prefer a generalized provider request path over commit-by-commit patching

### `411b059` reviewed on 2026-03-24

Decision:

1. The design idea is good
2. Lower urgency for the current branch than the runtime and memory commits
3. If adopted, implement selectively rather than copying the upstream shape

Reasoning:

1. The valuable part is replacing implicit control flow via magic output tokens with an explicit post-run decision step
2. That fits the agent-brain direction because it makes background-task notification policy more explicit and auditable
3. However, this branch no longer carries the `<SILENT_OK>` pattern, so the cleanup value is much smaller than it was upstream
4. The new `evaluate_response()` helper introduces an extra LLM gate, which is useful but also adds cost, latency, and another place where policy can drift
5. For the current roadmap, this looks more like a later control/policy enhancement than an immediate merge requirement

Recommended adoption shape:

1. Keep the idea as a candidate for background-task notification policy
2. If implemented, start with cron / heartbeat only
3. Consider whether part of the decision can be rule-based before adding an LLM evaluator
4. Do not prioritize this ahead of provider stability, memory robustness, or tool boundary work

Important boundary:

1. This kind of post-run evaluator should only decide whether a completed result is worth notifying to the user
2. It must not be treated as a substitute for pre-execution approval or safety gating
3. Irreversible or side-effecting actions still require execution-time authorization before they run

### `a1241ee` and `40fad91` reviewed on 2026-03-24

Decision:

1. Recommend the MCP tool-filtering capability
2. Prefer the finalized semantics from `a1241ee`
3. Treat `40fad91` as the precursor, not the target state

Reasoning:

1. These commits improve tool-boundary control by letting one MCP server expose only a selected subset of tools
2. That aligns strongly with the agent-brain direction because tool exposure policy is part of runtime trust and control
3. `a1241ee` is the more complete version:
   - supports raw MCP tool names and wrapped nanobot names
   - makes `["*"]` mean all tools
   - makes `[]` mean no tools
   - warns when configured tool names do not match anything
4. The current branch registers every MCP tool from a server, which is simple but too coarse for long-term policy control

Recommended adoption shape:

1. Adopt the `enabled_tools` / `enabledTools` filtering concept
2. Use the clarified semantics from `a1241ee`, not just the earlier subset implementation from `40fad91`
3. Keep this as part of the broader tool-boundary / trust-control workstream

Implementation caution:

1. This is mainly configuration and registration logic, so the merge risk is lower than provider or memory work
2. If implemented, keep the behavior explicit in docs and tests because configuration ambiguity here can become a silent security footgun

### `214693c` reviewed on 2026-03-24

Decision:

1. Recommend selective adoption, not full commit-level merge
2. Several changes fit the agent-brain direction well
3. Some parts are more UX-oriented and lower priority

Reasoning:

1. The strongest value here is improved tool-runtime ergonomics and safer tool usage, not channel/product surface
2. The most relevant upgrades are:
   - `read_file` pagination with line numbers and offset/limit
   - `edit_file` fallback matching and optional `replace_all`
   - `list_dir` recursion with ignored-noise directories and capped output
   - `exec` timeout override and stronger absolute/home-path detection under workspace restriction
3. These changes improve the quality of tool interaction for long-running agent workflows and make tool behavior more controllable
4. However, this is a broad tool UX bundle, and not every part needs to land at once

Recommended adoption priority inside this commit:

1. High value:
   - stronger shell path guard behavior
   - `read_file` pagination / line-numbered slices
   - `edit_file` fallback matching improvements
2. Medium value:
   - `list_dir` recursive mode and ignore list
   - `exec` head+tail truncation and per-call timeout override
3. Lower urgency:
   - output formatting polish that does not materially affect safety or control

Implementation caution:

1. The commit is large and mixes core improvements with UX improvements, so it is a poor direct cherry-pick candidate
2. Prefer splitting adoption by tool capability rather than by upstream commit boundary

### `62ccda4` reviewed on 2026-03-24

Decision:

1. Strongly agree with the direction
2. Do not recommend direct commit-level merge
3. Recommend selective adoption of the architectural pieces

Reasoning:

1. The most important improvement is not merely "token-based" behavior; it is the extraction of consolidation policy into `MemoryConsolidator`
2. That separation fits the agent-brain direction well because it reduces `AgentLoop` responsibility and makes memory policy more modular
3. Token-budget-based consolidation is also conceptually better than message-count-based behavior for long-running agents
4. However, the commit is large and still tightly coupled to the current file-based memory implementation and current session model
5. Since this repo is already planning a broader `MemoryBackend` / `ContextAssembler` modularization, this commit should be treated as an intermediate stepping stone, not the final architecture

Best parts to adopt:

1. Move consolidation policy out of `AgentLoop` into a dedicated component
2. Use token-based prompt sizing as the trigger signal instead of message count
3. Consolidate at safe user-turn boundaries rather than arbitrary slices
4. Add tests that verify preflight consolidation and repeated consolidation rounds

Parts to treat carefully:

1. Current implementation still assumes the existing session storage shape and file-memory behavior
2. The exact threshold policy (`context_window_tokens`, target at half-window, max rounds) should be reviewed rather than accepted as final
3. Avoid letting this intermediate consolidator API become the permanent memory abstraction if `MemoryBackend` work is coming soon

Implementation recommendation:

1. Reuse the design direction and tests
2. Adapt the component boundary to the repo's planned modular memory architecture
3. Prefer gradual extraction over a large direct port

### `71d90de` reviewed on 2026-03-24

Decision:

1. Useful capability, but not urgent for the current branch
2. Adopt only if web freshness / routing becomes an active near-term focus
3. Prefer selective adoption over direct merge

Reasoning:

1. This commit turns `web_search` from a Brave-specific implementation into a small provider abstraction with fallback behavior
2. That aligns with the repo's "dual-thinking / freshness gate" ideas, because freshness lookup may need a configurable backend
3. The tests and provider-dispatch structure are solid and would make future web-policy work easier
4. However, this is still a supporting capability, not core brain runtime architecture
5. It also adds config surface, fallback policy, and an extra dependency, so it should be adopted when the roadmap actually needs it

Best parts to adopt if needed:

1. `WebSearchConfig` provider abstraction
2. provider dispatch registry / pluggable search backend pattern
3. missing-credential fallback tests and explicit error handling
4. URL validation for self-hosted search backends

Current recommendation:

1. Keep as a candidate
2. Revisit when implementing dual-thinking freshness routing, local judge allowlists, or web-policy controls

### `ab087ed` reviewed on 2026-03-24

Decision:

1. Low current priority for this branch
2. Keep as future-facing provider infrastructure
3. Do not prioritize for immediate merge work

Reasoning:

1. This commit mainly expands provider registry coverage and improves local-provider auto-detection
2. That can be useful later for local fast-mode / dual-thinking experiments
3. But it does not materially advance the current core goals of memory modularity, runtime stability, tool boundaries, or safety control
4. It also carries more provider-surface expansion, which is exactly the kind of breadth this branch is currently trying not to optimize for first

Recommended stance:

1. Keep it on the radar for future provider-routing work
2. Revisit when local-model experimentation becomes an active roadmap item
3. Do not include it in the first implementation batch
