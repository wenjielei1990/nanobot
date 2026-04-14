# Runtime Task And Idea Log

状态：草稿  
日期：2026-04-03  
目的：作为 nanobot runtime 相关任务、优化方向、临时想法的统一记录入口，避免讨论中的好点子丢失。

## 1. 使用原则

这份文档不是详细设计稿的替代品，而是一个长期维护的任务与想法日志。

适合放进来的内容：

1. 当前明确值得做、但还没开始实现的 runtime 任务
2. 讨论中出现的方向性判断
3. 还没细化成独立设计稿的优化想法
4. 已有详细设计稿的任务索引和优先级说明

不适合放进来的内容：

1. 已经稳定落地且不再需要跟踪的实现细节
2. 完整架构说明正文
3. 和 runtime 无关的泛化话题

推荐维护方式：

1. 新想法先记到这里
2. 值得深入的，再拆成独立设计文档
3. 进入实现后，在这里更新状态和入口链接

## 2. 当前最高优先级任务

### 2.1 Transcript-Backed Recovery

状态：核心链路已实现，仍有收尾优化  
优先级：P0

为什么现在最重要：

1. `TranscriptStore` 已经是完整历史真相源
2. `SessionStore` 已经收敛成 active checkpoint
3. 但 checkpoint 丢失、过旧、或 crash 后的恢复路径还没闭环
4. 本地 Web UI 的聊天恢复能力也依赖这条线

当前已完成：

1. `SessionRecoveryLoader`
2. `session/day` transcript shard
3. `read_recent_entries(...)`
4. transcript-backed session list/load API
5. Web UI 历史 chat 恢复

目标：

1. 建立 `snapshot-first, transcript-backed recovery`
2. checkpoint 缺失或落后时，从 transcript 重建 active working set
3. 给 UI 的历史会话恢复提供稳定后端基础

详细设计：

1. [Transcript-Backed Recovery 设计](/Users/wenjielei/Projects/claw/nanobot/docs/transcript-backed-recovery-design.md)

剩余收尾：

1. 补更贴近真实使用的 recovery 集成测试
2. 为大型 transcript 的 session detail API 设计 recent-first / by-day / pagination 方案
3. 重新评估 `JsonlSessionStore` 的长期定位

### 2.2 Query Preflight Pipeline Phase 2

状态：有方向，未细化为独立阶段稿  
优先级：P1

背景：

1. `QueryPreflightPipeline` 已经立住
2. 但它当前更偏“显式化已有流程”
3. 还没有真正进入 query-time context governance 的下一阶段

当前最值得做的增强点：

1. **Tool result budget stage**
   - 对 older tool results 做更主动的 query-time truncation / budgeting
   - 优先治理大体积、低价值、可重现的工具输出
2. **Preflight budget estimation**
   - 增加对 assembled context 的粗粒度大小估算
   - 把 section chars / message count / external memory count 等写进 trace
3. **Section-level context accounting**
   - 更清楚地区分：
     - system section
     - history section
     - memory section
     - current user section
   - 方便判断“哪一段在膨胀”
4. **Lightweight compact hints**
   - 先做观测和 hint，不急着上 heavy compact
   - 给后面可能的 query-time compact 留正式挂点

借鉴 Claude Code 的关键原则：

1. query 前治理应该是正式 subsystem
2. 便宜的治理先做，昂贵的 compact 后做
3. 区分“低价值大内容”和“真正的语义记忆”

不建议现在做的：

1. full autocompact
2. context collapse store
3. 把 preflight 和 memory consolidation 混成一个系统

相关文档：

1. [Query Preflight Pipeline Design](/Users/wenjielei/Projects/claw/nanobot/docs/query-preflight-pipeline-design.md)
2. [Claude Code Compact System Borrowing Notes](/Users/wenjielei/Projects/claw/nanobot/docs/claude-reviews-claude-code/11-compact-system-borrowing-notes.md)

### 2.3 Trace History / Recent Traces

状态：已具备单轮 trace，未做历史浏览  
优先级：P1

当前已有：

1. `TurnTrace`
2. `TraceManager`
3. Web UI 的 `Turn Debug` 面板
4. `Provider Calls` / `Tool Steps`

