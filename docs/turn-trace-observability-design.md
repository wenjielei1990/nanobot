# Turn Trace Observability 设计

状态：草稿  
日期：2026-04-02

## 背景

当前 nanobot 的主运行链路已经比早期清晰很多：

1. `AgentRunner` 负责 transport / bus 入口、session lock、command dispatch
2. `AgentLoop` 负责单轮请求执行
3. `QueryPreflightPipeline` 负责 query 前准备
4. `SessionStore` 保存 active checkpoint
5. `TranscriptStore` 保存 exact raw history
6. 本地 debug UI 已经可以通过 WebSocket 与后端交互

相关位置：

- `/Users/wenjielei/Projects/claw/nanobot/nanobot/agent/runner.py`
- `/Users/wenjielei/Projects/claw/nanobot/nanobot/agent/loop.py`
- `/Users/wenjielei/Projects/claw/nanobot/nanobot/agent/query_preflight.py`
- `/Users/wenjielei/Projects/claw/nanobot/nanobot/core/runtime_request.py`
- `/Users/wenjielei/Projects/claw/nanobot/nanobot/core/runtime_events.py`
- `/Users/wenjielei/Projects/claw/nanobot/webui/`

但当前系统在调试体验上仍然有一个明显短板：

**我们很难系统性地看见“一轮请求到底是怎么被处理的”。**

典型问题包括：

1. 这轮实际带给模型的上下文是什么？
2. 这轮 preflight 取到了多少 history？
3. `MemoryQueryPlanner` 选了什么 query / mode？
4. external memory 到底取回了什么？
5. prompt 最终长什么样？
6. provider request / response 的关键摘要是什么？
7. 哪个 tool 被调用了，为什么，结果摘要是什么？
8. UI 上为什么显示成这样？

当前如果排查这些问题，通常需要：

1. 手工加日志
2. 临时打印 prompt
3. 对照 session / transcript / memory 文件
4. 在 UI 和 CLI 之间反复试

这对“本地调试 agent 行为”来说成本太高。

## 结论先行

建议引入一个正式的 **Turn Trace / Debug Trace** 机制。

它的目标不是替代普通日志，而是：

1. 以“单轮请求”为单位记录结构化调试信息
2. 能够在后端按 debug mode 选择性保存
3. 能够被本地 UI 查看
4. 保持和 transcript / session / memory 清晰分层

一句话：

**Transcript 记录“发生了什么对话”，Turn Trace 记录“系统是怎么处理这轮对话的”。**

## 核心目标

1. 让每轮请求的内部处理路径可观察
2. 让“提供给模型的上下文”成为可查看对象
3. 让 UI 可以在 debug 模式下展示结构化 trace
4. 不把大量临时日志重新塞回 `AgentLoop`
5. 保持 transcript 和 trace 分离

## 非目标

这次设计 **不** 追求：

1. 做成完整的 observability 平台
2. 默认把所有 raw provider payload 永久落盘
3. 实现复杂的 tracing backend（如 OpenTelemetry）
4. 把所有调试信息都通过 WebSocket 实时流式推送
5. 把 transcript 与 trace 混成同一份日志

## 核心概念

### 1. `Transcript`

职责：

1. 保存 exact raw conversation history
2. 为 replay / resume / audit 提供原始对话日志

不负责：

1. 记录 prompt 组装细节
2. 记录 planner 决策细节
3. 记录 provider request/response 结构

### 2. `TurnTrace`

职责：

1. 记录某一轮请求的内部处理过程
2. 记录关键输入、阶段产物、时序、输出摘要
3. 为本地 debug UI 和后端排查提供结构化调试数据

不负责：

1. 充当 exact history transcript
2. 作为长期 memory 载体

## Message Identity 设计

为了让分散在不同层的调试信息可以互相对照，建议引入一个明确的消息标识体系。

核心原则是：

**不是所有层的所有 message/event 都强行共享同一种 uuid，而是先给 canonical conversation message 一个稳定的 `message_id`。**

### 为什么需要 `message_id`

如果有稳定的消息 id，我们就能更容易回答这些问题：

1. 这条用户消息有没有进入 transcript？
2. 这条消息有没有进入当前 turn 的 preflight history？
3. 这条 assistant/tool message 有没有被 compact 掉？
4. UI 上这一条消息对应后端哪条 persisted entry？
5. 某条 trace 中引用的 message，到底在 session/transcript 中是哪一条？

### 推荐的 ID 分层

建议区分下面几种标识：

1. `session_key`
   - 标识会话
