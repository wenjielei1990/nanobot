# Agent Instance Isolation and Private Mode Design

Status: Draft  
Audience: Maintainers / Core contributors  
Purpose: Summarize design direction discussed on 2026-03-26 around agent instance boundaries, sandboxing, multi-agent communication, and private mode.

## 1. Background

As the repo shifts toward an `agent brain / backend runtime` direction, instance boundaries become more important than channel breadth.

We discussed four related questions:

1. How should `code`, `config`, `workspace`, and runtime state be separated?
2. How should sandbox boundaries be defined for a single agent instance?
3. How should multiple isolated agents communicate?
4. How should a private or incognito agent mode work?

## 2. Current State

The current system is already partially separated, but not fully instance-oriented yet.

### 2.1 What is already separated

1. Source code lives in repo code under `nanobot/`, `tests/`, and project metadata.
2. Config loading supports an explicit path override:
   - `load_config(config_path)` in [loader.py](/Users/wenjielei/Projects/claw/nanobot/nanobot/config/loader.py)
   - default fallback is only used when no path is supplied
3. Workspace already acts as a runtime boundary for many user-facing artifacts:
   - `AGENTS.md`
   - `HEARTBEAT.md`
   - `memory/MEMORY.md`
   - `memory/HISTORY.md`
   - `skills/`
4. `serve` supports both `--config` and `--workspace` in [commands.py](/Users/wenjielei/Projects/claw/nanobot/nanobot/cli/commands.py)

### 2.2 What is still coupled

1. Default system layout still assumes `~/.nanobot/config.json` and `~/.nanobot/workspace`
2. Some runtime state still lives inside workspace:
   - session persistence
   - cron job storage
3. Current restriction model is primarily application-level:
   - `restrict_to_workspace`
   - tool path checks
   - shell working-directory limits

This is useful for MVP safety, but it is not a hard security boundary.

## 3. Recommended Instance Model

The long-term unit of isolation should be an `agent instance`, not just a workspace.

Recommended instance structure:

```text
agent-instance/
  config/
    config.json
    policy.json
  workspace/
    AGENTS.md
    HEARTBEAT.md
    memory/
      MEMORY.md
      HISTORY.md
    skills/
    projects/
  data/
    sessions/
    cron/
    cache/
    traces/
    evals/
  quarantine/
    deleted/
  approvals/
    pending/
    receipts/
  logs/
  tmp/
```

Recommended role of each area:

1. `code`
   - repo implementation only
   - no user state
2. `config`
   - instance definition and policy
   - model/provider/tool/safety settings
   - should be versionable and explicit
3. `workspace`
   - user-facing context and editable knowledge surface
   - agent primary working area
4. `data`
   - internal runtime state
   - sessions, cron state, caches, traces, eval artifacts
5. `quarantine`
   - reversible-delete area
   - supports safer destructive actions
6. `approvals`
   - receipts for approval and audit flows
7. `logs` and `tmp`
   - runtime-owned storage, not general context surface

## 4. Sandbox and Permission Model

## 4.1 Key reality

If the agent process runs directly under the local user account, then the process theoretically inherits that user's local machine permissions.

This means:

1. Prompt rules are not a hard boundary
2. Tool-level path checks are not a hard boundary
3. `restrict_to_workspace` is an application-layer guard, not OS-level isolation

## 4.2 Recommended defense layers

### Layer 1: Tool and policy layer

Keep and strengthen:

1. `restrict_to_workspace`
2. tool allowlists
3. schema validation
4. confirmation for destructive actions
5. quarantine instead of immediate delete

This helps reduce accidental harm, but is not sufficient by itself.

### Layer 2: Process/runtime layer

Recommended medium-term controls:

1. run each agent instance under a dedicated runtime identity where possible
2. avoid exposing full host environment variables
3. avoid exposing sensitive host files by default
4. let the runtime see only the instance root plus explicitly mounted paths

### Layer 3: OS/container/VM isolation

Recommended long-term direction:

1. support containerized execution for high-risk tasks
2. use VM or stronger isolation for especially sensitive flows
3. mount only approved instance directories
4. control network access explicitly

Long-term conclusion:

1. yes, the system should eventually support container or VM based isolation
2. no, not every task must run in the strongest sandbox tier

## 4.3 Execution tiers

Recommended trust tiers:

1. `trusted_local`
   - highest capability
   - weakest hard isolation
   - best for owner-operated workflows
2. `workspace_sandbox`
   - built-in tools constrained to instance/workspace boundary
   - suitable default for many tasks
