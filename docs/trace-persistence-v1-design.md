# Trace Persistence V1 设计

状态：草稿  
日期：2026-04-04

## 背景

当前 nanobot 已经有一条比较完整的单轮 trace 采集链路：

1. `AgentRunner` 为每轮请求创建 trace collector
2. `QueryPreflightPipeline` 记录 preflight 结果
3. `AgentLoop` 记录 provider 调用摘要和 tool step
4. `TraceManager.finish(...)` 在 turn 结束时组装 `TurnTrace`

相关代码：

- `/Users/wenjielei/Projects/claw/nanobot/nanobot/core/turn_trace.py`
- `/Users/wenjielei/Projects/claw/nanobot/nanobot/core/trace_collector.py`
- `/Users/wenjielei/Projects/claw/nanobot/nanobot/core/trace_manager.py`
- `/Users/wenjielei/Projects/claw/nanobot/nanobot/agent/runner.py`
- `/Users/wenjielei/Projects/claw/nanobot/nanobot/agent/loop.py`
- `/Users/wenjielei/Projects/claw/nanobot/nanobot/transport/ws_gateway.py`

当前 trace 的主要问题不是“采集不到”，而是“保存不住”：

- `TraceManager` 现在只把最近 trace 放在内存 `deque`
- `WebSocketGateway` 查询 trace 也只查当前进程内存
- 进程一重启，之前的 trace 全部丢失

这不会影响运行正确性，但会明显伤调试体验，尤其是：

1. 崩溃前最后几轮 trace 无法回看
2. 刚复现完问题、重启服务后 trace 消失
3. 本地 Web UI 无法稳定查看历史 trace

## 结论先行

建议做一个很薄的 **Trace Persistence V1**：

1. 仅在 trace 启用时写 trace 文件（`debug_mode` 或 `NANOBOT_DEBUG_TRACE`，与现有 `TraceManager` 一致）
2. 默认只写结构化摘要 trace，不写 raw provider payload
3. 仍保留当前的 in-memory recent trace ring buffer
4. `get_trace(session_key, trace_id)` 先查内存，再按 **session + trace** 查磁盘（见下文「磁盘查询键」）
5. 先不做完整 trace history UI，只先把“可持久化、可回看、可按 session + trace 读取”打通

一句话：

**trace 先落成 workspace-local debug artifact，再逐步接 list API / UI。**

## 为什么现在值得做

当前几条边界已经比较清楚：

1. `TranscriptStore`
   - exact raw conversation history
   - durable truth for replay / recovery
2. `SessionStore`
   - active working set checkpoint
   - warm resume cache
3. `TurnTrace`
   - 单轮请求的调试处理过程

也就是说：

- trace 不需要承担 transcript 职责
- trace 也不需要和 session checkpoint 绑在一起
- 它最自然的落点就是“独立 debug artifact”

这使得 trace persistence 的设计可以非常薄。

## 设计目标

这次设计希望做到：

1. 让单轮 trace 在进程重启后仍可读取
2. 不改变当前 trace 数据模型
3. 不把 raw provider payload 默认持久化
4. 不把 trace 混进 transcript 或 session
5. 尽量少改 `AgentLoop`
6. 给 Web UI 留出稳定的查询入口

## 非目标

这次设计不追求：

1. 做完整 observability 平台
2. 默认实时推送所有 trace event
3. 实现复杂 trace 查询语法
4. 现在就做完整 trace history UI
5. 把 trace 存进 SQLite
6. 记录所有 raw provider request/response
7. 仅凭 `trace_id` 在磁盘上全局扫描定位文件（见「磁盘查询键」）

## 当前行为

当前 trace 生命周期大致是：

1. `TraceManager.start(request)` 判断是否启用 trace
2. 启用时补 `turn_id` / `trace_id`
3. 各阶段把调试信息写入 `TraceCollector`
4. `TraceManager.finish(...)` 调 `collector.build()`
5. trace 放入 `_recent_traces: deque[TurnTrace]`
6. `TraceManager.get_trace(trace_id)` 只在内存里查（V1 将把磁盘分支改为 `session_key` + `trace_id`）

当前行为的优点：