2. `turn_id`
   - 标识单轮请求
3. `trace_id`
   - 标识单轮调试链路
4. `message_id`
   - 标识 canonical conversation message
5. `tool_call_id`
   - 标识工具调用

一句话：

**session / turn / trace / message / tool call 这几层 id 应该分别服务于不同粒度的问题。**

### `message_id` 应该加在哪一层

最推荐先加在：

1. `RuntimeMessage`
2. transcript entry
3. session persisted entry

这些对象更接近系统内部真正的“对话消息本体”。

### 不建议一开始就加在哪些地方

不建议一开始就强行加在：

1. `InboundMessage`
2. `OutboundMessage`
3. provider-normalized message dict
4. 所有 `RuntimeEvent`

原因是：

1. `InboundMessage` / `OutboundMessage` 更像 transport envelope
2. provider messages 是派生工件，不一定和原始对话消息 1:1 对应
3. `RuntimeEvent` 里很多东西根本不是 conversation message，例如：
   - `progress`
   - `turn.complete`

### 推荐边界

建议把 `message_id` 理解成：

**canonical conversation message identity**

而不是：

**系统里所有 event / payload 的统一 id。**

### 当前阶段不建议做的事

当前阶段不建议直接引入：

1. `parent_message_id`
2. 完整 message DAG
3. transcript graph replay model

Claude Code 的 `uuid + parentUuid` 很强，但对 nanobot 当前阶段来说太重。

先落一个稳定 `message_id`，已经足够显著提升 trace / transcript / session / UI 的对照能力。

## 推荐的数据模型

建议用一个轻量 dataclass / Pydantic model，名字可为：

- `TurnTrace`

推荐字段：

### 基础标识

1. `session_key`
2. `turn_id`
3. `trace_id`
4. `channel`
5. `chat_id`
6. `created_at`

### 输入摘要

1. `request`
   - `content`
   - `media_count`
   - `metadata`
2. `request_summary`
   - 可选短摘要，方便列表页浏览
3. `request_message_id`
   - 对应当前这轮 canonical user message id

### Preflight

1. `preflight`
   - `history_count`
   - `history_messages`
   - `history_message_ids`
   - `memory_query`
   - `external_memory_count`
   - `external_memory_items`
   - `runtime_message_count`
   - `stages`
   - `timings`

### Context / Prompt

1. `assembled_context`
   - `runtime_message_ids`
   - `runtime_messages`
   - `provider_messages`
   - `tool_specs_summary`
   - `system_prompt_preview`

### LLM 调用

1. `provider_call`
   - `provider`
   - `model`
   - `max_tokens`
   - `temperature`
   - `tool_count`
   - `latency_ms`
   - `usage`
   - `finish_reason`

### Tool steps

1. `tool_steps`
   - `tool_name`
   - `arguments`
   - `message_id`
   - `duration_ms`
   - `result_preview`
   - `truncated`

### 输出

1. `final_event`
   - `event_type`
   - `content`
   - `metadata`
   - `output_message_ids`
2. `errors`
3. `completed`

### 总 timing

1. `timings`
   - `preflight_ms`
   - `model_ms`
   - `tool_ms_total`
   - `turn_ms_total`

## 分层建议

## 1. `AgentRunner`

负责：

1. 为单轮执行准备 `turn_id / trace_id`
2. 在 debug mode 下创建 trace collector
3. 在最终结果完成后决定 trace 如何落盘或对外暴露

不负责：

1. 直接拼装 trace 的每个内部细节

## 2. `AgentLoop`

负责：

1. 在合适的阶段把关键内部数据交给 trace collector
2. 继续专注执行，不直接承担日志格式化职责

不负责：

1. 到处手工写 debug print

## 3. `QueryPreflightPipeline`

这是最适合接入 trace 的第一批位置。

建议记录：

1. `history_count`
2. `history_messages`
3. `memory_query`
4. `external_memory`
5. `runtime_messages`
6. 各 stage timing

## 4. `TraceCollector`

建议引入一个很薄的 collector，而不是让每个模块都直接操作 dict。

它的职责：

1. 持有当前 `TurnTrace`
2. 提供小而明确的方法，例如：
   - `record_request(...)`
   - `record_preflight(...)`
   - `record_provider_request(...)`
   - `record_provider_response(...)`
   - `record_tool_step(...)`
   - `record_final_event(...)`
3. 最终输出结构化 trace

这个 collector 不应该很重，它更像：

**单轮 trace 的汇总器，而不是新的 runtime 子系统。**

