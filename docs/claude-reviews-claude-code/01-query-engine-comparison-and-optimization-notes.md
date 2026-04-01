# QueryEngine 对照与 Nanobot 优化方向

状态：草稿  
日期：2026-03-31  
来源：

- `/Users/wenjielei/Projects/claw/claude-reviews-claude/architecture/01-query-engine.md`

目的：

- 对照 Claude Code `QueryEngine` 解读和当前 nanobot 架构
- 识别 nanobot 已经做对的地方
- 总结后续仍值得优化的方向
- 明确哪些方向值得借鉴，哪些暂时不该照搬

## 1. 结论先行

如果只看 `QueryEngine` 这篇分析，对 nanobot 当前架构最重要的判断是：

1. nanobot 的主方向是对的。  
   现在的 `AgentRunner + AgentLoop + SessionStore + MemoryBackend + ContextAssembler + MemoryCoordinator`，已经开始接近一个“受控 runtime shell + 明确中间层”的结构。

2. nanobot 还没有一个真正意义上的“会话级大脑壳”。  
   目前最接近的是：
   - `AgentRunner`：外层并发和入口控制
   - `AgentLoop`：单轮认知和工具循环
   但和 `QueryEngine` 相比，还缺一层更系统的：
   - 会话态治理
   - 成本/预算累计
   - 统一的 message lifecycle/normalization
   - 更完整的错误恢复策略

3. 现在不该盲目复制 `QueryEngine`。  
   更合理的路线是：
   - 保留 nanobot 已经拆出来的 modular core
   - 从 `QueryEngine` 借鉴 runtime 能力分层和 lifecycle 设计
   - 避免重新做成一个“大而全的巨型 loop”

## 2. Claude Code QueryEngine 在解决什么问题

从 `01-query-engine.md` 来看，`QueryEngine` 做的不是“单次 LLM 调用”，而是：

- 拥有整个会话的可变消息历史
- 管理单轮 `query()` 的工具循环
- 处理 streaming
- 管理成本与 token 使用
- 管理 message normalization
- 管理错误恢复、fallback、reactive compaction
- 协调上下文收集、压缩、恢复

也就是说，`QueryEngine` 更像：

**一个会话级 runtime orchestrator，加上一个单轮 turn loop。**

文档里最关键的分层是：

- `QueryEngine`：per conversation
- `query()`：per turn

这个分层对 nanobot 很有参考价值。

## 3. 当前 Nanobot 对应结构

如果把 nanobot 当前主干映射过去，大概是：

| Claude Code 视角 | Nanobot 当前对应 |
|---|---|
| 会话级外壳 | `AgentRunner` + `SessionStore` + `MemoryCoordinator` |
| 单轮 turn loop | `AgentLoop._process_message()` + `_run_agent_loop()` |
| 对话历史 | `JsonlSessionStore` + `Session` |
| 外部记忆 | `FileMemoryBackend` |
| 检索策略 | `MemoryQueryPlanner` |
| prompt/context 组装 | `DefaultContextAssembler` |
| 工具循环 | `AgentLoop._run_agent_loop()` |
| 流式/transport 输出 | `MessageBus` + `OutboundMessage` |
| completion 语义 | `_completion` metadata + `turn.complete` |

相关文件：

- `/Users/wenjielei/Projects/claw/nanobot/nanobot/agent/runner.py`
- `/Users/wenjielei/Projects/claw/nanobot/nanobot/agent/loop.py`
- `/Users/wenjielei/Projects/claw/nanobot/nanobot/core/contracts.py`
- `/Users/wenjielei/Projects/claw/nanobot/nanobot/agent/context.py`
- `/Users/wenjielei/Projects/claw/nanobot/nanobot/agent/memory.py`
- `/Users/wenjielei/Projects/claw/nanobot/nanobot/agent/memory_planner.py`
- `/Users/wenjielei/Projects/claw/nanobot/nanobot/agent/memory_coordinator.py`
- `/Users/wenjielei/Projects/claw/nanobot/nanobot/session/jsonl_session_store.py`

## 4. Nanobot 已经做对的地方

## 4.1 Loop 和外层并发网关已经分开

这是当前 nanobot 最重要的优点之一。

