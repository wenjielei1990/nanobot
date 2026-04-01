# Claw Code Architecture Borrowing Notes

Status: Draft  
Date: 2026-03-31  
Purpose: Record which architecture ideas from the local `claw-code` checkout are worth borrowing into nanobot, and which ones are not.

## 1. Scope

This note is based on the local repository at:

- `/Users/wenjielei/Projects/claw/claw-code`

Observed branch during review:

- `dev/rust`

Observed commit:

- `9ade3a70d70ae690ae15d3c8f1de7e6d03d87a2a`

Important caveat:

- The repository still has two identities:
  - a Python `src/` tree that behaves like a porting/parity workspace
  - a Rust `rust/` workspace that behaves like the real runtime/product direction
- The Rust side is the more relevant reference for nanobot.

## 2. High-Level Takeaway

The most valuable lesson from `claw-code` is not any single implementation detail. The main lesson is:

1. keep the runtime kernel narrow,
2. keep CLI and presentation outside the kernel,
3. keep tools, API access, commands, and permissions as explicit layers,
4. avoid letting the main loop become the place where everything lives.

This fits nanobot's current direction well.

## 3. What Is Worth Borrowing

## 3.1 Clear Runtime Layering

Relevant files:

- `/Users/wenjielei/Projects/claw/claw-code/rust/crates/rusty-claude-cli/src/main.rs`
- `/Users/wenjielei/Projects/claw/claw-code/rust/crates/runtime/src/lib.rs`
- `/Users/wenjielei/Projects/claw/claw-code/rust/crates/tools/src/lib.rs`
- `/Users/wenjielei/Projects/claw/claw-code/rust/crates/api/src/lib.rs`
- `/Users/wenjielei/Projects/claw/claw-code/rust/crates/commands/src/lib.rs`

Good pattern:

- `rusty-claude-cli` is the shell and UX surface.
- `runtime` is the kernel.
- `api` is model transport and streaming.
- `tools` owns tool specs and execution.
- `commands` owns slash commands.

Why this is useful for nanobot:

- It reinforces the path we already started:
  - `runner` and `loop` should not absorb transport, CLI, tool inventory, or rendering concerns.
- It gives a clear answer to "where should new logic go?" before it accidentally lands in `AgentLoop`.

Borrowing recommendation:

- Continue treating nanobot runtime as a narrow kernel.
- Keep CLI, transport, and presentation logic outside the kernel.
- When adding future capabilities, first ask whether they belong to:
  - runtime/kernel
  - transport
  - tools
  - commands/control surface

## 3.2 Explicit Conversation Runtime Object

Relevant file:

- `/Users/wenjielei/Projects/claw/claw-code/rust/crates/runtime/src/conversation.rs`

Good pattern:

- `ConversationRuntime` is a clearly named core object.
- It owns the turn loop.
- It depends on interfaces such as:
  - `ApiClient`
  - `ToolExecutor`
  - `PermissionPolicy`

Why this is useful for nanobot:

- Nanobot already moved in this direction with:
  - `AgentRunner`
  - `AgentLoop`
  - `SessionStore`
  - `MemoryBackend`
  - `MemoryQueryPlanner`
  - `ContextAssembler`
- This reinforces the idea that the main runtime should coordinate interfaces, not own every detail.

Borrowing recommendation:

- Treat the current nanobot `runner + loop + contracts` structure as the right long-term shape.
- Avoid collapsing it back into helper-heavy CLI code or large glue modules.

## 3.3 Tool Registry / Execution Registry / Permission Context

Relevant files:

- `/Users/wenjielei/Projects/claw/claw-code/src/execution_registry.py`
- `/Users/wenjielei/Projects/claw/claw-code/src/tool_pool.py`
- `/Users/wenjielei/Projects/claw/claw-code/src/permissions.py`

Good pattern:

- There is an explicit registry object for executable surfaces.
- There is an explicit tool pool assembly step.
- There is an explicit permission context object.

Why this is useful for nanobot:

- We already have tool execution, permission concepts, and runtime assembly, but some of the boundaries are still distributed across:
  - tool definitions
  - CLI/runtime builder
  - loop/runner decisions
- A clearer registry layer would help with:
  - tool discoverability
  - per-mode tool restrictions
  - future permission and policy inspection
  - testing the active runtime surface

Borrowing recommendation:

- Introduce or strengthen:
  - a tool registry abstraction
  - a runtime permission context abstraction
  - a runtime surface report or manifest for observability

This does not need to become a giant subsystem immediately. A thin registry is enough.

## 3.4 Separate Transcript Thinking from Persisted Session Thinking

Relevant files:

- `/Users/wenjielei/Projects/claw/claw-code/src/transcript.py`
- `/Users/wenjielei/Projects/claw/claw-code/src/session_store.py`

Good pattern:

- `TranscriptStore` is modeled as a runtime log/replay object.
- `StoredSession` is modeled as persistence.
- These are related, but not the same thing.

Why this is useful for nanobot:

- Nanobot currently uses `SessionStore` to carry both:
  - active L1 conversation state
  - persisted storage
- We already identified session persistence growth and rewrite inefficiency as future concerns.
- This separation gives us a way to think more cleanly about:
  - active transcript
  - persisted session
  - archived/compacted history

Borrowing recommendation:

- Do not merge this into a giant new refactor now.
- Keep it as a future design direction:
  - transcript as active runtime surface
  - session persistence as storage
  - memory backend as derived/long-term memory

This is likely a better long-term shape than letting one object own all three.

## 3.5 Runtime Modes as Explicit Modules

Relevant files:

- `/Users/wenjielei/Projects/claw/claw-code/src/remote_runtime.py`
- `/Users/wenjielei/Projects/claw/claw-code/src/direct_modes.py`

