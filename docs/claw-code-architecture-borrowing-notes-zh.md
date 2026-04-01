# Claw Code 架构借鉴笔记

状态：草稿  
日期：2026-03-31  
目的：记录本地 `claw-code` 仓库中哪些架构思路值得借鉴到 nanobot，哪些不值得直接照搬。

## 1. 范围

本说明基于本地仓库：

- `/Users/wenjielei/Projects/claw/claw-code`

本次评审观察的分支：

- `dev/rust`

本次评审观察的提交：

- `9ade3a70d70ae690ae15d3c8f1de7e6d03d87a2a`

一个重要前提：

- 这个仓库现在仍然有两种身份：
  - 一个 Python `src/` 树，更像 porting/parity 工作台
  - 一个 Rust `rust/` workspace，更像真正的 runtime/product 主线
- 对 nanobot 来说，Rust 这条线更有参考价值。

## 2. 总体结论

`claw-code` 最值得借鉴的，不是某个单独的实现细节，而是一种整体工程取向：

1. 让 runtime kernel 保持收敛；
2. 让 CLI 和展示层留在 kernel 外面；
3. 让 tools、API 访问、commands、permissions 都成为显式层；
4. 不要让主 loop 重新变成“所有逻辑最后都塞进去”的地方。

这和 nanobot 当前的方向是兼容的，而且会强化它。

## 3. 值得借鉴的地方

## 3.1 清晰的 Runtime 分层

相关文件：

- `/Users/wenjielei/Projects/claw/claw-code/rust/crates/rusty-claude-cli/src/main.rs`
- `/Users/wenjielei/Projects/claw/claw-code/rust/crates/runtime/src/lib.rs`
- `/Users/wenjielei/Projects/claw/claw-code/rust/crates/tools/src/lib.rs`
- `/Users/wenjielei/Projects/claw/claw-code/rust/crates/api/src/lib.rs`
- `/Users/wenjielei/Projects/claw/claw-code/rust/crates/commands/src/lib.rs`

好的模式：

- `rusty-claude-cli` 是 shell 和 UX 层。
- `runtime` 是内核。
- `api` 负责模型传输和 streaming。
- `tools` 负责 tool spec 和执行。
- `commands` 负责 slash commands。

为什么这对 nanobot 有用：

- 它强化了我们已经开始走的方向：
  - `runner` 和 `loop` 不应该再吸收 transport、CLI、tool inventory 或 rendering 逻辑。
- 它能更早回答一个关键问题：
  - “这个新逻辑应该放在哪里？”
  - 从而避免它不小心重新落回 `AgentLoop`。

借鉴建议：

- 继续把 nanobot runtime 当成一个收敛的 kernel。
- 继续把 CLI、transport、presentation 逻辑放在 kernel 外。
- 后面新增能力时，先判断它属于：
  - runtime/kernel
  - transport
  - tools
  - commands/control surface

## 3.2 显式的 Conversation Runtime 对象

相关文件：

- `/Users/wenjielei/Projects/claw/claw-code/rust/crates/runtime/src/conversation.rs`

好的模式：

- `ConversationRuntime` 是一个命名清晰的核心对象。
- 它拥有 turn loop。
- 它依赖明确的接口，例如：
  - `ApiClient`
  - `ToolExecutor`
  - `PermissionPolicy`

为什么这对 nanobot 有用：

- nanobot 已经往这个方向走了，现有主干包括：
  - `AgentRunner`
  - `AgentLoop`
  - `SessionStore`
  - `MemoryBackend`
  - `MemoryQueryPlanner`
  - `ContextAssembler`
- 这说明主 runtime 应该负责协调接口，而不是自己吞下所有细节。

借鉴建议：

- 把当前 nanobot 的 `runner + loop + contracts` 继续视为正确的长期形态。
- 不要再把它重新塌回 helper-heavy 的 CLI glue 或大而杂的拼装模块。

## 3.3 Tool Registry / Execution Registry / Permission Context

相关文件：

- `/Users/wenjielei/Projects/claw/claw-code/src/execution_registry.py`
- `/Users/wenjielei/Projects/claw/claw-code/src/tool_pool.py`
- `/Users/wenjielei/Projects/claw/claw-code/src/permissions.py`

