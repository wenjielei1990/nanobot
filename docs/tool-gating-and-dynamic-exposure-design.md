# Tool Gating 与 Dynamic Tool Exposure 设计

状态：Deferred（2026-06-30）  
日期：2026-06-30  
主题：降低每轮 provider call 的 `tool_schemas` 固定 prompt 成本，同时为未来大规模工具生态打基础

---

## 0. 状态与结论（2026-06-30 更新）

**结论：Deferred。** 现阶段不实施完整方案，只保留 Phase 1（给 Tool 加 metadata + trace 观测）作为低成本的数据积累，其余（§2 起）搁置。

**为什么 Defer：和 prompt cache 直接对冲。**

Prompt cache 按「字节前缀」匹配，顺序是 `tools → system → messages`，第一个变化点之后全部 miss。`tool_schemas` 恰好在最前端、且跨 call 稳定 —— 所以当前那约 46% 绝大部分是廉价的 cache-read，而非真实边际成本。动态暴露会改动这个最前端的 tools 块，把其后的 system + history 缓存一并作废：省下几百个 schema token，赔上几千个本可 cache-read 的 token，**净收益很可能为负**。

这也解释了为什么现在的 ReAct 多轮 loop 已经是省钱的：`system + tools + history` 这个大前缀整轮不变，只在末尾追加 tool result → 全程命中缓存。真正会增长、值得优化的是末尾的 history / tool results（见 prompt-history-compaction 那条线），而不是动前缀的 tools。

### 0.1 真要做时的两种形态（核心权衡：缓存 vs 原生参数校验）

native function calling 的 `tools` 是顶层参数，永远排在 system + messages 之前，**无法把一部分工具物理挪到对话末尾还保持原生可调用**。所以「常驻放前面、动态加到后面」这个直觉对，但落地只有两条路：

| 方案 | 机制 | Prompt cache | 原生参数校验 | 适用场景 |
|---|---|---|---|---|
| **A. 全 native，激活即追加到 `tools`** | 搜索到的工具加入 `tools=[...]` | 激活那一轮 miss 一次，turn 内之后稳定 → **成本有界** | ✅ 全程保留 | 工具数中等、激活不频繁 |
| **B. 核心 native + 长尾文本** | 常驻核心工具走 `tools`（进缓存）；动态/长尾工具 schema 以**文本注入靠后的 message**，经解析式 `invoke_tool` 调用 | ✅ 前缀稳定 | ❌ 动态那批退回解析式，失去结构校验 | MCP / 上百工具的长尾 |

方案 B 本质上就是 §3.2 否掉的 `invoke_tool`，但**只用在长尾**：它是唯一能把工具「放到 prefix 之后」的物理手段，代价是那批工具失去 native 校验。

**推荐的将来形态**：A、B 混合 —— **核心常驻工具走 native（精准、进缓存）**，**MCP / 长尾工具走 B 的「尾部文本 catalog + 解析式调用」（便宜、不砸缓存）**。等于把下文的五阶段方案改写成「缓存友好版」。

### 0.2 重启触发条件

MCP / Apple apps / home automation 等使工具数量增长到**几十～上百个**时再重启：届时 tools 块的绝对体积大到即便损失一次缓存也值得 gate，且模型的工具选择负担也成为真实问题。在此之前，§2 起的完整方案保持 Deferred。

---

## 1. 背景

Prompt Budget Profiler 显示，近期 trace 里 `tool_schemas` 大约占 prompt token 的 46%。这说明当前短期最大的固定成本不是 previous chat turns，而是每次 provider call 都携带完整工具 schema。

当前工具暴露方式比较直接：

1. 启动时注册一批 tools 到 `ToolRegistry`。
2. `ToolRegistry.get_definitions()` 返回全部已注册 tool schema。
3. `AgentLoop` 每次 provider call 都把全部 tool definitions 发给模型。

这带来几个问题：

1. 简单 query 也要支付完整 tool schema 成本。
2. 随着 calendar、reminders、notes、shopping、home automation、MCP 等工具增加，固定开销会持续膨胀。
3. 高风险工具（shell、file write、delete calendar event 等）默认暴露给模型，不利于安全边界。
4. 工具越多，模型选择工具的认知负担也越大。

Skills 已经有类似“先列出目录，再按需 read_skill”的分层暴露机制。Tools 也需要类似能力：常驻少量基础工具，其余工具按 query 和模型需要动态暴露。

---

## 2. 目标

V1 目标：