当前缺口：

1. 只能从单条消息跳进单条 trace
2. 没有“最近 traces”列表
3. trace 还只是内存态

建议方向：

1. recent traces API
2. 按 `session_key` 过滤 traces
3. 可选的 trace file sink
4. UI trace history panel

相关文档：

1. [Turn Trace Observability 设计](/Users/wenjielei/Projects/claw/nanobot/docs/turn-trace-observability-design.md)

### 2.3b Observability 分层开关

状态：已形成方向，待细化实现  
优先级：P2

背景：

1. 当前 `TurnTrace` 还是 `on / off`
2. 继续把更多 section 塞进一个总开关里，后面会越来越乱
3. Claude Code 更值得借鉴的是“按 observability 子系统拆分”，而不是“一个大 trace 里每个字段单独开关”

建议方向：

1. `TurnTrace`
   - 继续作为单轮结构化摘要
2. `Prompt / Context Dump`
   - 单独开关
3. `Profiler`
   - 单独开关
4. `Diagnostics (No PII)`
   - 单独开关
5. `Debug Log`
   - 保持独立级别和过滤能力

不建议的方向：

1. `capture_request / capture_preflight / capture_tools / capture_provider` 这种字段级组合开关

相关文档：

1. [Turn Trace Observability 设计](/Users/wenjielei/Projects/claw/nanobot/docs/turn-trace-observability-design.md)

### 2.4 Chat Turn UI Projection

状态：v1 已实现，仍在持续打磨  
优先级：P1

背景：

1. transcript 现在已经可以用于 chat recovery
2. 但直接把 raw transcript entries 渲染到聊天页会很乱
3. 实时聊天和 reload 恢复如果各走一套显示逻辑，后续会越来越难维护

目标：

1. 为聊天页建立统一的 turn-level projection
2. 默认显示：
   - user
   - collapsible process
   - final assistant
3. 让实时流和 transcript reload 共用同一套 `ChatTurnView` 规则

当前已完成：

1. 聊天主视图不再直接渲染 raw transcript rows
2. 实时消息和 transcript reload 共享 turn-level projection
3. `Process` 折叠区已经能承载 tool / intermediate activity

后续优化：

1. 继续打磨 `Process` summary 和中间项的可读性
2. 视需要把前端 projection 规则进一步固定成更明确的 view-model contract

相关文档：

1. [Chat Turn UI Projection Design](/Users/wenjielei/Projects/claw/nanobot/docs/chat-turn-ui-projection-design.md)

## 3. 当前中优先级任务

### 3.1 Prompt 内容外置

状态：已有设计  
优先级：P2

背景：

1. `DefaultContextAssembler` 的边界已经比较清楚
2. prompt 静态文本仍大量留在代码里

目标：

1. 把 prompt 文本从 assembler 代码中拆出来
2. 保留 assembler 只做 orchestration / injection
3. 降低 prompt 迭代成本

相关文档：

1. [Prompt Separation and Loading Design](/Users/wenjielei/Projects/claw/nanobot/docs/prompt-separation-and-loading-design.md)

### 3.2 Dispatcher 内部语义统一

状态：未开始  
优先级：P2

背景：

1. 主干输入/输出已经统一到 `RuntimeRequest / RuntimeEvent`
2. `CommandDispatcher` 还偏向外层 transport-facing 语义

目标：

1. 让 dispatcher 也逐步回到内部事件语义
2. 再由 runner 统一做 outbound conversion

### 3.3 Trace Levels / More Detailed Provider Observability

状态：基础 trace 已有  
优先级：P2

后续可继续增强：

1. raw provider payload（仅本地 debug）
2. 更细的 token / timing breakdown
3. trace level 分层
4. no-PII diagnostics path

## 4. 已讨论但暂不建议立即做的方向

### 4.1 Full Claude-Code-Style Compact System

当前不建议直接做：

1. full autocompact
2. context collapse persistence
3. 重的 cache-edit / server-side compact 机制

原因：

1. 当前 nanobot 还处在治理和观测能力刚成型的阶段
2. 先把 preflight budgeting / tool-result governance 做扎实，收益更高

