# Sensitive Data Redaction Design

## 背景

nanobot 会把用户输入、tool result、assistant 回复和 trace 保存下来，并在后续 turn 中重新组装成 prompt history 或 memory compression 输入。随着 knowledge store、trace debug、工具调用和长期记忆变强，敏感信息可能从一次对话扩散到多个位置。

典型风险：

- 用户在对话中说出 SSN、电话号码、地址、生日、API token 等。
- tool result 返回 private/secret fact value。
- trace/debug 文件保存完整 provider messages 和 tool results。
- 之后我们让 agent 或 Codex 去看 trace 排查问题时，敏感信息会暴露给另一个 LLM。

因此需要一个统一的脱敏策略，而不是在每个模块里临时处理。

## 目标

1. **最小暴露**：只有当前任务真正需要的敏感值才进入 LLM prompt。
2. **默认安全**：prompt history、memory compression、debug export 默认使用 redacted 视图。
3. **保留可恢复性**：脱敏后仍保留足够结构信息，让 agent 知道发生过什么、如何重新查询。
4. **本地调试可用**：本地 trace 可以选择保留 raw，但 UI/export 默认不显示 raw sensitive value。
5. **中心化规则**：脱敏逻辑集中到一个 redactor，避免散落在 projector、memory、trace、tool adapter 中。

## 非目标

- V1 不做完美 PII 识别。
- V1 不做企业级 DLP。
- V1 不阻止用户主动要求 agent 使用某个敏感值完成当前任务。
- V1 不要求删除历史 trace 文件中的旧敏感信息，只处理新写入和 UI 展示路径。

## 敏感信息分类

V1 先使用确定性规则和 knowledge sensitivity 元数据。

### Secret

应该默认不进入 prompt/history/memory/trace UI：

- API keys、tokens、passwords、private keys
- SSN
- 信用卡号
- OAuth / Authorization header

### Private

只在当前任务需要时进入当前 turn prompt；默认不进入后续 history 或 memory compression：

- 生日、完整家庭住址、电话号码、邮箱
- 医疗、儿童相关详细信息
- precise location history
- knowledge store 中 `sensitivity=private` 的 fact value

### Normal/Public

可以进入 history 和 memory，但仍应避免无意义重复。

## 核心设计

引入中心模块：

```text
SensitiveTextRedactor
  redact_text(text, context) -> RedactionResult
  redact_message(message, context) -> message
  redact_tool_result(tool_name, payload, context) -> payload/message summary
```

`RedactionResult` 包含：

```json
{
  "text": "Baby Example's birthday is [PRIVATE_DATE]",
  "findings": [
    {"kind": "birth_date", "label": "PRIVATE_DATE", "sensitivity": "private"}
  ]
}
```

V1 redactor 可以先支持：

- regex: SSN、credit card、phone、email、token-like strings
- context-aware date: 生日 / birth_date / DOB 附近的日期
- knowledge fact metadata: private/secret fact value 一律 mask

## 数据流策略

### 1. 当前 Turn Provider Messages

当前 turn 中，如果用户明确要求使用敏感值完成任务，provider 可能需要看到该值。例如：

- “我的 SSN 是 X，帮我填这个表”
- “Baby Example 的生日是什么？”

当前 turn 的 prompt 可以包含必要敏感值，但应该避免把无关敏感值一起注入。

规则：

- current user message 保持 raw，除非未来启用更强的 privacy mode。
- tool result 只返回当前任务需要的最小字段。
- `search_knowledge` 只有明确查询 private predicate 时才返回 private value。

### 2. Prompt History Projection

后续 turn 的 history 必须使用 redacted projection。

规则：

- 用户历史消息中的敏感值要 mask。
- assistant final response 中的敏感值也要 mask。
- tool result 默认不进入 history。
- tool failure 可以保留短 `error_preview`，但 error preview 也要经过 redactor。
- `search_knowledge` 成功结果保留 predicate inventory，不保留 values。
- `search_knowledge predicate_not_found` 保留 `available_predicates`，不保留 values。

示例：

```text
[Tool summary: search_knowledge ok; returned_predicates=[
  profile.birth_date(date, private, count=1),
  profile.nickname(string, normal, count=2)
]; fact values omitted.]
```

### 3. Memory Compression Input

memory compression 也必须使用 redacted view，而不是 raw transcript。

规则：