1. 简单
2. 热路径便宜
3. WebSocket debug 查询已经能工作

当前行为的缺点：

1. 进程重启即丢
2. 无法回看历史 trace
3. UI 无法稳定展示较早的 trace

## V1 的核心策略

推荐采用：

### 1. 内存 + 文件双层

保留现在的内存 recent ring buffer，同时新增磁盘 best-effort 落盘。

查询顺序：

1. 先查内存
2. 查不到再查文件

这样可以保留当前热路径体验，同时让历史 trace 可恢复。

### 2. debug-only

只有在 trace 本来就启用时才写文件。

也就是：

- `debug_mode` 显式开启
- 或 `NANOBOT_DEBUG_TRACE` 启用

这样可以避免默认路径下不断产生 debug 工件。

### 3. workspace-local debug artifact

trace 文件应放在 workspace 局部目录，而不是混进：

- `transcripts/`
- `sessions/`
- `~/.nanobot` 全局状态

推荐目录：

- `<workspace>/debug/traces/<safe_session_key>/`

这样更符合：

1. debug artifact 跟 workspace 绑定
2. 不干扰 transcript/session 现有目录结构
3. 后续 Web UI 本地读取更自然

### 磁盘查询键：为什么用 `session_key` + `trace_id`

落盘路径是「按 session 分子目录 + 文件名 trace_id」，因此 **从磁盘读取时必须同时知道 `session_key` 与 `trace_id`**：

1. **路径可直接构造**：`debug/traces/<safe_session_key>/<trace_id>.json`，O(1)，无需枚举整个 `debug/traces/` 树。
2. **隔离性**：即使未来 `trace_id` 生成或传参有 bug，也不会误读其他 session 目录下的文件；不依赖「UUID 几乎不会撞」这一假设来做安全边界。
3. **目录规模**：按 session 分目录，避免单目录堆积过多文件；单会话 trace 极多时再靠 retention / prune，而不是靠全局扁平文件名。

内存 recent buffer 仍可按 `TurnTrace.session_key` 与 `TurnTrace.trace_id` 同时匹配，与磁盘语义一致。

## 文件布局

推荐：

```text
<workspace>/debug/traces/
  <safe_session_key>/
    <trace_id>.json
```

示例：

```text
debug/traces/
  ws_chat-1/
    trace-abc123.json
    trace-def456.json
```

## 为什么文件名仍用 `trace_id`（在 session 子目录内）

虽然已有设计稿中也提过：

- `debug/traces/<session_key>/<turn_id>.json`

但对当前代码来说，V1 更推荐在 **每个 session 目录内** 用 `trace_id` 作为文件名。

原因：

1. 查询入口与落盘路径一致：**`(session_key, trace_id)`** → 唯一文件；`TurnTrace` 内已有 `session_key` / `trace_id`。
2. `WebSocketGateway` 的 `debug.trace.get` 需带上 **当前会话的 `session_id` 与目标 `trace_id`**，以便进程重启后仍能从磁盘加载；对现有本地 Web UI 而言，`session_id` 已在 WS envelope 中存在，无需额外新增 payload `session_key` 字段。
3. 不需要先做 `turn_id -> trace_id` 索引层；列表视图如需 turn 维度，可从 JSON 内 `turn_id` 字段展示。

结论：

- V1：`<safe_session_key>/<trace_id>.json`（查找键为 **session + trace**）
- 后续如果 UI 更偏 turn timeline，再考虑把 `turn_id` 纳入 list/index 视图

## 文件内容

直接保存：

- `TurnTrace.to_dict()`

即一个标准 JSON 文件。

不额外包裹日志 envelope，不做多余变换。

原因：

1. 现在 `TurnTrace` 结构已经够稳定
2. 文件直接可读
3. 后续 API 和 UI 也可以原样消费

## 推荐新增组件

推荐新增一个很薄的 store，例如：

- `/Users/wenjielei/Projects/claw/nanobot/nanobot/core/json_trace_store.py`

职责只做这些事：

1. `save(trace: TurnTrace) -> Path`
2. `get(session_key: str, trace_id: str) -> TurnTrace | None`
3. `list_recent(session_key: str | None = None, limit: int = 50) -> list[dict]`