## Observability 开关策略

结合 Claude Code 的经验，更推荐：

**不要把所有可观测性都挂在一个“trace level”总开关下面。**

更自然的方式是：

1. 把 observability 拆成几条职责明确的子系统
2. 每条子系统独立开关
3. `TurnTrace` 只是其中一条，而不是总控中心

### 当前 nanobot 的现实状态

目前实际已经落地的是：

1. `TurnTrace`
   - 只有 `on / off`
2. 普通日志
   - 没有更细的 structured split

这适合作为起点，但不一定是最终形态。

### 推荐的分层模式

建议后续逐步演进成下面几条独立能力。

#### 1. Trace

职责：

1. 单轮请求的结构化内部过程
2. request / preflight / assembled context / provider/tool summary / final event

建议开关：

1. `trace.off`
2. `trace.metadata`
3. `trace.full`
4. `trace.raw_provider`（仅本地）

说明：

1. 这里的 level 只作用于 `TurnTrace`
2. 不负责控制普通 debug log 或 profiler

#### 2. Debug Log

职责：

1. 面向开发者的文本日志
2. 支持级别、过滤、文件输出

建议开关：

1. `debug_log.enabled`
2. `debug_log.level`
3. `debug_log.filter`
4. `debug_log.file`

借鉴 Claude Code：

1. `--debug`
2. `--debug=pattern`
3. `--debug-file`
4. `CLAUDE_CODE_DEBUG_LOG_LEVEL`

#### 3. Prompt / Context Dump

职责：

1. 保存“实际提供给模型的上下文工件”
2. 更适合调 prompt / retrieval / context 膨胀问题

建议开关：

1. `prompt_dump.off`
2. `prompt_dump.on`
3. `prompt_dump.include_provider_payload`

说明：

1. 这是单独的 debug artifact
2. 不建议默认并入 transcript
3. 也不建议默认总是并入 `TurnTrace`

#### 4. Profiler

职责：

1. timing / latency / phase breakdown
2. preflight / provider / tool / total turn 耗时

建议开关：

1. `profiler.off`
2. `profiler.query`
3. `profiler.headless`
4. `profiler.startup`（如以后需要）

借鉴 Claude Code：

1. query profiler
2. headless profiler
3. startup profiler

#### 5. Diagnostics (No PII)

职责：

1. 更轻、更安全的系统诊断
2. 不记录 prompt、文件路径、用户文本等敏感内容

建议开关：

1. `diagnostics.off`
2. `diagnostics.on`

说明：

1. 这条线不应该和 full debug trace 混用
2. 更适合容器、runtime、MCP、网络健康排查

### 对 nanobot 的推荐原则

建议遵循下面几条规则：

1. `TurnTrace` 保持单轮结构化摘要，不试图成为“所有调试数据的总容器”
2. prompt/context dump 作为单独 subsystem
3. profiler 作为单独 subsystem
4. diagnostics-no-PII 作为单独 subsystem
5. 普通 debug log 保持文本日志定位

### 推荐的最小演进顺序

#### Phase A

保留当前：

1. `TurnTrace on/off`
2. 普通 debug log

#### Phase B

新增独立开关，而不是继续给 trace 增加更多 section 级布尔值：

1. `trace_mode`
2. `prompt_dump_mode`
3. `profiler_mode`
4. `diagnostics_mode`

#### Phase C

再决定是否需要更细的 trace level：

1. `metadata`
2. `full`
3. `raw_provider`

而不是一开始就做：

1. `capture_request`
2. `capture_preflight`
3. `capture_tools`
4. `capture_provider`
5. `capture_output`

这种“每个小 section 一个开关”的方式。

### 为什么不建议做“每个小 section 单独开关”

因为那样会很快带来：

1. 组合爆炸
2. 配置难懂
3. UI/后端都要理解太多排列组合
4. 调试时更难知道某条数据为什么缺失

Claude Code 更值得借鉴的不是“字段级开关”，而是：

**子系统级拆分 + 每条子系统独立开关。**

## 持久化策略

### 推荐第一阶段：本地文件 + 可选内存索引

建议目录：

- `/Users/wenjielei/Projects/claw/nanobot/<workspace>/.nanobot/debug/traces/`

推荐文件组织：

1. 每个 session 一个目录
2. 每个 turn 一个 JSON 文件

示例：

```text
.nanobot/debug/traces/
  ws_debug-123/
    turn-001.json
    turn-002.json
```

优点：

1. 简单
2. 易查看
3. 易被本地 UI 读取