3. `container_sandbox`
   - code execution and risky tools run in a container
   - good balance for engineering tasks
4. `high_risk_isolated`
   - VM or stronger runtime isolation
   - reserved for sensitive or untrusted execution

Principle:

1. low-risk tasks optimize for flow
2. high-risk tasks optimize for hard boundaries

## 5. Multi-Agent Communication Model

If isolated agents run in separate containers or sandboxes, they should not primarily communicate by writing into a shared directory.

### 5.1 Recommended pattern

Use:

1. message broker / coordinator for communication
2. artifact store for shared data exchange

That means:

1. agent A sends a task or event to a broker
2. agent A stores large outputs in an artifact store
3. agent B receives a message with an artifact reference
4. agent B reads the referenced artifact if policy allows

### 5.2 Why not use a shared directory as the main mechanism

A shared directory is weak as a primary communication mechanism because:

1. race conditions are easy to create
2. schema evolution is implicit and fragile
3. permissions and auditing are harder
4. communication and data exchange get mixed together

Shared directories may still be useful for artifact exchange in simple local setups, but they should not become the system's main IPC model.

### 5.3 Recommended architecture

1. `Coordinator / Broker`
   - registration
   - inbox/outbox
   - dispatch
   - state tracking
   - audit
2. `Artifact Store`
   - large outputs
   - screenshots
   - logs
   - structured task outputs
3. `Shared Structured State`
   - task state
   - locks
   - approvals
   - receipts

MVP transport suggestions:

1. central WebSocket broker
2. artifact references instead of large inline payloads

Longer-term candidates:

1. Redis Streams
2. NATS
3. Postgres-backed task/audit state

## 6. Private / Incognito Agent Mode

Browser incognito mode suggests a useful model for agents as well.

Desired meaning of private mode:

1. private conversations do not affect normal long-term memory
2. private conversations do not leak into other agents or workspaces
3. private outputs are not automatically shared
4. private traces and logs are minimized
5. private mode against local agents is not the same as privacy from a cloud model provider

## 6.1 Current support level

Current architecture partially supports private isolation already:

1. separate workspaces isolate memory and session state
2. separate config and workspace paths already work in `serve`
3. a dedicated instance can avoid contaminating another instance's memory

But there is not yet a true first-class `private mode` because:

1. no explicit private session policy exists
2. no unified retention policy exists for memory/session/logging/tracing
3. no built-in rule prevents private conversations from being persisted

## 6.2 Recommended design direction

Implement privacy in two layers:

### A. Private Instance

Best first step.

Properties:

1. separate config
2. separate workspace
3. separate data directory
4. separate memory surface
5. no cross-agent sharing by default

This fits the current architecture well.

### B. Private Session

Second step, more like browser incognito.

Suggested behavior:

1. do not write `MEMORY.md`
2. do not write `HISTORY.md`
3. do not persist normal sessions
4. do not publish to shared artifact channels by default
5. minimize traces/log retention
6. clean up ephemeral data when session ends

## 6.3 Important privacy limitation

If the primary model call still goes to a cloud provider, private mode only guarantees local isolation from other agents and local state surfaces.

It does not automatically guarantee privacy from:

1. cloud inference provider visibility
2. provider-side retention policy
3. external tool backends

For stronger privacy, future options include:

1. local inference
2. local safety judge
3. reduced logging
4. provider routing policies for sensitive tasks

## 7. Recommended Next Steps

## 7.1 Near-term

1. Introduce an explicit `instance_root` concept
2. Separate `workspace_path` and `data_path`
3. Move runtime-owned state out of workspace first:
   - sessions
   - cron state
4. Add `quarantine/` for safe-delete flows

## 7.2 Medium-term

1. Define execution tiers in config/policy
2. Make high-risk execution capable of containerized isolation
3. Introduce broker-oriented multi-agent communication
4. Define artifact references and access control rules

## 7.3 Privacy roadmap

1. Support `private_instance`
2. Add `private_session`
3. Add retention policy controls for:
   - memory
   - session persistence
   - traces
   - logs
   - artifact sharing

## 8. Summary

Main conclusions from the discussion:

1. The repo already supports partial separation of config and workspace, but should evolve toward explicit instance-root structure.
2. `workspace` should be treated as user/agent working context, not as the dump location for all runtime state.
3. True permission boundaries require more than prompt rules and path checks; long-term isolation should include container or VM backed execution tiers.
4. Multi-agent systems should communicate through a broker and exchange large outputs via artifact references, not primarily through shared directories.
5. Private mode is worth building, and the current architecture is a good fit for `private instance` first, then `private session`.