### 4.2 Transcript-Only Runtime Recovery

当前不建议直接取消 checkpoint，只靠 transcript 重建。

原因：

1. `SessionStore` 作为 active checkpoint 仍然有很高的性能价值
2. 更合理的方向仍然是：
   - transcript = history truth
   - session checkpoint = active snapshot

## 5. 最近讨论中值得保留的想法

### 5.1 Memory Backend 应该持续“看见”每轮 turn

结论：

1. 最近上下文继续由 `SessionStore` 提供 exact L1，这是对的
2. 但 memory backend 不应该等到 consolidation 才第一次看到新 turn
3. 所以现在已经引入 per-turn ingest，这个方向后续值得继续观察和增强

这条思路的高层价值：

1. 让 memory system 从“事后压缩器”变成“持续观察者”
2. 允许未来做轻量候选记忆提取、索引、ranking、episode buffering

相关文档：

1. [Per-Turn Memory Ingest and Consolidation Design](/Users/wenjielei/Projects/claw/nanobot/docs/memory/per-turn-memory-ingest-and-consolidation-design.md)

### 5.2 Query-Time Context Governance 和 Background Memory Maintenance 需要分层

结论：

1. preflight 负责 query-time context shaping / budgeting / retrieval governance
2. turn persistence 负责 transcript / checkpoint / per-turn ingest
3. memory consolidation 负责 post-turn background archival / summarization

不要混淆：

1. preflight compact
2. transcript logging
3. memory consolidation

### 5.3 Canonical IDs 要放在真正的消息层

结论：

1. `message_id` 应该属于 canonical conversation message
2. 不需要强行加到所有 provider payload / transport event 上
3. 推荐分层：
   - `session_key`
   - `turn_id`
   - `trace_id`
   - `message_id`
   - `tool_call_id`

### 5.4 SessionStore 当前的整文件覆盖写法只是过渡态

结论：

1. 当前 `SessionStore` 已经从“完整历史容器”收敛成 active checkpoint
2. 所以每轮结束时整文件覆盖写入，当前阶段还能接受
3. 但从长期设计看，这不是理想终点

为什么值得记下来：

1. 当前 `save(session)` 仍然是整文件重写
2. 这会带来明显的写放大
3. 虽然 transcript 已经承担了 exact history，但 active checkpoint 的写入模型还比较粗糙

后续可能的演进方向：

1. dirty-save / debounce / coalesced writes
2. append-only active log + periodic checkpoint
3. 更正式的 SQLite-backed active checkpoint store

当前建议：

1. 先不急着重写 `SessionStore`
2. 优先做 transcript-backed recovery 和 chat recovery
3. 等 recovery 这条线闭环后，再回头优化 checkpoint 写入模型

### 5.5 Transcript 更适合按 `session/day` 分片，而不是单文件无限增长

结论：

1. transcript 继续保持 append-only source of truth，这一点不变
2. 但单 session 单文件长期会越来越大，不利于 recovery 和 UI 恢复
3. 更合适的方向是：
   - `transcripts/<safe_session_key>/<YYYY-MM-DD>.jsonl`

为什么这条想法值得保留：

1. 恢复 active working set 时，不需要每次都读整个 transcript
2. 可以从最新 shard 开始倒序增量读取
3. 后续 UI 按天浏览 transcript 也更自然

路径命名判断：

1. 已经按 `session_key` 分目录时，文件名本身不必再重复 `session_key`
2. 目录层已经保证唯一性
3. metadata header 继续保留 `key=session_key` 即可

后续实现建议：

1. 先保持写入语义不变，只改变 transcript 的物理分片方式
2. 新增：
   - `read_entries(session_key)`
   - `read_recent_entries(session_key, target_count=...)`
3. transcript-backed recovery 优先使用 `read_recent_entries(...)`

## 6. 后续新增想法的记录模板

推荐以后按下面这个格式往下追加：

### Idea: <简短标题>

状态：想法 / 待评估 / 已拆设计 / 已开始实现  
优先级：P0 / P1 / P2 / Parking Lot

背景：

1. ...

为什么值得做：

1. ...

风险或不确定点：

1. ...

下一步：

1. ...

关联文档：

1. ...
