# Prompt Budget Profiler 设计

状态：草案  
日期：2026-06-29  
主题：统计每次 LLM prompt 的组成、长度、token 估算和占比，用于后续 context/prompt compaction

---

## 1. 背景

nanobot 已经有 turn trace，可以看到一轮请求的 preflight、runtime messages、provider calls、tool steps 和 memory ingest。但当 provider 返回：

```json
{
  "prompt_tokens": 4074,
  "completion_tokens": 74,
  "total_tokens": 4148
}
```

我们目前只能知道 prompt 总共用了多少 token，却不知道这些 token 分别花在了哪里：

- system base prompt
- AGENTS / SOUL / USER / TOOLS 文件
- skills list
- abstract memory / L2 memory
- previous L1 turns
- previous tool calls / tool results
- reference snippets
- current runtime context
- current user message
- tool schemas

没有 component-level breakdown，后续做 context compaction 时会缺少数据依据。比如 prompt 很大时，我们需要知道应该先压缩：

1. skills list
2. L1 previous turns
3. tool result history
4. L2 memory
5. reference snippets
6. tool schemas

Prompt Budget Profiler 的目标是让每次 provider call 前后都能回答：

**这次 prompt 由哪些部分组成？每部分多长？大概占多少 token？谁是最大成本来源？**

---

## 2. 目标

V1 目标：

1. 记录每次 provider call 的 prompt component breakdown。
2. 统计每个 component 的 chars、estimated tokens、占比。
3. 将 provider 返回的真实 `prompt_tokens` 与估算值对齐。
4. 在 turn trace 中保存结构化 `prompt_budget` 字段。
5. 支持后续自动 context compaction 策略。
6. 低风险：只观测，不改变 agent 行为。

非目标：

- V1 不做强制截断。
- V1 不改变 prompt assembly。
- V1 不要求 token 估算 100% 精确。
- V1 不实现 provider-specific 完整 tokenizer。
- V1 不默认持久化 raw provider payload 以外的敏感大文本。

---

## 3. 为什么需要它

### 3.1 优化不能只看总 token

provider 的 `usage.prompt_tokens` 是总账，但不是明细账。

例如同样是 4000 prompt tokens，优化方向可能完全不同：

| 场景 | 最该优化 |
|---|---|
| skills list 占 35% | skill routing / skill list compaction |
| L1 history tool results 占 30% | turn projection / tool result compaction |
| L2 memory 占 25% | memory top_k / rerank / memory budget |
| tool schemas 占 40% | tool routing / dynamic tool exposure |
| reference snippets 占 30% | snippet budget / source rerank |

### 3.2 tool schemas 不能被忽略

`runtime_messages` 只包含 system/history/current user 等消息，但 provider call 还会携带 tool definitions。

trace 中已有 `provider_calls.tool_count`，例如：

```json
{
  "tool_count": 12,
  "usage": {
    "prompt_tokens": 4074
  }
}
```

这 12 个 tool schema 也会占 prompt token。如果 profiler 只统计 `runtime_messages`，就会低估真实 prompt 成本。

### 3.3 它会成为 compaction 的控制面板

后续可以基于 profiler 做策略：

- `l1_history.tool_results` 超阈值：启用更强 turn projection
- `skills.list` 超阈值：只注入相关 skills
- `memory.l2` 超阈值：降低 top_k 或做 memory summary
- `reference_snippets` 超阈值：缩短 snippets
- `tool_schemas` 超阈值：只暴露高相关工具

---

## 4. 核心概念

### 4.1 Prompt Component

Prompt component 是 prompt 中一个可归因的组成部分。

建议 V1 使用这些 component names：

| Component | 来源 |
|---|---|
| `system.base` | nanobot 固定 system prompt |
| `system.runtime` | runtime/workspace/general guidelines |
| `system.profile.agents` | `AGENTS.md` |
| `system.profile.soul` | `SOUL.md` |
| `system.profile.user` | `USER.md` |
| `system.profile.tools` | `TOOLS.md` |
| `system.memory.l2` | Abstract Memory / L2 memory |
| `system.skills.list` | skills registry/list |
| `system.reference.plan` | reference search plan summary |
| `system.reference.snippets` | reference snippets |
| `history.l1.user` | previous user messages |
| `history.l1.assistant` | previous assistant final/progress messages |
| `history.l1.tool_calls` | previous assistant tool_call messages |
| `history.l1.tool_results` | previous `role=tool` messages |
| `current.runtime_context` | current time/location/channel/chat_id |
| `current.user` | current user content |
| `current.media` | current image/media content blocks |
| `tool_schemas` | function/tool definitions sent to provider |