它不负责：

1. trace enablement 判断
2. trace 采集
3. WebSocket transport 逻辑

它只是一个文件持久化适配层。

## `TraceStore` 推荐 API

可以先定义成下面这样：

```python
class JsonTraceStore:
    def save(self, trace: TurnTrace) -> Path: ...
    def get(self, session_key: str, trace_id: str) -> TurnTrace | None: ...
    def list_recent(
        self,
        *,
        session_key: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, object]]: ...
```

`list_recent(...)` 返回值建议先做轻量 summary，而不是整个 trace：

1. `trace_id`
2. `turn_id`
3. `session_key`
4. `created_at`
5. `request_summary`
6. `completed`
7. `error_count`

## `TraceManager` 的推荐改动

V1 最自然的接入点就是：

- `TraceManager.finish(...)`

建议改成：

1. `collector.record_final_event(event)`
2. `trace = collector.build()`
3. 如果 `trace is None`，直接返回
4. 先写入 `_recent_traces`
5. 再调用 `trace_store.save(trace)`，best-effort

### 为什么先写内存、再写文件

原因：

1. 保留当前查询路径的低延迟
2. 即使文件写失败，当前进程内的 debug 能力仍然保留
3. 文件落盘失败不应伤主流程

## 查询路径推荐

### 1. `TraceManager.get_trace(session_key, trace_id)`

建议顺序：

1. 先从 `_recent_traces` 按 `session_key` + `trace_id` 匹配（`TurnTrace` 上两者均有）
2. 查不到时再从 `trace_store.get(session_key, trace_id)` 读文件

**破坏性说明**：现有仅接受 `trace_id` 的签名需要改为带上 `session_key`，以便磁盘 fallback 可构造路径。对 WS 详情请求来说，这个 `session_key` 可以直接由现有的顶层 `session_id` 提供；HTTP 详情查询则应显式提供 session 维度参数。

可选兼容：若调用方只传 `trace_id` 且仅在 **当前进程** 内查询，可仅在内存 deque 中按 `trace_id` 兜底匹配（不推荐作为长期 API；重启后必须带 `session_key`）。

### 2. `TraceManager.get_recent_traces(...)`

V1 可以继续返回内存 recent traces，不急着混入文件系统扫描结果。

原因：

1. 当前使用点主要是当前进程内的 recent trace
2. 文件系统 recent list 更适合作为新 API
3. 避免 `get_recent_traces()` 语义突然变重

## Web UI / API V1 范围

V1 建议只做一个额外 HTTP API：

- `GET /debug/traces`

参数可先极简：

- `session_key` 可选
- `limit` 可选

返回 lightweight summaries。

现有：

- `debug.trace.get`

V1 建议继续复用现有的 WS envelope `session_id`，并携带目标 `trace_id`，以便命中磁盘上的 `debug/traces/<safe_session_key>/<trace_id>.json`。也就是说，协议层不必额外新增 payload `session_key` 字段，只需要让 gateway 在查盘时使用当前会话上下文。

这样分层更清楚：

1. 列表走 HTTP
2. 详情仍可走当前 WS debug 通道，且与磁盘路径语义一致

当然，如果想更统一，也可以后续补：

- `GET /debug/traces/{safe_session_key}/{trace_id}`  
  或 `GET /debug/traces?session_key=...&trace_id=...`

但 V1 不强求。

后续建议明确补一条 **HTTP detail fallback**：

1. 新增 `GET /debug/traces/{session_key}/{trace_id}`（或等价 query 形式）读取磁盘上的完整 trace JSON
2. Web UI 打开单条 trace 时优先继续走现有 `debug.trace.get`
3. 若 WS 未连接、超时、或进程刚重启导致仅剩磁盘工件，则自动 fallback 到 HTTP detail

这样可以避免出现“recent trace 列表能从文件里读出来，但单条详情仍因 WS 不可用而打不开”的割裂体验。

**访问控制（V1）**：`GET /debug/traces` 计划落在本地 Web UI 的 HTTP 服务上（与现有 `/debug/sessions`、`/debug/upload` 同源），**默认绑定 `127.0.0.1`**，与当前本地调试方式一致；在此前提下 **风险可控**，V1 不单独再做一层 token 鉴权。