### 后续可选

1. 最近 N 条 trace 的内存 ring buffer
2. UI 直接请求最近 trace 列表
3. 实时推送 debug event

## 本地 UI 展示建议

本地 UI 不需要一开始做得很重。

建议 v1.5 / v2 风格：

### 每个 turn 增加一个 Debug 面板入口

点开后展示：

1. `Request`
2. `Preflight`
3. `Prompt / Context`
4. `LLM`
5. `Tools`
6. `Output`

### 最有价值的 UI 字段

1. `session_key / turn_id / trace_id`
2. `history_count`
3. `memory_query`
4. `external_memory preview`
5. `system prompt / provider messages`
6. `tool calls`
7. `latency / token usage`
8. `final event`

### UI 工作模式建议

1. 默认关闭 debug 面板
2. 用户在本地 UI 中手动打开 debug mode
3. 后端只有在 debug mode 开启时才保留高成本 trace

## 与当前架构的映射

### 已经具备的条件

1. `RuntimeRequest`
2. `RuntimeEvent`
3. `QueryPreflightPipeline`
4. 本地 debug UI
5. `TranscriptStore` / `SessionStore` 已清晰分层

这些都让 Turn Trace 很容易落地。

### 最自然的接入点

1. `AgentRunner`
   - 创建 trace id
   - 初始化 collector
2. `QueryPreflightPipeline`
   - 记录 preflight 产物
3. `AgentLoop._run_agent_loop(...)`
   - 记录 provider 请求 / tool 步骤 / 最终 event
4. `webui_server`
   - 提供 debug trace 查询接口

## Claude Code 可借鉴点

Claude Code 在这个问题上的一个重要启发是：

**它并没有把可观测性做成单一“大 trace 对象”，而是拆成了多条职责明确的线。**

从源码和架构分析来看，比较值得借鉴的是下面这些做法：

### 1. transcript 和 debug 明确分开

Claude Code 明确区分：

1. transcript
   - exact raw conversation history
2. debug / diagnostics
   - 调试和系统排查信息

这和 nanobot 当前的 `TranscriptStore` 方向是一致的。

对 nanobot 的启发：

1. `TranscriptStore` 继续只负责 exact history
2. `TurnTrace` 不要承担 transcript 职责
3. progress / diagnostics / prompt dump 不要混进 transcript

### 2. debug 是 opt-in，而不是默认全开

Claude Code 的 debug 模式是显式开启的，支持：

1. `--debug`
2. `--debug=pattern`
3. `--debug-file`
4. log level/filter

这说明它不把高成本 observability 当成默认常态。

对 nanobot 的启发：

1. `debug_mode` 应该是显式开启的
2. 默认不记录完整 prompt/context dump
3. UI 和后端都应该把 debug 能力当成“开发模式能力”

### 3. “提供给模型的 context” 可以按需导出

Claude Code 有单独的 prompt dump 能力，会保存：

1. init/system/tools
2. 新的 user messages
3. response

而且这些是 append-only 的调试工件，不是 transcript。

对 nanobot 的启发：

1. “本轮实际提供给模型的 context” 应该成为正式可查看对象
2. 这类数据更适合进入 trace / dump，而不是普通 transcript
3. 最值得先落的其实是：
   - preflight history
   - memory query
   - external memory
   - runtime messages
   - provider-normalized messages

### 4. profiling 应该是单独 subsystem

Claude Code 把 profiling 明确拆成：

1. query profiler
2. headless profiler

而不是把 timing 混进普通 debug log。

对 nanobot 的启发：

1. preflight timing
2. provider timing
3. tool timing
4. total turn timing

应该作为 trace/profiler 的结构化字段存在，而不是零散日志。

### 5. diagnostics 与敏感调试数据分开

Claude Code 还有一条很重要的边界：

1. debug logs
   - 可以比较详细
2. diagnostics-no-PII
   - 明确不能带 prompt、路径、项目名等敏感内容

对 nanobot 的启发：

1. 不同类型的 observability 数据不应混成一份日志
2. 后面如果要补系统级诊断，建议也单独保留一条 no-PII 诊断线

## 对 nanobot 的修正建议

结合 Claude Code 的经验，这份设计需要强调一件事：

**我们不应该一上来就把所有可观测性都塞进一个巨大的 `TurnTrace`。**

更合适的结构是：

1. `TranscriptStore`
   - exact raw history
2. `TurnTrace`
   - 本轮内部处理过程的结构化摘要
