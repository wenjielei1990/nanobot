# Query Preflight Pipeline Design

状态：草稿  
日期：2026-04-01

## 背景

在当前 nanobot 运行时里，一轮请求的大致顺序已经比较清楚：

1. `AgentRunner` 负责入口、session lock、命令分发、transport 交互
2. `AgentLoop._process_message(...)` 负责：
   - 取 session
   - 触发后台 consolidation
   - 读取 L1 history
   - 调 `MemoryQueryPlanner`
   - 调 `MemoryBackend.get_context_memory(...)`
   - 调 `ContextAssembler.build_runtime_messages(...)`
   - 进入 `_run_agent_loop(...)`
   - 持久化 turn

相关位置：

- `/Users/wenjielei/Projects/claw/nanobot/nanobot/agent/runner.py`
- `/Users/wenjielei/Projects/claw/nanobot/nanobot/agent/loop.py`
- `/Users/wenjielei/Projects/claw/nanobot/nanobot/agent/memory_coordinator.py`
- `/Users/wenjielei/Projects/claw/nanobot/nanobot/core/contracts.py`

这一版结构已经比早期清楚很多，但仍然有一个问题：

**query 进入模型/tool loop 之前的治理动作，还没有被正式定义成一个 subsystem。**

目前这些动作虽然存在，但还是散在 `AgentLoop._process_message(...)` 里，后面如果继续加入：

- query-time compact
- 更细的 retrieval 策略
- attachment/context provider
- budget / token governance
- prompt-too-long recovery
- lightweight preflight diagnostics

就很容易再次把 `AgentLoop` 撑胖。

## 结论先行

建议引入一个轻量的 **Query Preflight Pipeline** 概念。

它的作用不是替代 `AgentLoop`，而是：

- 在真正进入 `_run_agent_loop(...)` 之前
- 把与“本轮上下文准备和治理”有关的步骤显式串起来
- 让 `AgentLoop` 只负责：
  - 调 preflight
  - 拿到 preflight 产物
  - 跑模型/tool loop
  - 持久化结果

一句话：

**把 “本轮该带什么上下文进入模型” 从隐式流程，升级成明确的 pipeline。**

## 当前问题

## 1. query 前准备已经存在，但还是散的

当前 `_process_message(...)` 实际上已经在做 preflight，只是没有被正式命名：

- 读取 session
- 读取 history
- 规划 memory query
- 获取 external memory
- 组装 runtime messages

这意味着后续新能力如果继续往这里加，会自然落进同一个函数。

## 2. memory/consolidation 和 query-time context governance 还没明确区分

当前有：

- `MemoryCoordinator`
  - 偏后台 consolidation / archival
- `MemoryQueryPlanner`
  - 偏外部 memory retrieval strategy

但还缺一个更高一层的 query-time 治理容器，用来承接：

- lightweight compact
- token budget guard
- attachment-like turn context
- retrieval diagnostics

## 3. 当前还没有正式的 preflight 产物对象

目前 `_process_message(...)` 里多个步骤之间靠局部变量传递：

- `history`
- `memory_query`
- `external_memory`
- `initial_messages`

这没有错，但缺点是：

- 不易观测
- 不易测试阶段边界
- 不利于后续增加更多 query-time stage

## 设计目标

1. 显式定义 “query preflight” 这一阶段
2. 不重写 `AgentRunner` / `AgentLoop` 主结构
3. 不一次引入复杂 compact 系统
4. 让新能力优先加到 preflight stage，而不是继续堆进 `_process_message(...)`
5. 提升 observability 和测试边界

## 非目标

这次设计 **不** 追求：

- 复制 Claude Code 全套 compact pipeline
- 一次引入多级 autocompact / microcompact / collapse
- 让 preflight 接管 session 持久化或 tool loop
- 重写 `MemoryCoordinator`
- 立刻把所有 preflight stage 变成插件系统

## 推荐分层

## 1. `AgentRunner`

继续负责：

- inbound routing
- session lock
- command dispatch
- task cancellation
- transport-facing event delivery

不负责 query-time context shaping。

## 2. `AgentLoop`

继续负责：