1. 将常驻工具 schema 从“全部工具”降到“最小基础工具集 + query 相关工具集”。
2. 支持 deterministic tool gating：在 provider call 前根据 query/channel 选择候选工具。
3. 支持模型主动发现工具：提供常驻 `search_tools` 工具。
4. 支持动态激活工具：模型搜索工具后，后端在下一轮 provider call 暴露被激活的工具 schema。
5. 保留现有 `ToolRegistry.execute()` 的强参数校验和工具执行路径。
6. 在 trace/prompt budget 中记录工具选择原因、候选工具、激活工具、节省的 schema token。
7. 默认偏保守：不确定时可以 fallback 到更大的工具集。

非目标：

1. V1 不需要立即上向量搜索。
2. V1 不需要重写所有工具。
3. V1 不默认移除安全确认机制。
4. V1 不把高风险工具通过泛用 `invoke_tool` 无约束调用。
5. V1 不追求完美 intent classification。

---

## 3. 核心判断

### 3.1 Tools 和 Skills 的关键区别

Skills 可以只显示目录，因为模型可以通过 `read_skill` 读取详细说明。

Tools 不一样：模型只能调用当前 provider call 暴露过 schema 的工具。如果 `calendar_create` 没有出现在 `tools=[...]` 里，模型无法直接发起原生 function call。

因此，tools 的动态暴露需要两步：

1. 发现：模型通过 `search_tools` 查找相关工具。
2. 激活：后端把搜索结果加入下一轮 provider call 的 `tools=[...]`。

### 3.2 不推荐 V1 只做 `invoke_tool`

可以设计一个泛用工具：

```text
invoke_tool(name, arguments)
```

这样常驻 schema 最少，但它有明显缺点：

1. 失去 provider 原生 function calling 的参数结构约束。
2. 所有参数都变成 opaque JSON，模型更容易写错。
3. 工具权限、安全边界、审计都集中到一个大入口。
4. Web UI 和 trace 会更难看懂。

因此 V1 推荐：

```text
search_tools -> activate tool schemas -> model calls native tools
```

`invoke_tool` 可以作为后续实验或特殊 MCP fallback，不作为主路径。

---

## 4. 总体架构

```mermaid
flowchart TD
    A["User query"] --> B["Preflight / Runtime Router"]
    B --> C["Tool Exposure Planner"]
    C --> D["Base resident tools"]
    C --> E["Query-gated tools"]
    D --> F["Provider call N"]
    E --> F
    F --> G{"Need more tools?"}
    G -- "No" --> H["Normal tool call / final answer"]
    G -- "Yes: search_tools" --> I["Tool Catalog Search"]
    I --> J["Activate candidate tools"]
    J --> K["Provider call N+1 with expanded tools"]
    K --> H
```

### 4.1 常驻工具集

V1 常驻工具应该非常少：

| Tool | 是否常驻 | 原因 |
|---|---:|---|
| `search_tools` | 是 | 发现和激活隐藏工具的入口 |
| `read_skill` | 可选 | skill 分层暴露入口，已有成熟模式 |
| `search_memory` | 可选 | 如果 memory 被视为基础能力，可以常驻；否则由 query gating 暴露 |
| `message` | 可选 | 取决于是否仍需要工具主动发消息 |

不建议默认常驻：

| Tool | 原因 |
|---|---|
| `exec` | 高风险，schema 固定开销大，容易误用 |
| `write_file` / `edit_file` | 有副作用，应按 coding/file intent 暴露 |
| `spawn` | 高成本/高复杂度，不应每轮默认出现 |
| `cron` | 有持久副作用，应按 scheduling intent 暴露 |
| `web_search` / `web_fetch` | 只在 external/current fact intent 暴露 |

---

## 5. Tool Metadata

当前 `Tool` 只有：

```python
name
description
parameters
execute()
```

V1 建议增加工具元数据，用于 gating、搜索、审计和安全：

```python
@dataclass
class ToolMetadata:
    name: str
    category: str
    tags: list[str]
    aliases: list[str]
    summary: str
    risk_level: Literal["read", "write", "external_side_effect", "shell", "delegation"]
    default_exposed: bool = False
    channels: list[str] = field(default_factory=list)
    requires_confirmation: bool = False
    requires_trace_visibility: bool = False
```

示例：

```json
{
  "name": "web_search",
  "category": "web",
  "tags": ["web", "search", "current", "news", "weather"],
  "aliases": ["search internet", "look up", "latest"],
  "summary": "Search the web for current external information.",
  "risk_level": "read",
  "default_exposed": false,
  "channels": ["web", "voice", "telegram"]
}
```