- `AgentRunner` 负责：
  - per-session lock
  - bus dispatch
  - cancellation
  - shutdown
  - direct path
- `AgentLoop` 负责：
  - build context
  - call model
  - execute tools
  - persist turn

这比把一切塞在单个 `QueryEngine` 类里更容易长期演化。

## 4.2 Memory / Session / Context 已经开始模块化

`QueryEngine` 的强项之一是能力多，但也因此很胖。  
nanobot 已经有更好的起点：

- `SessionStore`
- `MemoryBackend`
- `MemoryQueryPlanner`
- `ContextAssembler`

这些边界以后非常有价值。

## 4.3 Transport completion 语义已经显式化

最近加的 `_completion` / `turn.complete` 这一步很重要。  
这使 nanobot 没有继续依赖：

- transport-specific 空消息约定

这比很多 agent runtime 做得更干净。

## 4.4 Background consolidation 被移出了热路径

Claude Code 的 `query()` 前面有很多上下文治理逻辑。  
nanobot 现在虽然还没有那样复杂的 compact pipeline，但至少已经做对了一点：

- memory consolidation 主要通过 `MemoryCoordinator` 在后台做
- 没有把它硬塞进主工具循环热路径

这对长期运行很重要。

## 5. 和 QueryEngine 相比，Nanobot 还缺什么

## 5.1 缺一个更明确的“会话级 runtime state 壳”

当前 nanobot 的会话级状态分散在多个对象里：

- `AgentRunner`
- `SessionStore`
- `MemoryCoordinator`
- `bus`
- `provider`

这不是错，但意味着：

- 没有一个单独对象明确拥有“本会话 runtime 的累计状态”

相对 `QueryEngine`，nanobot 当前还缺少这些会话级概念的集中归属：

- 累计 usage / cost
- turn-level telemetry 汇总
- read-file / context cache
- per-session runtime diagnostics

这不一定要做成一个巨型类，但至少要有一个更清晰的归属设计。

## 5.2 缺一个正式的 message normalization 层

Claude Code 有一层非常明确的：

- `normalizeMessagesForAPI()`

而 nanobot 现在的相关逻辑分散在：

- `DefaultContextAssembler.build_messages()`
- `add_assistant_message()`
- `add_tool_result()`
- `SessionStore.persist_turn_messages()`

这些逻辑现在能工作，但还没有被命名成一个独立的 runtime capability。

这意味着：

- 内部 message shape
- 发给 provider 的 message shape
- 存进 session 的 persisted shape

虽然已经在代码里逐步分开，但还没有一个统一的“规范化层”。

## 5.3 缺系统性的 budget / cost / token accounting

`QueryEngine` 文档里对成本和 token 的描述很重，这不是装饰，而是长期运行 runtime 的基本能力。

nanobot 目前还缺：

- 每轮 token/cost 累计
- 每 session usage 汇总
- 模型级 usage breakdown
- 更清晰的 runtime budget gate

如果后面真要做：

- 24h assistant
- background tasks
- routing / planner
- private mode + policy

那么 usage tracking 很快会变成刚需。

## 5.4 缺更完整的错误恢复矩阵

当前 nanobot 已经有：

- `chat_with_retry()`
- `MemoryCoordinator` shutdown
- completion signal
- 一些 provider/tool fallback

但相对 `QueryEngine` 仍然缺：

- foreground/background retry policy 区分
- 更明确的 output-limit recovery
- prompt-too-long/reactive compaction 联动
- session-level failure accounting

也就是说，nanobot 现在已经有 retry，但还没有完整的 runtime recovery philosophy。

## 5.5 缺 query 前的上下文治理流水线

Claude Code 在 query 前有非常明确的 pre-processing pipeline：

- tool result budget
- snip
- microcompact
- context collapse
- autocompact

nanobot 当前的 query 前流程相对简单：

1. 取 L1 history
2. planner 产出 `MemoryQuery`
3. 取 external memory
4. assembler 组 prompt
5. 进 loop

这很干净，但后续如果 context 持续变复杂，可能还需要更正式的“query preflight pipeline”。

## 6. 最值得优化的方向

这里不追求做大，而是选那些最契合当前 nanobot 方向的点。

## 方向 1：正式引入 Message Normalization Layer

