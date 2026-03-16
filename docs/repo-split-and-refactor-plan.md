# Nanobot Backend-Only Fast Refactor Plan

Status: Draft  
Audience: Maintainers / Core contributors  
Purpose: Fast execution plan to keep this repo backend-only and focused on agent core.

## 1. Objective

This repository keeps only backend core capabilities:

1. agent core
2. CLI
3. WebSocket interface

Everything else is removed from this repo for now:

1. frontend/web app code
2. chat channel integrations (including Telegram)

## 2. Scope

## 2.1 In Scope

1. Keep `CLI` as local-first interface.
2. Keep `WebSocket` as integration interface.
3. Keep session/memory/tool core behavior stable.
4. Validate WebSocket behavior through unit tests.

## 2.2 Out of Scope

1. Frontend repo implementation details.
2. Voice feature implementation.
3. Multi-agent redesign.

## 3. Target Repo Shape

After refactor, this repo should contain:

1. `nanobot/agent/**`
2. `nanobot/session/**`
3. `nanobot/transport/**` (WebSocket contracts/gateway)
4. `nanobot/cli/**`
5. core config + providers + tests

This repo should not contain:

1. channel adapter runtime code
2. frontend runtime code

## 4. Contract Governance (Backend as Source of Truth)

To keep backend/frontend behavior aligned after repo split:

1. Backend owns the only protocol source (`transport` contract schema/types).
2. Frontend must consume generated protocol SDK/types; no hand-written duplicate event models.
3. Every WS payload includes `protocol_version`.

## 4.1 Versioning Rules (SemVer)

1. `patch`: docs/non-behavioral fixes.
2. `minor`: additive compatible changes (new optional fields/events).
3. `major`: breaking changes (remove/rename/required-field changes).

Compatibility policy:

1. backend should support at least current major and previous major during migration window.
2. unknown optional fields must be ignored safely by clients.

## 4.2 Handshake and Runtime Compatibility

1. client sends protocol version in `session.start`.
2. server returns accepted/unsupported result in structured envelope.
3. incompatible versions fail fast with stable error codes.

## 4.3 CI and Drift Prevention

Backend CI:

1. schema validation tests for inbound/outbound payloads.
2. golden serialization/deserialization tests.
3. compatibility checks against previous supported versions.

Frontend CI (in frontend repo):

1. compile and test against published protocol package.
2. fail build if protocol package is outdated.

## 4.4 Change and Release Flow

1. update protocol schema/contracts in backend repo.
2. generate and publish protocol artifacts (Python + TypeScript).
3. upgrade frontend to new protocol package.
4. release backend/frontend with explicit compatibility notes.

## 5. Fast Execution Plan (3 PRs)

Execute in order, keep each PR independently releasable.

## PR1: Backend Scope Cut

Goal:

1. remove frontend artifacts and references
2. remove non-core channel runtime paths

Changes:

1. delete frontend directories/files in this repo
2. delete channel adapter code paths (including Telegram)
3. simplify startup/runtime entry points to `CLI + WS`
4. clean README quickstart to backend-only commands

Done when:

1. repo has no frontend code
2. repo has no chat adapter runtime code
3. CLI and WS start normally

## PR2: Config/Dependency Simplification

Goal:

1. remove channel-oriented config/dependency burden
2. keep old config load path reasonably safe

Changes:

1. trim `channels` config surface from schema/loader
2. remove obsolete dependencies from `pyproject.toml`
3. add lightweight config migration/warnings for removed fields

Done when:

1. default install is backend-minimal
2. stale channel config does not crash startup

## PR3: Stabilization and Docs

Goal:

1. lock backend-only behavior with tests and docs

Changes:

1. add/keep WS contract + gateway unit tests
2. add CLI smoke tests for direct and WS paths
3. add migration guide: old chat-channel users -> WS clients
4. finalize backend-only README
5. document protocol version policy and compatibility matrix entry format

Done when:

1. tests cover core backend interfaces (`CLI + WS`)
2. migration path is documented
3. protocol governance rules are documented and testable

## 6. Test Strategy

Focus on high-signal tests only for fast progress:

1. WebSocket contract validation tests
2. WebSocket gateway routing/heartbeat tests
3. CLI direct-flow smoke test
4. session/memory regression tests (existing behavior unchanged)

Test placement policy:

1. new unit tests go under `nanobot/**` (colocated target)

## 7. Risks and Mitigations

1. Risk: hidden imports still depend on removed channels.
   - Mitigation: run full import smoke + targeted unit tests after PR1.
2. Risk: users with old config fail at startup.
   - Mitigation: tolerant config migration with warnings in PR2.
3. Risk: docs drift from actual runtime.
   - Mitigation: PR3 docs finalized only after tests pass.
4. Risk: backend/frontend protocol drift after split.
   - Mitigation: backend source-of-truth + generated SDK + CI compatibility checks.

## 8. Rollback

1. Keep PRs small and isolated.
2. If regression appears, rollback latest PR first.
3. Preserve WS contracts/tests as stable baseline.

## 9. Immediate Next Action

1. Execute PR1 (Backend Scope Cut) first.