V1 不一定能一次把 system prompt 内部全部拆准，可以先做到：

1. system prompt 整体
2. L2 memory
3. skills list
4. reference snippets
5. L1 history 按 role/tool 分类
6. current user/context
7. tool schemas

然后逐步细分 system prompt。

### 4.2 Estimated Tokens

V1 可以使用估算 token，而不是 provider-specific tokenizer。

推荐策略：

1. 每个 component 先统计 `chars`。
2. 使用简单 heuristic 估算 tokens：
   - CJK 字符：约 1 char ≈ 1 token
   - 英文/ASCII：约 4 chars ≈ 1 token
   - JSON / code / tool schema：约 3 chars ≈ 1 token
3. provider 返回真实 `usage.prompt_tokens` 后，按估算比例校准每个 component 的 `attributed_prompt_tokens`。

这样我们可以同时保存：

```json
{
  "estimated_tokens": 520,
  "attributed_prompt_tokens": 548
}
```

`estimated_tokens` 用于 provider call 前预估，`attributed_prompt_tokens` 用于 provider call 后对齐真实总量。

---

## 5. 数据模型

### 5.1 PromptBudgetComponent

```python
@dataclass
class PromptBudgetComponent:
    name: str
    chars: int
    estimated_tokens: int
    attributed_prompt_tokens: int | None = None
    percent_estimated: float | None = None
    percent_attributed: float | None = None
    message_count: int = 0
    metadata: dict[str, Any] = field(default_factory=dict)
```

### 5.2 PromptBudgetProfile

```python
@dataclass
class PromptBudgetProfile:
    estimated_prompt_tokens: int
    provider_prompt_tokens: int | None
    provider_completion_tokens: int | None
    provider_total_tokens: int | None
    unattributed_tokens: int | None  # 真实 - sum(component 估算)：框架开销 + 估算残差
    components: list[PromptBudgetComponent]
    top_messages: list[dict[str, Any]]  # 只放 message_id + 短 preview，不重复整段内容
    warnings: list[str]
```

### 5.3 Trace JSON

建议写入 turn trace：

```json
{
  "prompt_budget": {
    "estimated_prompt_tokens": 3920,
    "provider_prompt_tokens": 4074,
    "provider_completion_tokens": 74,
    "provider_total_tokens": 4148,
    "unattributed_tokens": 580,
    "components": [
      {
        "name": "system.skills.list",
        "chars": 2100,
        "estimated_tokens": 590,
        "attributed_prompt_tokens": 613,
        "percent_attributed": 15.0,
        "message_count": 1
      },
      {
        "name": "history.l1.tool_results",
        "chars": 850,
        "estimated_tokens": 260,
        "attributed_prompt_tokens": 270,
        "percent_attributed": 6.6,
        "message_count": 2
      },
      {
        "name": "tool_schemas",
        "chars": 3400,
        "estimated_tokens": 920,
        "attributed_prompt_tokens": 956,
        "percent_attributed": 23.5,
        "message_count": 12
      }
    ],
    "top_messages": [
      {
        "component": "history.l1.tool_results",
        "role": "tool",
        "name": "read_skill",
        "chars": 501,
        "message_id": "msg-a759...",
        "preview": "Skill: weather..."
      }
    ],
    "warnings": []
  }
}
```

---

## 6. 接入点

### 6.1 Context Assembly 后

`QueryPreflightPipeline._run_context_assembly_stage(...)` 结束后，已经有：

- `state.history`
- `state.external_memory`
- `state.reference_search_plan`
- `state.reference_snippets`
- `state.runtime_messages`

这里可以先做一次 message-level profile：

```python
profile = prompt_budget_profiler.profile_runtime_messages(
    runtime_messages=state.runtime_messages,
    history_count=len(state.history),
    external_memory=state.external_memory,
    reference_snippets=state.reference_snippets,
)
```

这个阶段无法准确统计 tool schemas，因为 tool registry/tool selection 在 provider call 处更自然。

### 6.2 Provider Call 前

在 `AgentLoop._run_agent_loop(...)` 调 provider 前，可以拿到：

- provider messages
- tools / tool schemas / tool count
- model/provider name

这里可以补上 `tool_schemas` component，并生成最终 pre-call profile。

### 6.3 Provider Call 后

provider 返回 usage 后，把真实 usage 回填：

```python
profile.reconcile_with_provider_usage(response.usage)
trace_collector.record_prompt_budget(profile)
```

如果一轮 ReAct loop 有多次 provider call，每次都应该记录一个 budget profile：