好的模式：

- 有显式的 executable surface registry。
- 有显式的 tool pool 组装步骤。
- 有显式的 permission context 对象。

为什么这对 nanobot 有用：

- 我们已经有 tool execution、permission 概念、runtime assembly，但边界还分散在：
  - tool definitions
  - CLI/runtime builder
  - loop/runner 决策
- 更清晰的 registry 层会帮助：
  - tool discoverability
  - mode-specific 的 tool restriction
  - 未来的 permission/policy 检查
  - active runtime surface 的测试和观测

借鉴建议：

- 引入或加强：
  - tool registry abstraction
  - runtime permission context abstraction
  - 可观测的 runtime surface report/manifest

这里不需要一上来做成大子系统，先有一个薄 registry 就够了。

## 3.4 把 Transcript 和 Persisted Session 分开思考

相关文件：

- `/Users/wenjielei/Projects/claw/claw-code/src/transcript.py`
- `/Users/wenjielei/Projects/claw/claw-code/src/session_store.py`

好的模式：

- `TranscriptStore` 被建模成 runtime log/replay 对象。
- `StoredSession` 被建模成 persistence。
- 两者相关，但不是同一回事。

为什么这对 nanobot 有用：

- nanobot 现在的 `SessionStore` 同时承担了：
  - active L1 conversation state
  - persisted storage
- 我们已经识别到 session persistence 持续增长、整文件重写效率低的问题。
- 这种分离给了我们一个更干净的思考框架：
  - active transcript
  - persisted session
  - archived/compacted history

借鉴建议：

- 现在不要把它升级成一次大重构。
- 但要把它保留为未来设计方向：
  - transcript 作为 active runtime surface
  - session persistence 作为 storage
  - memory backend 作为 derived/long-term memory

这很可能比让一个对象同时拥有这三者更健康。

## 3.5 把 Runtime Modes 作为显式模块

相关文件：

- `/Users/wenjielei/Projects/claw/claw-code/src/remote_runtime.py`
- `/Users/wenjielei/Projects/claw/claw-code/src/direct_modes.py`

好的模式：

- 不同 runtime modes 被拆成独立模块。
- 核心 loop 不是所有执行变体的收纳箱。

为什么这对 nanobot 有用：

- nanobot 已经开始出现 mode 压力：
  - direct mode
  - transport-driven mode
  - cron/background mode
  - private/incognito mode
  - 未来的 isolated execution mode

借鉴建议：

- 继续把 execution modes 分离成专门的 runtime module 或 policy。
- 不要让 `AgentLoop` 再次对每种 transport 或 execution variant 负责。

## 3.6 把 Runtime Capabilities 当成一级模块

相关文件：

- `/Users/wenjielei/Projects/claw/claw-code/rust/crates/runtime/src/compact.rs`
- `/Users/wenjielei/Projects/claw/claw-code/rust/crates/runtime/src/prompt.rs`
- `/Users/wenjielei/Projects/claw/claw-code/rust/crates/runtime/src/permissions.rs`
- `/Users/wenjielei/Projects/claw/claw-code/rust/crates/runtime/src/hooks.rs`
- `/Users/wenjielei/Projects/claw/claw-code/rust/crates/runtime/src/mcp.rs`

好的模式：

- compaction、prompt assembly、permissions、hooks、MCP 都是有名字的 runtime 模块。
- 它们被当成真实架构，而不是散落在各处的 helper。

为什么这对 nanobot 有用：

- 这和 nanobot 已经在做的方向是吻合的：
  - memory coordination
  - context assembly
  - session store
  - MCP manager
- 它隐含一个很好用的规则：
  - 如果一个能力足够重要，会持续影响多轮 runtime 行为，那它很可能就应该成为命名明确的模块，而不是隐藏在 utility 逻辑里。

借鉴建议：

- 继续把重复出现的 runtime concern 升级成命名明确的模块：
  - prompt loading
  - transcript/session persistence
  - permission/safety policy
  - compaction/consolidation policy
  - runtime mode handling

## 4. 不值得直接照搬的地方

## 4.1 Python `src/` 树不适合作为 Runtime 模板

原因：