这是我觉得最值得从 `QueryEngine` 借鉴的一条。

目标：

- 明确区分三种消息形态：
  - runtime internal messages
  - provider/API messages
  - persisted session entries

当前现状：

- 这些逻辑已经存在，但分散在 assembler/store/loop 里

建议：

1. 定义一个单独的 normalization layer 或 helper module
2. 明确它的职责：
   - provider-facing normalization
   - session-persistence normalization
   - maybe transport-facing normalization
3. 先不要大改实现，只先把职责命名清楚

预期收益：

- prompt/debug 更清楚
- provider compatibility 更好做
- 以后接多 backend、thinking blocks、多模态会更稳

## 方向 2：把 Query Preflight 变成显式阶段

目标：

- 在 `AgentLoop` 前面形成一个正式的 “query preflight” 概念

它可以逐步承载：

- history slicing
- retrieval planning
- external memory fetch
- future compact trigger
- tool result budget

当前现状：

- 这些步骤已经存在，但还是以顺序代码为主

建议：

1. 不要急着做完整 compact pipeline
2. 先在代码结构和命名上明确：
   - “这是 query preflight”
3. 后续新能力优先加到 preflight，而不是直接塞进 `_run_agent_loop()`

预期收益：

- loop 本体更稳定
- context growth 更容易治理

## 方向 3：Usage / Cost / Budget 成为正式 runtime 能力

目标：

- 不再把 usage 看成可有可无的旁路信息

建议：

1. 先从最小版本开始：
   - per-turn token usage
   - per-session cumulative usage
2. 再加：
   - model breakdown
   - budget policy
   - background task accounting

预期收益：

- 为 dual-thinking / routing / background jobs / safety policy 提供基础
- 避免后面做这些能力时才发现没有运行账本

## 方向 4：Transcript / Session / Memory 三者再分清一点

这是 Claude Code 解读和你之前 session 讨论都指向的同一条线。

建议：

1. 当前继续保持：
   - `SessionStore` 作为 L1 owner
2. 但在设计上明确区分：
   - active transcript
   - persisted session
   - long-term memory
3. 后续 session persistence 优化时，按这条线推进

预期收益：

- 更利于 future compaction
- 更利于 session storage redesign

## 方向 5：把 Error Recovery 视为 Runtime Subsystem

建议：

1. 把当前已有的 retry/fallback/shutdown 行为整理成统一设计语言
2. 明确哪些错误属于：
   - provider transient
   - provider terminal
   - tool error
   - context overflow
   - cancellation/shutdown
3. 后面再逐步补 recovery policy

预期收益：

- 比“哪里出错哪里补一段 retry”更可维护

## 7. 暂时不建议做的事

## 7.1 不建议复制一个胖版 QueryEngine

原因：

- nanobot 现在已经拆出了更好的中间层
- 如果为了“像 Claude Code”而把逻辑重新收回一个大类，会是倒退

## 7.2 不建议现在就做完整多阶段 compact 系统

原因：

- 现在主要问题还不是 compact 缺不缺 5 个阶段
- 而是 message lifecycle、usage、normalization、session persistence 这些底层能力还没完全成熟

## 7.3 不建议现在为了对齐 QueryEngine 而把 runner/loop 重写一遍

原因：

- 当前主干已经基本站住了
- 现在更值得做的是：
  - 补能力边界
  - 补 runtime subsystems
  - 补 observability 和 accounting

## 8. 推荐顺序

如果按现实执行顺序排，我会建议：

1. Message normalization layer 命名和收口
2. Query preflight 阶段显式化
3. Usage/cost/budget 基线
4. Transcript/session/memory 概念继续分离
5. Error recovery 设计语言整理

## 9. 最终判断

`QueryEngine` 对 nanobot 的最大启发，不是“做一个 QueryEngine 类”，而是：

1. 会话级状态和单轮 loop 要分层；
2. 消息生命周期要有统一通路；
3. query 前后处理应该被当成正式 runtime 能力；
4. 成本、错误恢复、压缩、normalization 都是 runtime 级问题，不是边角 helper。

nanobot 现在已经具备一个更模块化的起点。  
接下来更值得做的，是把这些 runtime concern 继续提炼成清晰 subsystem，而不是重新回到一个大而胖的核心类。