- 获取 session handle
- 调 query preflight
- 调 `_run_agent_loop(...)`
- 持久化 turn
- 协调 `MemoryCoordinator`

但不应该再继续直接拥有越来越多的 preflight 细节。

## 3. `QueryPreflightPipeline`

新增一层轻量 orchestration：

- 输入：
  - `session`
  - `InboundMessage`
  - `channel/chat_id`
  - runtime dependencies
- 输出：
  - 本轮进入模型前需要的所有标准化产物

它本身不直接做所有工作，而是串联几个 stage。

## 4. stage components

建议先从小而固定的 stage 开始，不要一上来做动态插件。

## 推荐数据模型

### `QueryPreflightInput`

代表一轮请求进入 preflight 前的基础信息。

建议包含：

- `session: Any`
- `session_key: str`
- `message: InboundMessage`
- `channel: str`
- `chat_id: str`
- `memory_window: int`

### `QueryPreflightState`

代表 preflight 过程中的可变中间态。

建议包含：

- `history: list[dict[str, Any]]`
- `memory_query: MemoryQuery | None`
- `external_memory: list[MemoryItem]`
- `runtime_messages: list[RuntimeMessage]`
- `metadata: dict[str, Any]`

这里的 `metadata` 用于存：

- 触发了哪些 stage
- 是否命中 recall
- retrieval 来源
- budget / compact hint

### `PreparedQueryTurn`

代表 preflight 的最终产物。

建议包含：

- `session: Any`
- `session_key: str`
- `runtime_messages: list[RuntimeMessage]`
- `history: list[dict[str, Any]]`
- `memory_query: MemoryQuery | None`
- `external_memory: list[MemoryItem]`
- `metadata: dict[str, Any]`

这个对象的意义是：

**让 `_run_agent_loop(...)` 看到的是一个已经准备好的 turn。**

## MVP 阶段推荐的 stage

## Stage 1: `SessionSnapshotStage`

职责：

- 从 `SessionStore` 读取当前 history
- 只负责 L1 snapshot，不做 compact/裁剪之外的新逻辑

当前来源：

- `session_store.get_history(session, max_messages=...)`

输出：

- `state.history`

## Stage 2: `MemoryRetrievalPlanningStage`

职责：

- 调用 `MemoryQueryPlanner.plan(...)`
- 明确记录当前 retrieval 策略

当前来源：

- `_plan_memory_query(...)`

输出：

- `state.memory_query`
- `state.metadata["memory_query_mode"]`

## Stage 3: `ExternalMemoryFetchStage`

职责：

- 调 `MemoryBackend.get_context_memory(...)`
- 获取本轮 external memory

当前来源：

- `memory_backend.get_context_memory(...)`

输出：

- `state.external_memory`
- `state.metadata["external_memory_count"]`

## Stage 4: `ContextAssemblyStage`

职责：

- 调 `ContextAssembler.build_runtime_messages(...)`
- 生成进入 `_run_agent_loop(...)` 的标准 `RuntimeMessage` 列表

当前来源：

- `context_assembler.build_runtime_messages(...)`

输出：

- `state.runtime_messages`

## 未来可选 stage

这些阶段不建议现在就做，但应预留位置：

### `LightweightCompactStage`

目标：

- 在 query 前清掉低价值、可重现、超大的工具结果
- 不涉及长期 memory 写入

### `AttachmentProviderStage`

目标：

- 注入每轮动态上下文
- 例如 task reminder、workspace notes、future private-mode hints

### `BudgetGuardStage`

目标：

- 估算 prompt/budget 压力
- 标记是否需要 fallback compact 或 degrade path

### `PreflightRecoveryStage`

目标：

- 对 prompt-too-long / retrieval failure 做轻量恢复

## 建议的接口形态

推荐先做固定 pipeline，而不是复杂插件机制。

例如：