Good pattern:

- Different runtime modes are separated into their own modules.
- The core loop is not the dumping ground for every execution variant.

Why this is useful for nanobot:

- Nanobot already has mode pressure building around:
  - direct mode
  - transport-driven mode
  - cron/background mode
  - private/incognito mode
  - future isolated execution modes

Borrowing recommendation:

- Continue separating execution modes into dedicated runtime modules or policies.
- Do not let `AgentLoop` become responsible for every transport or execution variant.

## 3.6 Runtime Capabilities as First-Class Modules

Relevant files:

- `/Users/wenjielei/Projects/claw/claw-code/rust/crates/runtime/src/compact.rs`
- `/Users/wenjielei/Projects/claw/claw-code/rust/crates/runtime/src/prompt.rs`
- `/Users/wenjielei/Projects/claw/claw-code/rust/crates/runtime/src/permissions.rs`
- `/Users/wenjielei/Projects/claw/claw-code/rust/crates/runtime/src/hooks.rs`
- `/Users/wenjielei/Projects/claw/claw-code/rust/crates/runtime/src/mcp.rs`

Good pattern:

- Compaction, prompt assembly, permissions, hooks, and MCP are named runtime modules.
- They are treated as real architecture, not as scattered helpers.

Why this is useful for nanobot:

- This matches where nanobot is already heading with:
  - memory coordination
  - context assembly
  - session store
  - MCP manager
- It suggests a useful rule:
  - if a capability is important enough to affect runtime behavior across many turns, it should probably become a named module rather than hidden utility logic.

Borrowing recommendation:

- Continue turning repeated runtime concerns into named modules:
  - prompt loading
  - transcript/session persistence
  - permission/safety policy
  - compaction/consolidation policy
  - runtime mode handling

## 4. What Is Not Worth Borrowing Directly

## 4.1 The Python `src/` Tree as a Runtime Template

Why not:

- It is useful as a mirror/parity workspace.
- It is not the best example of a clean production runtime.
- Many modules are oriented around manifest extraction, parity reporting, and summarized simulation.

Conclusion:

- Borrow ideas from it.
- Do not use it as the direct runtime blueprint for nanobot.

## 4.2 Dual-Identity Repository Shape

Why not:

- `claw-code` currently asks the reader to hold both:
  - Python porting workspace
  - Rust runtime workspace
- That increases cognitive load and weakens repo identity.

Conclusion:

- Nanobot should keep its identity tighter:
  - agent brain backend/runtime
- Avoid a future state where the repo becomes half research harness, half product runtime, half parity lab.

## 4.3 A Single Very Fat Runtime Crate/Module

Why not:

- Even the Rust `runtime` crate is still fairly broad.
- It owns prompt, config, compaction, permissions, hooks, MCP, session, remote, usage, and more.

Conclusion:

- Borrow the separation from CLI and tools.
- Do not treat one large runtime module as the final ideal.

## 5. Concrete Recommendations For Nanobot

These are the most realistic borrowing moves for nanobot.

## Recommendation 1: Strengthen Tool Registry and Permission Context

Why now:

- This is low-risk.
- It fits the existing modular-core direction.
- It makes future tool policy and safety work cleaner.

What to do:

1. Introduce a more explicit runtime tool registry abstraction.
2. Make permission context a named runtime object rather than mostly implicit config wiring.
3. Expose the active tool surface in a debuggable form.

Expected value:

- Easier reasoning about tool availability and safety.
- Easier future support for mode-specific tool restrictions.

## Recommendation 2: Keep Transcript, Session Persistence, and Memory Conceptually Separate

Why now:

- This is already pressure-building in nanobot:
  - session files grow indefinitely
  - whole session rewrites are inefficient
  - memory and session roles are different

What to do:

1. Keep `SessionStore` as the L1 owner for now.
2. Preserve the distinction between:
   - active transcript
   - persisted session
   - long-term memory backend
3. Use this separation as a guide for future session persistence redesign.

Expected value:

- Cleaner long-term path for compaction and storage redesign.
- Avoids conflating exact transcript with derived memory.

## Recommendation 3: Continue Treating Execution Modes as Distinct Runtime Policies

Why now:

- Nanobot already has:
  - direct path
  - bus/transport path
  - cron/background path
  - future isolated/private path pressure

What to do:

1. Keep mode-specific logic outside `AgentLoop`.
2. Make mode differences explicit in runtime assembly or policy objects.
3. Avoid channel or transport special-casing inside the core loop whenever possible.

Expected value:

- Prevents `AgentLoop` from growing back into a multipurpose dispatcher.

## Recommendation 4: Keep Prompt, Permissions, and Compaction as Named Runtime Subsystems

Why now:

- Nanobot has already invested in modularity.
- These are recurring cross-cutting concerns.

What to do:

1. Continue prompt separation work.
2. Continue session persistence and compaction design work.
3. Keep safety/permission logic modular instead of embedding it into tools or loop glue.

Expected value:

- Better debuggability.
- Better future backend extensibility.

## 6. Recommended Borrowing Order

If we want a practical order rather than a theoretical one:

1. Tool registry + permission context cleanup
2. Prompt/runtime capability modularization
3. Transcript/session persistence conceptual separation
4. Stronger mode separation if and when private/isolated execution becomes active work

## 7. Final Judgment

`claw-code` is worth studying primarily for its architectural instincts, not for direct code copying.

The strongest lessons are:

1. runtime and CLI should be separate,
2. commands and tools should be explicit surfaces,
3. transcript/session/memory should not be casually conflated,
4. execution modes should be modeled, not improvised inside the main loop.

Those lessons are compatible with nanobot's current direction and should reinforce it rather than redirect it.