- compression input 使用 redacted `compression_messages`。
- private/secret 值不进入 compressor prompt。
- compressor 可以提取稳定事实的存在，例如“Baby Example has a recorded birth date”，但不能写出具体 private value，除非 policy 明确允许。
- 对 private/secret fact，应优先由 knowledge store 保存结构化值，而不是写入 L2 abstract memory。

### 4. Long-Term Memory Writes

memory backend 和 knowledge backend 分工：

- knowledge store 保存结构化 private/secret fact，带 sensitivity。
- abstract memory 不保存 secret。
- abstract memory 默认不保存 private value，只保存低敏感摘要。

例子：

```text
允许：The user has a baby named Example Child Fullname.
谨慎：Baby Example has a recorded birth date.
不允许默认写入：Baby Example was born on 2026-09-18.
```

### 5. Trace / Debug

trace/debug 本地存储风险低于 prompt/history，但不是零风险。用户经常会让另一个 LLM 帮忙看 trace，或者把 trace 发出去排查问题。

V1 建议：

- trace store 可以继续保存 raw local trace，方便本地开发。
- Web UI 默认显示 redacted trace view。
- Web UI 提供 `Show sensitive/raw` 本地开关，明确提示风险。
- trace export / bug report 默认只导出 redacted trace。
- provider messages、tool results、assembled context 都应支持 redacted view。

更保守的后续版本：

```text
trace_raw.json       本机调试用，可配置关闭
trace_redacted.json  UI/export 默认使用
```

## Tool Result Projection Policy

### read_file / read_skill / exec

- 大内容默认不进入 history。
- failure 保留 redacted error preview。
- exact output 需要时让 agent 重新调用 tool。

### search_knowledge

因为它是自控 tool，结果通常不会很大，但可能包含 private/secret value。

规则：

- 成功：保留命中的 predicates、value_type、sensitivity、count；不保留 values。
- predicate miss：保留 requested/resolved predicates 和 available_predicates；不保留 values。
- 如果 assistant final answer 已经显式说出某个值，后续 history 中仍要按 redaction policy 处理。

### remember_facts

- history 可以保留写入结果的 predicate/status。
- private/secret value 不进入 projection。
- needs_confirmation 的 confirmation_id 是否敏感待定，V1 可保留但不暴露 value。

## Trace UI 行为

Trace UI 每个 section 支持三种显示状态：

```text
Redacted  默认
Sensitive 本地开关显示 private，但仍隐藏 secret
Raw       本地调试开关，显示原始 trace
```

V1 可以先做：

- 默认 redacted。
- `include sensitive` 只影响 private，不影响 secret。
- secret 始终 mask，除非显式 raw debug mode。

## Implementation Plan

### Phase 1: Redactor 基础模块

- 新增 `nanobot/privacy/redactor.py`
- 实现 deterministic regex rules。
- 增加单元测试。

### Phase 2: Turn Projector 接入

- prompt projection 调用 redactor。
- compression projection 调用 redactor。
- tool error preview 也调用 redactor。
- `search_knowledge` projection 保留 predicates，不保留 values。

### Phase 3: Memory Compression 接入

- 确认 compressor 只吃 redacted compression messages。
- 增加测试：SSN / private birth_date 不进入 compression prompt。
- memory output filter 防止 private/secret value 写入 abstract memory。

### Phase 4: Trace Redacted View

- trace store 保存 raw。
- Web UI load trace 时生成 redacted payload。
- UI 增加 sensitive/raw toggle。
- export 默认使用 redacted payload。

### Phase 5: Knowledge-Aware Redaction

- `FactResult` 和 tool result projection 根据 `sensitivity` mask value。
- private/secret fact values 不进入 history/compression。
- 对 public/normal value 可以按需保留。

## Open Questions

1. `current user message` 是否在 privacy mode 下也要先脱敏再给 LLM？
2. private value 是否允许写入 abstract memory，还是必须只进 knowledge store？
3. trace raw 保存是否默认开启，还是需要配置项？
4. redaction placeholder 是否需要稳定映射，例如同一个 SSN 在同一 trace 内都显示 `[SSN_1]`？
5. 用户主动要求“记住我的 SSN”时，应该拒绝、存 secret，还是要求强确认？

## 推荐 V1 决策

- prompt history 和 memory compression 默认 redacted。
- trace 文件本地 raw 可保留，Web UI / export 默认 redacted。
- secret 永远不进 projection。
- private 不进 projection value，只保留 predicate/sensitivity/count。
- `search_knowledge` 成功和失败都只保留结构信息。
- 抽象 memory 不保存 private/secret value。
