# Knowledge Store 下一步工作计划

状态：草案  
日期：2026-07-06  
相关文档：

- `docs/memory/personal-knowledge-store-v1-brief.md`
- `docs/memory/knowledge-backend-agent-tools-design.md`
- `docs/sensitive-data-redaction-design.md`

## 1. 背景

Knowledge Store 现在已经具备 V1 的基本骨架：

- entity / fact 存储
- `remember_facts`
- `search_knowledge`
- Inspect 面板
- facts 的 subject/object 存储层强制使用 entity id

下一步不应该先扩很多新功能，而是先把数据质量和隐私边界做稳。生活助理会长期记住家庭成员、地址、生日、联系方式等信息；一旦早期数据模型和脱敏策略不稳，后面越用越难修。

## 2. 推荐优先级

### P0：Entity Merge

目标：解决重复 person/place/entity。

典型问题：

```text
Example Child Fullname
Baby Example
Baby Ex
Example Child
```

这些可能被 resolver 创建成多个 person。需要一个合并能力，把错误创建的 entity 合并到正确 entity。

建议 API：

```python
KnowledgeBackend.merge_entities(
    source_entity_id: str,
    target_entity_id: str,
    *,
    request_user_id: str,
) -> MergeResult
```

行为：

1. 将 `knowledge_facts.subject_entity_id = source` 改成 `target`。
2. 将 `knowledge_facts.object_entity_id = source` 改成 `target`。
3. 合并 aliases / tags。
4. canonical_name 默认保留 target。
5. source entity 标记 archived 或 hard delete。
6. 冲突 facts 使用现有 slot/supersede 规则处理。

Inspect UI：

- Entity detail card 增加 `Merge into...` debug action。
- V1 可以要求用户手动输入 target entity id。
- 合并前显示预览：source facts count、target facts count、alias diff。

### P1：Fact Edit / Soft Delete

目标：让 agent 能纠错，而不只是 debug hard delete。

用户场景：

```text
不对，Baby Example 的生日不是 9 月 17 号，是 9 月 18 号。
把 Example Friend 的地址删掉。
Baby Example 不是 Baby Ex，这个拼写不要用了。
```

建议能力：

- `update_fact(fact_id, value | object_entity_id)`
- `soft_delete_fact(fact_id)`
- `remove_alias(entity_id, alias)`

V1 可以先不暴露给 LLM tool，只在 Inspect UI 支持。

### P2：Profile Predicate 稳定化

目标：让人名和个人资料更可查。

建议 curated predicates：

```text
profile.full_name
profile.first_name
profile.middle_name
profile.last_name
profile.nickname
profile.gender
profile.birth_date
```

注意：

- V1 可以继续把这些字段存在 facts 表里，不急着拆到 entity columns。
- `profile.birth_date` 是 private。
- `profile.nickname` 是 multi literal。
- `profile.full_name` 写入后，writer 可以自动把 full name、first name、nickname 同步到 aliases，提升搜索质量。

### P3：Sensitive Redaction

目标：敏感值默认不进入 history、memory compression、trace export 或后续 provider prompt。

这部分建议先设计清楚，再分阶段实现。

## 3. SensitiveRef 方案

用户提出的思路：

```text
Baby Example 的生日是 XXXX/XX/XX

进入 history 后变成：

Baby Example 的生日是 get_sensitive_cache_data(id=XXXX)
```

这个方向是对的：不要让敏感值直接进入后续 prompt，但保留一个本地可恢复引用。

不过建议不要在 prompt 里放像函数调用一样的文本。更稳的形式是中性的 `SensitiveRef`：

```text
Baby Example 的生日是 [[sensitive_ref:sr_20260706_001]]
```

对应本地表：

```json
{
  "ref_id": "sr_20260706_001",
  "kind": "profile.birth_date",
  "sensitivity": "private",
  "subject_entity_id": "person:abc123",
  "value": "2026-09-18",
  "source": "history_projection",
  "expires_at": null
}
```

### 为什么不直接用 `get_sensitive_cache_data(id=...)`

因为当前 agent loop 是 ReAct 模式：

```text
LLM -> tool call -> tool result -> LLM
```

如果远端模型调用 `get_sensitive_cache_data(id)`，tool result 会再次作为 provider message 发回远端模型。这样虽然 history 脱敏了，但模型又通过 tool result 看到了原始敏感值。

所以这个能力必须有策略边界：

1. 默认不提供“返回原始敏感值给 LLM”的 tool。
2. 如果只是给用户展示，优先在本地 renderer / voice layer 替换 placeholder，不把值发给 LLM。
3. 如果需要计算，例如年龄，优先提供本地 derived tool：`calculate_age_from_sensitive_ref(ref_id)`，返回年龄而不是生日。
4. 只有用户当前 turn 明确要求使用某个敏感值，并且 policy 允许时，才把最小必要值暴露给 provider。

## 4. In-Memory Cache vs Persistent Vault

### In-memory cache

优点：

- 简单。
- 适合当前 turn 或短时间内多次 provider call。
- 不落盘，风险低。

缺点：

- 进程重启后丢失。
- 不能支持跨天 / 跨 session 的 redacted history 恢复。
- trace/history 中的 placeholder 如果没有对应 cache，就只剩一个不可解析引用。

适合场景：

- 同一个 turn 内工具链临时需要。
- provider call 之间避免重复注入 raw sensitive value。

### Persistent local vault

优点：

- 支持长期 history projection。
- 支持 trace redacted view 和 raw local view 之间切换。
- 能和 knowledge fact id 绑定。