3. `Prompt / Context Dump`
   - 更完整的模型输入工件，按 debug mode 开启
4. `Profiler`
   - timing / latency / usage
5. `Diagnostics`
   - 更轻、更安全的系统级诊断

其中，当前 nanobot 最适合先做的是：

1. 一个轻量 `TurnTrace`
2. 可选的 prompt/context dump
3. preflight + model + tool 的结构化 timing
4. message 级别的轻量关联，而不是完整 graph

而不是一开始就复制 Claude Code 那种更成熟、更分散的完整 observability 面。

## 推荐实施顺序

### Phase 1: 后端结构化 trace，先不接 UI

实现：

1. `TurnTrace`
2. `TraceCollector`
3. debug mode 配置
4. 本地 JSON 文件落盘

记录范围：

1. request
2. preflight metadata
3. runtime messages
4. provider messages
5. final event

这是最推荐的第一步。

### Phase 2: 引入 `message_id`

实现：

1. 在 `RuntimeMessage` 上增加 `message_id`
2. transcript persisted entry 保留 `message_id`
3. session persisted entry 保留 `message_id`
4. `TurnTrace` 记录关键 message id 关联字段

目标：

1. 让 transcript / session / trace / UI 能围绕同一条消息做对照
2. 不改变 transport event 的基本语义
3. 不引入 parent graph 复杂度

### Phase 3: 增加 tool / provider 摘要

补：

1. tool steps
2. latency / usage
3. finish reason

### Phase 4: UI 可视化

补：

1. debug trace 列表 API
2. 单 turn trace 读取 API
3. 本地 UI debug panel

### Phase 5: 更强实时化（可选）

补：

1. 实时 debug events over WS
2. 更强过滤和级别切换

## 具体实施计划

下面给一个更偏工程落地的实现顺序。

### Step 1: 先落后端最小 TurnTrace

文件候选：

1. `nanobot/core/turn_trace.py`
2. `nanobot/core/trace_collector.py`
3. `nanobot/agent/runner.py`
4. `nanobot/agent/query_preflight.py`
5. `nanobot/agent/loop.py`

实现内容：

1. 定义 `TurnTrace`
2. 定义 `TraceCollector`
3. `AgentRunner` 在每轮创建 collector
4. `QueryPreflightPipeline` 记录 preflight 结果
5. `AgentLoop` 记录最终 `RuntimeEvent`

先不要做：

1. UI
2. tool step 细粒度采集
3. raw provider payload

### Step 2: 引入 `message_id`

文件候选：

1. `nanobot/core/runtime_messages.py`
2. `nanobot/session/jsonl_transcript_store.py`
3. `nanobot/session/jsonl_session_store.py`
4. `nanobot/tests/`

实现内容：

1. `RuntimeMessage` 增加 `message_id`
2. persisted transcript/session entry 带上 `message_id`
3. trace 记录 message-id 关联字段

重点要求：

1. 保持向后兼容读取老 session / transcript
2. 不要求 provider message 和 transport event 全量携带 `message_id`

### Step 3: 增加 timing 和 provider/tool 摘要

实现内容：

1. preflight timing
2. provider latency / usage / finish reason
3. tool step 摘要

建议只记录摘要，不先保存所有 raw payload。

### Step 4: 增加本地 debug trace 文件落盘

建议目录：

1. `.nanobot/debug/traces/<session_key>/<turn_id>.json`

实现内容：

1. debug mode 开启时才写
2. 默认只写 metadata/full-turn 的结构化 trace
3. raw provider payload 单独作为更高等级开关

### Step 5: 再接本地 UI

实现内容：

1. debug trace 列表接口
2. debug trace 详情接口
3. UI 每轮消息旁边的 debug panel

这样能保证：

1. 后端 trace 语义先稳定
2. UI 只是消费方，不反过来绑架后端结构

## 当前不建议做的事情

1. 不要把 transcript 和 trace 合并
2. 不要一上来记录所有原始 provider payload
3. 不要把大量 debug print 散落到 `AgentLoop`
4. 不要让 UI 默认总是显示 debug 面板
5. 不要为了 observability 再把 `AgentLoop` 重新变胖
6. 不要把 `message_id` 误当成所有 transport event 的统一 id

## 一句话总结

建议把 nanobot 的调试可观测性正式收成：

**“每轮请求一个结构化 `TurnTrace`，后端按 debug mode 记录，UI 按需查看。”**

这会比零散日志更适合排查：

1. prompt/context 问题
2. retrieval 问题
3. tool 调用问题
4. transport / UI 展示问题