若将来把监听改为 `0.0.0.0` 或把端口暴露到不可信网络，会话级调试数据会一并外泄；更细的加固见下文「风险和后续」。

## 是否需要 recent index 文件

V1 不建议一开始引入额外 index 文件。

原因：

1. 每个 session 目录下按文件名列出就够了
2. trace 总量在 debug 模式下通常不会太夸张
3. 先别为了列表查询引入新的状态一致性问题

### 简化策略

`list_recent(...)` 直接做：

1. 若指定了 `session_key`，只枚举 `debug/traces/<safe_session_key>/`；若未指定，再枚举 `debug/traces/` 下各 session 子目录（数据量大时建议调用方总是传 `session_key`）
2. 读取并解析完整 JSON 文件，提取 lightweight summary
3. 按 `created_at` 排序
4. 截断到 `limit`

由于 V1 采用的是“每个 trace 一个完整 JSON 文件”，这里不假设可只读 JSON 头部拿到稳定 summary；先用“完整解析 + 排序”的朴素实现即可。如果后面发现扫描代价明显，再加 index 或两段式预筛。

## 错误处理策略

trace 文件写入必须是：

- best-effort

如果写失败：

1. 记录 warning / exception
2. 不影响主 turn 成功
3. 内存 recent trace 仍保留

原因：

1. trace 是 debug artifact，不是 primary durable state
2. 不能因为 debug 持久化失败影响用户请求

### 原子写（可选）

落盘时可采用「先写临时文件再 `rename` 到目标路径」，避免进程崩溃留下半截 JSON，便于调试侧打开文件。

## 隐私 / 成本边界

默认不建议写这些高成本 / 高敏感内容：

1. raw provider request body
2. raw provider response payload
3. 全量大 tool result

V1 继续只写当前已有的结构化摘要 trace。

也就是说：

- preflight 摘要
- assembled context 摘要
- provider call summary
- tool step summary
- final event

已经足够支撑大部分调试。

## 推荐实现步骤

### Step 1

新增 `JsonTraceStore`。

内容：

1. 路径解析
2. `safe_session_key` 目录映射
3. `save(trace)`
4. `get(session_key, trace_id)`

### Step 2

给 `TraceManager` 注入可选 `trace_store`。

内容：

1. `finish(...)` 时 best-effort 落盘
2. `get_trace(session_key, trace_id)` 支持文件 fallback

### Step 3

新增 trace list API。

建议：

- `GET /debug/traces`

先服务本地 Web UI 调试历史列表。

### Step 4

Web UI 再补：

1. recent trace 列表
2. 在同一 `session_key` 下按 `trace_id` 打开详情（列表项应携带 `session_key`）

## 实现注意

以下不必全部在 V1 代码里体现，但实现与联调时建议明确，避免隐性坑。

### 1. Workspace 路径与 Web UI 一致

落盘发生在 **WebSocket 后端**（`TraceManager.finish`），列表/读盘往往在 **`webui_server` 的 HTTP** 上。两边必须解析到 **同一 workspace**（与现有 `/debug/sessions` 一致：通过同一套 `load_config` / `workspace_path` 或等价的 `_resolve_runtime_paths`）。

若后端与本地 UI 使用 **不同的配置文件或 `workspace_path`**，会出现「后端已写 `debug/traces/`，UI 却在另一个 workspace 下找」的现象。

### 2. `TurnTrace` 与 JSON 序列化

持久化使用 `TurnTrace.to_dict()` + `json.dumps`。若某字段将来混入 **不可 JSON 序列化** 的对象，整次落盘会失败；V1 虽为 best-effort，仍建议在单元测试中覆盖 **典型 trace 能完整序列化**，并在失败路径打清晰日志，避免静默丢整轮 trace。

### 3. 仓库与 `.gitignore`

`<workspace>/debug/traces/` 一般为 **本地调试产物**。若仓库或文档中存在「示例 workspace」目录，宜在模板或说明中提示 **勿提交** 该目录（与 transcript/session 工件同类处理）。