缺点：

- 需要更多实现。
- 需要明确本地存储权限和清理策略。
- 如果不加密，本质上仍是本地明文存储，只是避免发给 LLM。

V1 推荐：

```text
SensitiveRefStore = local SQLite / JSONL wrapper
```

字段：

```text
ref_id
kind
sensitivity
subject_entity_id
fact_id
value_hash
value_encrypted_or_plain_local
source_turn_id
created_at
expires_at
```

初期可以不做加密，因为 knowledge.db 本身也在本地；但 API/UI/export 默认 redacted。

## 5. 推荐 V1 Redaction 策略

V1 决策：**当前 turn 的用户输入暂时不 mask**。这意味着当前轮如果用户直接说出生日、地址、电话等 private value，远端 provider 仍然可能看到原文。我们接受这个短期 trade-off，先把敏感信息向后续 history、memory compression、trace UI/export、tool projection 的扩散路径堵住。

原因：

1. current-turn pre-redaction 需要本地先做敏感识别、结构化抽取、占位符替换和 tool 权限控制，复杂度明显更高。
2. 如果本地抽取漏掉信息，体验和安全都会变得难以解释。
3. 现在更大的长期风险是一次敏感输入被永久带进 history、memory、trace，并在后续很多轮继续暴露。

### 5.1 Current Turn

当前用户输入默认 raw 给 provider，因为用户正在要求模型理解这句话。

后续可以加 privacy mode：

```text
current_user_message redacted by default
model sees SensitiveRef
local tools handle exact sensitive values
```

但这会明显增加系统复杂度，V1 不建议一开始就做。

V1 只要求：

- 不把 current raw user message 复制进后续 projected history。
- 不把 current raw user message 直接喂给 memory compression。
- trace UI/export 默认显示 redacted view。
- 如果本轮通过 `remember_facts` 写入了 private/secret fact，tool projection 只保留 predicate/status，不保留 value。

### 5.2 Prompt History

历史消息进入下一轮 prompt 时必须 redacted。

例子：

```text
原始：
我有个宝宝，名字叫 Example Child Fullname，小名 Baby Example，9 月 18 日出生。

history projection：
用户介绍了宝宝 Example Child Fullname，小名 Baby Example，生日为 [[sensitive_ref:sr_birth_date_001]]。
```

如果生日已经写进 Knowledge Store，则也可以更结构化：

```text
用户介绍了宝宝 Example Child Fullname，小名 Baby Example；其 profile.birth_date 已保存为 private fact。
```

第二种更适合 LLM，因为它知道“有生日这个事实”，但不需要知道值。

### 5.3 Memory Compression

memory compression 只能吃 redacted projection。

允许：

```text
Baby Example has a recorded private birth date.
```

不允许默认写入：

```text
Baby Example was born on 2026-09-18.
```

### 5.4 Trace / Debug

本地 trace 可以保留 raw，但 Web UI / export 默认 redacted。

推荐状态：

```text
Redacted  默认
Sensitive 本地手动打开，可看 private
Raw       本地 debug 模式，可看 secret，但需要显式开关
```

## 6. 这个方案是不是太复杂？

概念上不复杂，真正复杂的是把它做成“所有路径都一致”的系统。

如果一次性做完整 SensitiveRef / Vault / local substitution / derived tools，会偏重。建议拆成小阶段：

### Phase A：先做 redacted history projection

- 不引入 vault。
- private/secret 直接替换成 `[PRIVATE_DATE]` / `[SECRET]`。
- 确保敏感值不进下一轮 prompt 和 memory compression。

收益最大，复杂度最低。

### Phase B：Knowledge-aware redaction

- 对 `search_knowledge`、`remember_facts`、knowledge facts 的 private/secret value 做结构化 redaction。
- projection 保留 predicate、entity label、sensitivity，不保留 value。

### Phase C：SensitiveRefStore

- 只有当我们发现“模型经常需要知道某个敏感值存在，但又不该看到原文”时，再引入 ref store。
- 初期先服务 history/trace UI，不急着暴露给 LLM tool。

### Phase D：Local substitution / derived tools

- 本地 renderer 可以把 assistant 输出里的 ref 替换成真实值给用户看。
- derived tools 返回非敏感派生值，例如 age、是否满月、距离生日还有几天。

## 7. 明天推荐实施顺序

如果明天只做一个功能，推荐做：

```text
Entity merge + Inspect UI merge action
```

原因：

- 这是现在最容易马上遇到的数据质量问题。
- 做完后可以放心继续测试“介绍家人/朋友/地点”。
- 不涉及 provider privacy 边界，风险低。

如果明天想做隐私方向，推荐先做：

```text
Phase A: redacted history projection
```

具体任务：

1. 新增 `nanobot/privacy/redactor.py`。
2. 支持 birth date / phone / email / token-like / SSN regex。
3. turn projector 调用 redactor。
4. memory compression input 使用 redacted projection。
5. 测试：生日、电话号码、email 不进入 projected history。

SensitiveRefStore 先不写代码，只保留设计。

## 8. Open Questions

1. `profile.birth_date` 是否在 assistant 对用户回答时默认可以说出来？
2. 如果用户问“Baby Example 多大了”，agent 应该直接用本地 derived tool 算年龄，还是允许模型看到生日？
3. trace raw 是否默认落盘，还是需要 `debug.rawTrace=true`？
4. `SensitiveRef` 是否跨 session 稳定，还是每个 trace/turn 生成一次？
5. private fact 是否允许进入 voice TTS 文本，还是只在屏幕显示？