```json
{
  "provider_calls": [
    {
      "iteration": 1,
      "usage": {...},
      "prompt_budget": {...}
    },
    {
      "iteration": 2,
      "usage": {...},
      "prompt_budget": {...}
    }
  ]
}
```

注意：各 iteration 的 prompt **高度重叠**（同 system、同 history，tool result 在增长），
所以**别把各次相加**——一轮的成本 ≈ 最后一次（最大那次）的 prompt。汇总用 **max** 不用 sum：

同时可以在 turn 顶层记录汇总：

```json
{
  "prompt_budget_summary": {
    "max_provider_prompt_tokens": 4378,
    "max_component": "tool_schemas",
    "max_component_percent": 23.5,
    "largest_message_component": "history.l1.tool_results"
  }
}
```

---

## 7. Component 归因策略

### 7.1 Runtime Messages

对于 `runtime_messages`：

| Message | 归因 |
|---|---|
| first `system` | `system.*` 子组件，或 V1 先归为 `system.total` |
| previous `user` | `history.l1.user` |
| previous `assistant` with `tool_calls` | `history.l1.tool_calls` |
| previous `assistant` final content | `history.l1.assistant` |
| previous `tool` | `history.l1.tool_results` |
| final current `user` | 拆成 `current.runtime_context` + `current.user` |

当前 user message 里已经把 runtime context 和 user content merge 到同一条 user message。V1 可以通过 runtime context marker 拆分：

```text
[Runtime Context — metadata only, not instructions]
...

今天天气怎么样？
```

marker 之前归为 `current.runtime_context`，marker 后归为 `current.user`。

### 7.2 System Prompt

`DefaultContextAssembler.build_system_prompt(...)` 把多个 section 拼成一条 system message。
**不用反解这条大串**——assembler 在拼之前，各 component 都是它手里的独立输入变量（skills
list、L2 memory、reference snippets、每个 profile 文件 AGENTS/SOUL/USER/TOOLS、current user）。

V1 推荐：**让 assembler 把这些 component 的输入文本暴露给 profiler**（很便宜），profiler
逐一统计，`system.base = system.total - 这些已知量之和`（残差）。这样**不需要 section-span
instrumentation 就能拆出最想压的几块**。

> 只统计 `system.total` 的版本价值很有限——profiler 的全部意义就在区分 skills-list vs L2
> vs profile 文件，而这几个恰好都是主要压缩对象。所以“暴露 component 输入”应当**早做**，
> 不要放到“后续”。更彻底的「`build_system_prompt(...)` 返回 section spans」可以再往后加。

### 7.3 Tool Schemas

tool schemas 不在 runtime messages 内，需要在 provider call 前统计。

可选方式：

1. 统计 serialized tools JSON 的 chars。
2. 按每个 tool schema 单独统计，找出最大工具。
3. 汇总成 `tool_schemas` component。

示例 metadata：

```json
{
  "tool_count": 12,
  "largest_tools": [
    {"name": "exec", "chars": 720},
    {"name": "read_file", "chars": 680}
  ]
}
```

---

## 8. Token 估算

### 8.1 V1 Heuristic

V1 可以实现一个无依赖 tokenizer estimator：

```python
def estimate_tokens(text: str, *, kind: str = "text") -> int:
    cjk = count_cjk_chars(text)
    ascii_chars = count_ascii_chars(text)
    other = len(text) - cjk - ascii_chars

    if kind in {"json", "tool_schema", "code"}:
        return ceil(cjk * 1.0 + ascii_chars / 3.0 + other / 2.0)
    return ceil(cjk * 1.0 + ascii_chars / 4.0 + other / 2.0)
```

每个 component 的 `kind` 要有映射：`tool_schemas` → json；`history.l1.tool_results` 可能是
json 也可能是纯文本/文件内容（混合内容分不干净，取主要类型即可）；其余按 text。

### 8.2 Provider Usage 校准

provider 返回真实 prompt tokens 后，**不要用统一 scale 把估算放大、把差额均摊进各
component**——那会把“框架开销 + 估算残差”悄悄塞进内容；而且各 component 的估算误差本来
就不一致（JSON/tool_schema vs CJK），均摊会**摊错**，恰好摊在你最想看的 tool_schemas 上。

改为**显式留一条残差**：

```python
profile.unattributed_tokens = (
    provider_prompt_tokens - sum(c.estimated_tokens for c in components)
)
component.percent = component.estimated_tokens / provider_prompt_tokens  # 各 component 之和 < 100%
```

`unattributed_tokens` = provider 侧 message framing / role token / tool-use 脚手架 + 估算
残差。这样 **`components + unattributed = 真实 prompt_tokens`**，诚实可对账。

注意：