### 4. 列表与「从未启用 trace」的会话

持久化仅在 **trace 启用** 的轮次发生。许多 session 在 transcript 中有历史，但 **`debug/traces/<session>/` 可能为空**。列表 API 与 UI 应把 **空目录 / 空列表** 视为常态，并做好空状态说明，避免被误认为 bug。

### 5. 多进程与并发

同一 workspace 下多进程各写各的 `trace_id`（当前为 UUID）时，文件名一般不冲突。若将来存在 **固定或可预测的 `trace_id`**（例如测试注入），需注意并发写同一文件的覆盖风险。

### 6. `get_recent_traces` 与磁盘历史的语义

V1 可继续让 `get_recent_traces()` **仅反映当前进程内存**（见上文「查询路径」）。产品上与 **HTTP/文件系统列出的历史 trace** 是两套语义：前者是「本进程内热数据」，后者是「跨重启的持久化视图」。文档与 UI 文案上区分清楚，避免用户以为 recent 一定含重启前的数据。

### 7. 运维与排障

长期开启 debug 可能使 `.nanobot` 体积上升；更细的 **retention** 见「后续自然扩展」。实现阶段在落盘成功/失败时如能输出 **可解析的绝对路径**（debug 级别即可），有利于对照磁盘与 UI。

## 测试建议

### 单元测试

1. trace save 后会生成正确路径的 JSON 文件
2. `get(session_key, trace_id)` 能从磁盘读回 `TurnTrace`
3. session key 中带 `:` 的路径会被正确安全化
4. 文件不存在时 `get(...)` 返回 `None`
5. 错误的 `session_key` 与正确的 `trace_id` 组合不会读到其他 session 目录下的文件
6. 典型 `TurnTrace` 经 `to_dict()` 可被 `json.dumps` 完整序列化（与「实现注意」§2 一致）

### 集成测试

1. trace 启用时 `TraceManager.finish(...)` 会写文件
2. trace 未启用时不会写文件
3. 内存 trace 被清掉后，`get_trace(session_key, trace_id)` 仍能从文件读回
4. 多个 trace 在同 session 目录下能被正确列出

## 风险和后续

### 当前风险

1. debug trace 目录长期可能增长
2. list API 在未指定 `session_key` 时扫描多子目录，极端情况下会变慢
3. trace 内容仍可能包含敏感上下文，需要明确它是开发模式能力

### 后续自然扩展

1. retention / prune 策略
2. **HTTP trace detail fallback**
   - 增加 `GET /debug/traces/<session_key>/<trace_id>` 之类的详情接口，直接读取持久化 trace JSON
   - Web UI 维持“WS 优先”，但在 WS 不可用、超时、或后端重启后自动回退到 HTTP detail
   - 目标是让“trace 持久化”真正闭环：不仅能列出历史 trace，也能在无 WS 的情况下查看完整详情
3. recent index 优化
4. raw provider payload 的更高等级开关
5. UI timeline / turn panel 视图
6. **HTTP debug 访问加固**（在需要非本机访问或统一安全模型时再做）：
   - 在 quickstart / 运维文档中明确：`webui_server` 使用 `--host 0.0.0.0` 或端口映射时，等同于将 `/debug/*`（含未来的 trace 列表）暴露给可达该端口的客户端；优先用 SSH 端口转发、VPN 等，而不是裸暴露。
   - 可选：环境变量共享 secret（例如请求头 `X-Nanobot-Debug-Token`）或 `NANOBOT_ENABLE_DEBUG_HTTP` 类开关，仅在为 LAN/远程调试开洞时使用。
   - 与 WebSocket debug 通道的约束策略对齐，避免出现「HTTP 很松、WS 很严」的长期分叉。

## 一句话总结

推荐把 nanobot 的 trace 持久化 V1 做成：

**“trace 启用时把 `TurnTrace` best-effort 写到 `<workspace>/debug/traces/<safe_session_key>/<trace_id>.json`；查询时用 `(session_key, trace_id)`，先查内存，再 fallback 同一路径的磁盘文件。”**

这一步复杂度低、收益高，而且非常符合当前 transcript / session / trace 三层边界。