```json
{
  "name": "exec",
  "category": "developer",
  "tags": ["shell", "terminal", "command", "debug", "script"],
  "aliases": ["run command", "execute shell"],
  "summary": "Run a shell command in the configured workspace.",
  "risk_level": "shell",
  "default_exposed": false,
  "channels": ["web", "cli"]
}
```

---

## 6. Tool Catalog

新增一个 `ToolCatalog`，负责工具发现，不直接执行工具。

职责：

1. 保存所有工具的轻量 metadata。
2. 支持 keyword/tag/BM25 搜索。
3. 后续可升级为 embedding/vector search。
4. 返回候选工具摘要，而不是完整 schema。

接口草案：

```python
class ToolCatalog:
    def list_resident_tools(self, channel: str | None) -> list[str]: ...

    def search(
        self,
        query: str,
        *,
        channel: str | None = None,
        top_k: int = 5,
        risk_policy: ToolRiskPolicy | None = None,
    ) -> list[ToolSearchResult]: ...
```

`ToolSearchResult`：

```python
@dataclass
class ToolSearchResult:
    name: str
    summary: str
    category: str
    risk_level: str
    score: float
    matched_terms: list[str]
    activation_hint: str | None = None
```

---

## 7. Tool Exposure Planner

新增 `ToolExposurePlanner`，负责每次 provider call 该暴露哪些 schema。

输入：

1. 当前 request/channel/input_mode/output_mode。
2. preflight query sketch。
3. runtime router decision。
4. 当前 turn 已激活工具集合。
5. tool search results。
6. risk policy。

输出：

```python
@dataclass
class ToolExposurePlan:
    resident_tools: list[str]
    gated_tools: list[str]
    activated_tools: list[str]
    hidden_tool_count: int
    reasons: dict[str, str]
    fallback_mode: Literal["minimal", "gated", "expanded", "full"]
```

### 7.1 V1 Deterministic Gating Rules

初版不需要复杂模型，可用 keyword + query sketch：

| Query signal | 暴露工具 |
|---|---|
| "weather", "天气", "forecast", "rain" | weather/web 相关工具 |
| "calendar", "日历", "schedule", "meeting" | calendar tools |
| "remind", "提醒", "timer", "alarm" | reminders/cron/timer tools |
| "file", "read", "write", "edit", code path | file tools |
| "run", "shell", "command", "test", "pytest" | exec |
| "search", "latest", "news", "price" | web_search/web_fetch |
| complex coding task | file tools + exec + spawn |
| voice simple factual | resident only or direct local fast path |

### 7.2 Fallback Strategy

V1 必须保守：

1. 如果 query 明确需要高风险工具，暴露相关工具但仍走确认策略。
2. 如果 query 不明确，优先 minimal + `search_tools`。
3. 如果模型调用 `search_tools` 后仍找不到合适工具，可以 fallback expanded set。
4. 开发/CLI 模式可以配置为 full exposure，避免影响 coding 体验。

---

## 8. `search_tools` Tool

`search_tools` 是常驻工具，schema 很小。

参数：

```json
{
  "query": "calendar event tomorrow 4pm",
  "top_k": 5
}
```

返回：

```text
Found tools:

1. calendar_create
   Category: calendar
   Risk: external_side_effect
   Summary: Create an Apple Calendar event.
   Activation: ask to activate if you need to create or update events.

2. reminder_create
   Category: reminders
   Risk: external_side_effect
   Summary: Create an Apple Reminder with optional due date and priority.
```

关键点：

1. `search_tools` 返回候选工具摘要。
2. 后端记录候选工具为 `pending_tool_candidates`。
3. 下一轮 provider call 可以把候选工具自动加入 `tools=[...]`，或要求模型显式请求激活。

V1 推荐自动激活 top N read-only 工具；对 write/side-effect/shell 工具可以激活 schema，但执行仍需要风险策略确认。

---

## 9. Dynamic Activation

### 9.1 Turn-Scoped Activation

工具激活默认只在当前 turn 生效。

```python
class ToolExposureState:
    activated_tools: set[str]
    searched_queries: list[str]
    search_results: list[ToolSearchResult]
```

生命周期：

1. turn 开始时为空。
2. preflight gating 加入一批工具。
3. 模型调用 `search_tools`。
4. catalog 返回候选工具。
5. planner 将候选加入 `activated_tools`。
6. 下一轮 provider call 暴露这些工具。
7. turn 结束后清空。

### 9.2 Session-Scoped Pinning（后续）

未来可以允许某些 session/channel 固定常用工具：

```json
{
  "session_key": "voice:main",
  "pinned_tools": ["weather_forecast", "calendar_create", "reminder_create"]
}
```