- 它作为 mirror/parity workspace 很有价值。
- 但它不是生产级 runtime 的最佳例子。
- 很多模块更偏 manifest extraction、parity reporting、summary simulation。

结论：

- 可以借鉴其中的想法。
- 但不要把它当作 nanobot 的直接 runtime blueprint。

## 4.2 双重身份的仓库形态

原因：

- `claw-code` 现在要求读者同时持有：
  - Python porting workspace
  - Rust runtime workspace
- 这会增加认知成本，也会削弱 repo identity。

结论：

- nanobot 应该继续保持更紧的 identity：
  - agent brain backend/runtime
- 避免未来变成一半 research harness、一半 product runtime、一半 parity lab 的混合状态。

## 4.3 一个过于肥大的 Runtime Crate/Module

原因：

- 即使是 Rust 这边，`runtime` crate 其实也还是比较宽。
- 它同时拥有 prompt、config、compaction、permissions、hooks、MCP、session、remote、usage 等等。

结论：

- 可以借鉴它和 CLI、tools 的分层。
- 但不要把“一个大 runtime 模块”当成最终理想形态。

## 5. 对 Nanobot 的具体建议

下面这些，是我觉得最现实、最值得借鉴到 nanobot 的动作。

## 建议 1：加强 Tool Registry 和 Permission Context

为什么现在值得做：

- 风险低。
- 和现有 modular-core 路线一致。
- 能让以后 tool policy 和 safety 相关工作更清楚。

怎么做：

1. 引入更显式的 runtime tool registry abstraction。
2. 让 permission context 成为命名明确的 runtime 对象，而不是 mostly implicit config wiring。
3. 让 active tool surface 可以被调试和观测。

预期价值：

- 更容易推理当前 tool availability 和 safety。
- 更容易支持 mode-specific 的 tool restriction。

## 建议 2：继续在概念上区分 Transcript、Session Persistence 和 Memory

为什么现在值得做：

- nanobot 已经有这方面的压力：
  - session 文件持续增长
  - 整份 session 重写效率低
  - memory 和 session 的语义不同

怎么做：

1. 当前阶段继续保留 `SessionStore` 作为 L1 owner。
2. 但要明确区分：
   - active transcript
   - persisted session
   - long-term memory backend
3. 把这个区分作为未来 session persistence 改造的指导原则。

预期价值：

- 为 compaction 和 storage redesign 提供更干净的长期路径。
- 避免 exact transcript 和 derived memory 混在一起。

## 建议 3：继续把 Execution Modes 当成独立 Runtime Policy

为什么现在值得做：

- nanobot 已经有：
  - direct path
  - bus/transport path
  - cron/background path
  - 未来的 isolated/private path 压力

怎么做：

1. 保持 mode-specific logic 在 `AgentLoop` 外面。
2. 让 mode differences 在 runtime assembly 或 policy object 中显式化。
3. 尽量避免在 core loop 里做 channel/transport 特判。

预期价值：

- 防止 `AgentLoop` 再次变成多用途大调度器。

## 建议 4：把 Prompt、Permissions、Compaction 继续当成正式 Runtime 子系统

为什么现在值得做：

- nanobot 已经为 modularity 投入了不少。
- 这些都是持续出现的横切关注点。

怎么做：

1. 继续 prompt separation 工作。
2. 继续 session persistence 和 compaction 设计工作。
3. 继续把 safety/permission logic 放在模块层，而不是重新嵌进 tools 或 loop glue。

预期价值：

- 更好的可调试性。
- 更好的后端扩展性。

## 6. 推荐借鉴顺序

如果按现实执行顺序来排，而不是按理论漂亮程度来排：

1. Tool registry + permission context 清理
2. Prompt/runtime capability modularization
3. Transcript/session persistence 的概念分离
4. 当 private/isolated execution 真正进入主线时，再加强 mode separation

## 7. 最终判断

`claw-code` 值得研究的主要是它的架构直觉，而不是直接抄代码。

最强的几个教训是：

1. runtime 和 CLI 应该分开；
2. commands 和 tools 应该是显式 surface；
3. transcript/session/memory 不应该被随意混为一谈；
4. execution mode 应该被建模，而不是临时塞进主 loop。

这些结论和 nanobot 当前方向是兼容的，应该用来强化当前路线，而不是把路线带偏。