```python
@dataclass
class QueryPreflightState:
    history: list[dict[str, Any]] = field(default_factory=list)
    memory_query: MemoryQuery | None = None
    external_memory: list[MemoryItem] = field(default_factory=list)
    runtime_messages: list[RuntimeMessage] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)


class QueryPreflightPipeline:
    def __init__(
        self,
        session_store: SessionStore,
        memory_query_planner: MemoryQueryPlanner,
        memory_backend: MemoryBackend,
        context_assembler: ContextAssembler,
        memory_window: int,
    ):
        ...

    def prepare(
        self,
        *,
        session: Any,
        session_key: str,
        message: InboundMessage,
        channel: str,
        chat_id: str,
    ) -> PreparedQueryTurn:
        ...
```

这个类的重点不是“拥有复杂逻辑”，而是：

- 让 query-time 上下文准备阶段有名字
- 让阶段边界可以被测试和观测

## 与现有模块的关系

## `SessionStore`

仍然负责：

- `get_history(...)`
- session lifecycle
- turn persistence

preflight 只读取 snapshot，不改变 store 语义。

## `MemoryQueryPlanner`

仍然负责：

- 决定 retrieval 策略

preflight 不替代 planner，只负责调 planner 并记录结果。

## `MemoryBackend`

仍然负责：

- 读取 external memory
- ingest / consolidate

preflight 不拥有 memory backend 逻辑，只把它放进正式阶段。

## `ContextAssembler`

仍然负责：

- 把 history + current message + external memory 组装成 `RuntimeMessage`

preflight 不替代 assembler，只把 assembly 正式纳入 query-time pipeline。

## `MemoryCoordinator`

仍然负责：

- hot path 之外的 consolidation / archival

它不是 preflight 的一部分。

但以后如果出现 query-time compact 信号，可以通过 preflight 的 metadata 与它形成策略联动。

## 为什么现在值得做

1. `AgentLoop` 已经瘦下来了，适合在此时把 preflight 正式化  
2. 现在已有：
   - `SessionStore`
   - `MemoryQueryPlanner`
   - `MemoryBackend`
   - `ContextAssembler`
   这几层已经足够支撑一个轻量 preflight pipeline  
3. 后面无论是：
   - compact
   - budget guard
   - attachment provider
   - prompt-too-long recovery
   都更适合长在 preflight，而不是继续长进 `_process_message(...)`

## 推荐迁移顺序

## Phase 1: 显式化，不改行为

做法：

- 把当前 `_process_message(...)` 里的 query 前准备抽成 `QueryPreflightPipeline.prepare(...)`
- 行为保持不变

目标：

- 先把 preflight 变成一个有名字的 subsystem

## Phase 2: 加 metadata / tracing

增加：

- 哪些 stage 被执行
- retrieval 结果数量
- preflight 耗时
- memory query 选择结果

目标：

- 提升 observability

## Phase 3: 小步加入 query-time governance

逐步尝试：

- lightweight compact hint
- budget guard
- retrieval fallback

目标：

- 让 preflight 开始真正承担“上下文治理”

## 现在不建议做的

1. 不建议现在直接做完整 compact pipeline  
2. 不建议把 `MemoryCoordinator` 和 preflight 合并  
3. 不建议让 preflight 接管 transport 或 session persistence  
4. 不建议一开始就做可插拔 stage registry / plugin 化  
5. 不建议现在把每个 stage 都变成独立文件或独立 class hierarchy

## 对 nanobot 的预期收益

如果按这个方案推进，收益主要有：

1. `AgentLoop` 继续保持瘦身  
2. query-time context governance 有明确落点  
3. 后续新能力不容易再次把 loop 撑胖  
4. 更容易加测试和 tracing  
5. 为 future compact / budget / prompt-too-long recovery 留出清晰演进路径

## 最终结论

对 nanobot 来说，`query preflight pipeline` 最值得做的，不是复杂算法，而是：

**先把 “进入模型前的上下文准备与治理” 从隐式流程升级成正式阶段。**

更具体地说：

- 现在就适合做一个轻量 `QueryPreflightPipeline`
- 先承接已有步骤：
  - history snapshot
  - retrieval planning
  - external memory fetch
  - context assembly
- 后续再把 compact / budget / recovery 小步挂进来

一句话：

**先把 preflight 显式化，再让它慢慢成长为 query-time context governance 的正式入口。**