V1 先不做，避免状态复杂。

---

## 10. Provider Call 流程

V1 修改后的 AgentLoop 概念流程：

```python
exposure_state = ToolExposureState()

while iteration < max_iterations:
    plan = tool_exposure_planner.plan(
        request=request,
        query_sketch=prepared_turn.query_sketch,
        exposure_state=exposure_state,
        iteration=iteration,
    )
    tool_definitions = tool_registry.get_definitions(names=plan.exposed_tools)

    response = provider.chat_with_retry(messages, tools=tool_definitions)

    if response calls search_tools:
        results = tool_catalog.search(...)
        exposure_state.activate(results)
        append tool result
        continue

    execute normal tool calls
```

重点：`tool_definitions` 不再在 `_run_agent_loop` 开始时固定一次，而是每次 iteration 根据 plan 动态生成。

---

## 11. Observability

Prompt Budget Profiler 已经能显示每轮 provider call 的 `tool_schemas`。需要增加 Tool Exposure Trace：

```json
{
  "tool_exposure": {
    "iteration": 1,
    "mode": "gated",
    "resident_tools": ["search_tools", "read_skill"],
    "gated_tools": ["web_search", "web_fetch"],
    "activated_tools": [],
    "hidden_tool_count": 9,
    "reasons": {
      "web_search": "query matched current/external fact intent"
    },
    "estimated_hidden_schema_tokens": 1320
  }
}
```

Web UI 建议：

1. Provider Call 卡片中增加 `Tool Exposure` folded section。
2. Prompt Budget 中继续显示实际暴露的 `tool_schemas`。
3. 如果工具被 hidden，显示 hidden count 和 estimated saved tokens。
4. `search_tools` 的 tool step 显示候选工具和激活结果。

---

## 12. Safety 与权限

Dynamic tool exposure 不能只为了省 token，也应提升安全性。

### 12.1 Risk Levels

| Risk | 示例 | 策略 |
|---|---|---|
| read | `web_fetch`, `read_file` | 可按需暴露 |
| write | `write_file`, `edit_file` | 需要 query intent 明确 |
| external_side_effect | calendar/reminder/email | 执行前可能需要确认 |
| shell | `exec` | 默认不暴露给 voice/telegram |
| delegation | `spawn` | 只在复杂任务或 dev mode 暴露 |

### 12.2 Channel Policy

| Channel | 默认策略 |
|---|---|
| voice | 最小工具集，偏生活助理工具，避免 shell/file write |
| telegram | 生活助理工具 + explicit session controls，谨慎 side effects |
| web ui | 可暴露更多工具，适合 debug/coding |
| cli/dev | 可配置 full exposure |

---

## 13. 搜索实现策略

### 13.1 V1：Keyword + Tags

V1 用 deterministic matching：

1. name exact / alias match
2. tag overlap
3. category boost
4. query sketch boost
5. channel/risk filter

优点：

1. 无依赖。
2. 延迟低。
3. 行为可解释。
4. 易测试。

### 13.2 V2：BM25

工具数量增长到几十个后，可以用 BM25：

```text
document = name + summary + tags + aliases + parameter descriptions
```

### 13.3 V3：Embedding / Vector Search

当工具数量增长到上百个，尤其是 MCP tools 很多时，再加 embedding index：

1. 每个工具 metadata 建一个 embedding。
2. query embedding 搜索 top K。
3. keyword/tag/risk rerank。
4. 仍然保留 deterministic hard filters。

不建议 V1 直接上 embedding，因为现在工具少，主要问题不是召回，而是暴露策略和安全边界。

---

## 14. 配置建议

```json
{
  "tools": {
    "exposure": {
      "mode": "auto",
      "resident": ["search_tools", "read_skill"],
      "maxGatedTools": 5,
      "maxActivatedTools": 6,
      "fallbackMode": "expanded",
      "voiceMode": "minimal",
      "devMode": "full"
    }
  }
}
```

模式：

| Mode | 行为 |
|---|---|
| `full` | 暴露所有工具，接近当前行为 |
| `gated` | 常驻 + deterministic selected tools |
| `minimal` | 只暴露常驻工具 |
| `auto` | 根据 channel/debug/dev/query 自动选择 |

---

## 15. V1 实施计划

### Phase 1：观测与 metadata

1. 给每个 Tool 添加 metadata。
2. ToolRegistry 支持按 names 返回 definitions。
3. Trace 增加 `tool_exposure` 字段。
4. Web UI 显示 exposure plan。

不改变默认行为，仍然 full exposure。

### Phase 2：Deterministic Gating Shadow Mode