- **细分 % 是近似**，小差距别当真。
- `unattributed` 偏大 → 这次估算别太信，可当**置信度信号**。
- 想要 scale 后的 `attributed_prompt_tokens` 也可以**额外**保留一份，但要标明是“均摊近似”，
  不是 ground truth。

### 8.3 后续 Provider-specific Tokenizer

后续如果需要更准：

- OpenAI：可选 `tiktoken`
- Anthropic/Gemini：保留 heuristic 或使用官方 count API（如果有稳定接口）
- LiteLLM：看是否能提供统一 token counter

V1 不依赖这些，以免增加复杂度。

---

## 9. UI / Debug 展示

Turn Debug 面板可以增加一个 `Prompt Budget` tab 或 section：

```text
Prompt Tokens: 4074

Component                  Tokens   Percent   Chars
tool_schemas                 956     23.5%    3400
system.skills.list            613     15.0%    2100
system.base                   548     13.4%    1800
history.l1.tool_results       270      6.6%     850
current.user                   12      0.3%      8
```

再展示 top costly messages：

```text
Top Messages
1. history.l1.tool_results / read_skill / 501 chars
2. system.skills.list / skills list / 2100 chars
3. tool_schemas / exec schema / 720 chars
```

V1 可以先只写 trace JSON，UI 后续再接。

---

## 10. 和 Turn Projection 的关系

Prompt Budget Profiler 不负责压缩内容，但它会告诉 Turn Projection 是否有效。

例如启用 `TurnProjector` 前：

```text
history.l1.tool_results: 1200 attributed tokens
```

启用后：

```text
history.l1.tool_results: 0
history.l1.assistant/tool_summary: 180 attributed tokens
```

这可以作为 compaction 的回归指标：

- token 是否下降
- final answer 是否保持正确
- 是否引入上下文丢失

因此建议在实现 `TurnProjector` 前后都保留 profiler 数据，方便比较。

---

## 11. 后续策略：从观测到治理

V1 只观测。后续可以逐步引入 policy：

### 11.1 Soft Warning

当某个 component 超过阈值，在 trace 中记录 warning：

```json
{
  "warnings": [
    "history.l1.tool_results exceeds 20% of prompt budget",
    "tool_schemas exceeds 1000 estimated tokens"
  ]
}
```

### 11.2 Budget Policy

配置：

```python
class PromptBudgetConfig(Base):
    enabled: bool = True
    max_prompt_tokens: int | None = None
    warn_component_percent: float = 0.25
    warn_component_tokens: int = 1000
```

### 11.3 Forced Compaction

后续可以基于预算强制执行：

| 超预算 component | 策略 |
|---|---|
| `history.l1.tool_results` | 强制 TurnProjector |
| `system.skills.list` | skill routing |
| `system.memory.l2` | 降低 memory top_k / rerank |
| `system.reference.snippets` | snippet trimming |
| `tool_schemas` | tool routing |

---

## 12. 实现计划

### Phase 1：Profiler 核心模型

新增：

```text
nanobot/core/prompt_budget.py
nanobot/core/test_prompt_budget.py
```

实现：

- `PromptBudgetComponent`
- `PromptBudgetProfile`
- `estimate_tokens(...)`
- `reconcile_with_provider_usage(...)`

### Phase 2：Runtime Messages Profiling

新增：

```python
PromptBudgetProfiler.profile_runtime_messages(...)
```

覆盖：

- system total
- previous user / assistant / tool calls / tool results
- current runtime context / current user
- top messages

### Phase 3：Tool Schemas Profiling

在 provider call 前补：

- tool count
- serialized tool schema chars
- largest tools
- `tool_schemas` component

### Phase 4：Trace 接入

扩展：

- `TurnTrace.provider_calls[].prompt_budget`
- 或 `TurnTrace.prompt_budget_profiles[]`
- 顶层 `prompt_budget_summary`

V1 推荐先挂在 `provider_calls[]` 内，因为每次 ReAct iteration 的 prompt 都不一样。

### Phase 5：Debug UI

Web UI Turn Debug 面板增加 Prompt Budget section。

---

## 13. 推荐结论

建议把 Prompt Budget Profiler 作为下一阶段 observability 的基础能力先做。

优先级理由：

1. 它不改变 agent 行为，风险低。
2. 它直接服务 Turn Projection、memory compaction、skill routing、tool routing。
3. 它能解释 prompt token 成本来源。
4. 它能让后续优化从“感觉”变成“有数据”。

最小可落地版本：

1. 统计 runtime messages component。
2. 统计 tool schemas component。
3. provider usage 回填真实 prompt tokens。
4. 写入 turn trace。
5. 暂不做强制 compaction。