1. 实现 ToolExposurePlanner。
2. 每轮计算 gated plan，但实际仍发 full tools。
3. trace 对比：
   - full schema tokens
   - gated schema tokens
   - estimated saved tokens
   - hidden tools 是否包含实际使用工具

目标：用真实 trace 评估 gating 是否安全。

### Phase 3：启用低风险 gating

1. voice/simple query 默认 minimal。
2. web/cli debug 默认仍 full。
3. read-only tools 可按 query gating 暴露。
4. side-effect/shell/delegation 工具先保持保守。

### Phase 4：`search_tools` + dynamic activation

1. 新增常驻 `search_tools`。
2. 支持 search result 激活到下一轮 provider call。
3. trace 记录 search query、results、activated tools。
4. UI 显示 dynamic activation。

### Phase 5：向量搜索与 MCP 大规模工具

1. 工具 metadata 建索引。
2. BM25 或 embedding 检索。
3. 加 rerank 和 risk hard filters。
4. 针对 MCP 工具做 server/category 层级暴露。

---

## 16. 评估指标

Prompt 成本：

1. `tool_schemas` tokens / prompt tokens
2. exposed tool count
3. hidden schema estimated tokens
4. total prompt tokens reduction

行为质量：

1. correct tool selected rate
2. search_tools usage rate
3. fallback-to-expanded rate
4. missing-tool failure rate

延迟：

1. first provider call latency
2. extra round-trip rate caused by `search_tools`
3. total turn latency

安全：

1. high-risk tool exposure count
2. high-risk execution attempts
3. confirmation-trigger rate

---

## 17. 主要风险

### 17.1 Tool 漏暴露

如果 gating 没有暴露需要的工具，模型可能回答“做不了”，或者误用其他工具。

缓解：

1. Shadow mode 先评估。
2. `search_tools` 常驻。
3. fallback expanded tools。
4. trace 中记录 missing tool symptoms。

### 17.2 额外 round trip

`search_tools` 可能增加一轮 provider call，影响 latency。

缓解：

1. simple/high-confidence query 走 deterministic gating。
2. 常见生活助理工具可按 channel pin。
3. 只有不确定时才 search。

### 17.3 Search 结果不准

工具搜索如果召回差，会让模型找不到能力。

缓解：

1. 手写 tags/aliases。
2. query sketch boost。
3. V2 加 BM25。
4. V3 加 embedding。

### 17.4 安全边界变复杂

动态暴露工具后，权限判断必须集中。

缓解：

1. Tool metadata 标准化 risk level。
2. ToolExposurePlanner 和 execution confirmation 分开。
3. 暴露 schema 不等于允许执行。
4. 高风险工具执行仍走 approval/confirmation。

### 17.5 Prompt cache 失效（关键，见 §0）

动态改动 tools 块会让其后的 system + history 缓存一并失效（前缀在 tools 处就断了）。这是本方案最可能令其整体不划算的风险，也是当前标 Deferred 的主因。

缓解：

1. 一个 turn 内工具集只在 preflight 决定一次，不每 iteration 变。
2. Shadow mode 的「saved tokens」必须算成 **cache-adjusted**，并把 cache-miss 成本计入，否则会高估收益。
3. 长尾工具走 §0.1 方案 B 的尾部文本注入，避免改动 prefix。

---

## 18. Open Questions

1. `read_skill` 是否应该永远常驻，还是也纳入 gating？
2. voice channel 默认 resident tools 应该包括哪些？
3. `search_memory` 应该是常驻能力，还是 query-gated tool？
4. `web_search/web_fetch` 应该作为一组工具暴露，还是拆成 search-only / fetch-on-demand？
5. 高风险工具是否允许由 `search_tools` 动态激活 schema，还是必须 preflight 明确命中？
6. dev/CLI 模式是否默认保持 full exposure？
7. Tool metadata 放在 Tool class 内，还是单独 registry/catalog 文件？

---

## 19. 推荐结论

推荐采用分阶段 hybrid 方案：

1. 短期先做 metadata + shadow gating，验证 token 节省和漏工具风险。
2. 中期启用 deterministic gating，减少明显不需要的工具 schema。
3. 再加入 `search_tools` + dynamic activation，让模型能主动发现隐藏工具。
4. 等工具数量明显增长后，再上 BM25/embedding。

这条路线能同时解决：

1. `tool_schemas` 固定 prompt 成本过高。
2. 工具数量增长后的模型选择负担。
3. 高风险工具默认暴露的安全问题。
4. 未来 MCP / Apple apps / home automation 工具体系扩展后的可维护性。
