# Knowledge Backend 与 Agent Tool 设计

状态：草案  
日期：2026-07-05  
相关文档：
- `docs/memory/personal-knowledge-store-v1-brief.md`
- `docs/memory/personal-knowledge-store-design.md`

---

## 1. 背景

nanobot 现在已经有两类长期信息系统：

```text
Memstore          = 对话记忆、摘要、经验、叙事背景
Knowledge Store   = 结构化实体和事实，例如人、地点、家庭关系、地址、偏好
```

当前代码里，Knowledge Store 的写入已经通过 `remember_fact` / `confirm_fact`
暴露给 agent loop，但读取主要存在两条不完整路径：

1. 底层 `KnowledgeStore` 有 `search_entities` / `search_facts` 等 store API。
2. `KnowledgeContextProvider` 在 preflight 里根据天气关键词自动注入部分 facts。

这个方向有边界问题：`KnowledgeContextProvider.get_context_for_query(...)` 会让
knowledge backend 负责理解用户 query、判断 intent、决定注入哪些 facts。这些都不是
backend 应该承担的职责。

新的设计原则：

```text
Knowledge Backend 负责存、找、写、读。
Agent Loop 负责决定什么时候查、查什么、如何使用查询结果。
Preflight 暂时不继续承载复杂 knowledge 逻辑。
Tools 是 agent loop 调用 backend 的入口之一，不是 knowledge store 本身。
```

---

## 2. 设计目标

1. 把 Knowledge Store 提升为和 Memstore 平行的一等 runtime module。
2. 对 agent/runtime 暴露稳定、窄口径的 `KnowledgeBackend` API。
3. 让 agent loop 可以显式读写 knowledge，而不是依赖 preflight 自动注入。
4. 保留 server-side 的 resolver、normalizer、policy 和 confirmation，避免让 LLM 直接写底层表。
5. Tool 返回值面向 LLM 决策，保持短小结构化；完整 debug 信息进入 trace，不塞回 prompt。

---

## 3. 非目标

V1 不做：

1. 后台自动 LLM 抽取每轮对话事实。
2. 在 preflight 中构建复杂的 query-to-knowledge planner。
3. 把所有 facts 自动注入 prompt。
4. 做完整 graph database、多跳推理或 embedding resolver。
5. 让 LLM 直接调用底层 `upsert_entity` / `upsert_fact`。

---

## 4. 模块边界

推荐 runtime 结构：

```text
AgentLoop
  └─ ToolRegistry
       ├─ remember_fact      -> KnowledgeBackend.remember_fact
       ├─ confirm_fact       -> KnowledgeBackend.confirm_fact
       └─ search_knowledge   -> KnowledgeBackend.search_entities
                              -> KnowledgeBackend.list_facts

KnowledgeBackend
  ├─ KnowledgeWriter         # resolve / normalize / policy / write
  ├─ EntityResolver
  ├─ PendingStore
  └─ KnowledgeStore          # SQLite persistence

KnowledgeStore
  ├─ entity CRUD/search
  └─ fact CRUD/search/history
```

`KnowledgeStore` 是底层持久化层；`KnowledgeBackend` 是 runtime-facing service。

---

## 5. KnowledgeBackend API

V1 对 agent/runtime 暴露四个核心接口。

```python
class KnowledgeBackend:
    def remember_fact(
        self,
        *,
        subject: str,
        key: str,
        value: object,
        request_user_id: str,
        source_turn_id: str | None = None,
        source_item_id: str | None = None,
    ) -> KnowledgeWriteResult: ...

    def confirm_fact(
        self,
        *,
        confirmation_id: str,
        request_user_id: str,
    ) -> KnowledgeWriteResult: ...

    def search_entities(
        self,
        *,
        query: str,
        entity_types: list[str] | None = None,
        request_user_id: str,
        namespace_ids: list[str] | None = None,
        limit: int = 10,
    ) -> list[EntityResult]: ...

    def list_facts(
        self,
        *,
        subject: str | None = None,
        subject_entity_id: str | None = None,
        predicates: list[str] | None = None,
        request_user_id: str,
        namespace_ids: list[str] | None = None,
        include_sensitive: bool = False,
        limit: int = 20,
    ) -> list[FactResult]: ...
```

### `remember_fact`

写入稳定事实。LLM 只提供自然的 `subject / key / value`，server 负责：

1. 解析 subject 到 entity。
2. 归一化 key 到 canonical predicate。
3. 归一化 value。
4. 判断 namespace / owner。
5. 判断 sensitivity 和 confirmation policy。
6. 写入 fact 或返回 pending confirmation。

### `confirm_fact`

确认并写入之前 `remember_fact` 暂存的敏感事实。

### `search_entities`

按名字、alias、类型、namespace 查实体。用于 agent 先找“对象是谁”。

例子：

```text
search_entities(query="home", entity_types=["place"])
search_entities(query="Example Parent", entity_types=["person"])
search_entities(query="Example Store", entity_types=["place", "organization"])
```

### `list_facts`

读取某个实体身上的 facts，或读取某类 predicate。

例子：

```text
list_facts(subject="home", predicates=["address.city", "address.state"])
list_facts(subject="self", predicates=["preferences.temperature_unit"])
list_facts(subject_entity_id="person:p_01")
```

`list_facts` 可以接受 `subject` 字符串，是为了让 agent 不必总是先手动调用
`search_entities`。但如果存在歧义，backend 应返回 `needs_clarification` 或候选列表，而不是猜。

---

## 6. Agent Tools

V1 推荐暴露三个 LLM-facing knowledge tools：

```text
remember_fact
confirm_fact
search_knowledge
```

Backend 仍然保留四个 API；`search_knowledge` 是读路径的组合 adapter，内部按参数调用
`search_entities` 和/或 `list_facts`。这样 LLM 不需要在“先找 entity”还是“直接列 facts”
之间做过细的工具选择。

### Tool 返回值

Tool 返回值进入 LLM context，因此应该短小、稳定、结构化。

推荐 JSON 返回：

```json
{
  "status": "written",
  "predicate": "preferences.temperature_unit",
  "value": "fahrenheit",
  "fact_id": "fact_..."
}
```

需要确认：

```json
{
  "status": "needs_confirmation",
  "predicate": "address.street",
  "confirmation_id": "pending_...",
  "message": "Ask the user to confirm before saving."
}
```

查实体或事实：

```json
{
  "status": "ok",
  "entities": [
    {
      "entity_id": "place:...",
      "entity_type": "place",
      "canonical_name": "Home",
      "aliases": ["home", "家"]
    }
  ],
  "facts": [
    {
      "fact_id": "fact_...",
      "subject_entity_id": "place:...",
      "predicate": "address.city",
      "value": "Example City",
      "sensitivity": "normal"
    }
  ]
}
```

如果存在多个 entity candidate，`search_knowledge` 可以只返回候选实体：

```json
{
  "status": "candidates",
  "entities": [
    {
      "entity_id": "place:...",
      "entity_type": "place",
      "canonical_name": "Example Store Example City",
      "aliases": ["Example Store"]
    }
  ],
  "facts": []
}
```

不建议把以下内容放进 tool result：

1. resolver 内部候选评分。
2. prior fact 完整内容。
3. policy 内部推理细节。
4. SQLite row / slot_key / supersede chain 的调试细节。

这些应该进入 trace。

---

## 7. Trace 与 Debug

KnowledgeBackend 应该返回面向系统的结构化 result；Tool 再把其中的 compact 部分返回给 LLM。

完整 debug event 应写入 turn trace：

```json
{
  "operation": "remember_fact",
  "tool_call_id": "call_...",
  "subject": "home",
  "requested_key": "temperature unit",
  "resolved_predicate": "preferences.temperature_unit",
  "resolution": {
    "subject_entity_id": "person:..."
  },
  "normalization": {
    "raw_value": "华氏",
    "normalized_value": "fahrenheit"
  },
  "policy": {
    "decision": "write",
    "sensitivity": "normal"
  },
  "result": {
    "status": "written",
    "fact_id": "fact_..."
  }
}
```

实现上不要继续向 `context_vars.py` 增加隐式全局变量。推荐后续引入显式
`ToolExecutionContext`：

```python
class ToolExecutionContext:
    request_user_id: str
    message_id: str | None
    turn_id: str | None
    trace_id: str | None
    tool_call_id: str | None
    iteration: int | None
```

`AgentLoop -> ToolRegistry -> Tool` 显式传递 context。Tool 执行后，AgentLoop 统一收集
tool result 和 debug events 写入 trace。

---

## 8. Preflight 策略

V1 不继续扩展 `KnowledgeContextProvider.get_context(...)`，并且默认 runtime wiring
不再把 knowledge provider 接入 preflight。

原因：

1. preflight 已经承载 query sketch、memory planning、reference planning、history projection 等逻辑。
2. query-to-knowledge 规划会继续变复杂，不适合继续塞进 preflight。
3. agent loop 本身已经能调用 tools，应该让模型按需查询 knowledge。

短期可以保留 `KnowledgeContextProvider` 类和现有单元测试作为兼容/回滚路径，但新的
server/CLI runtime 不默认启用它，也不再新增更多规则。

后续如果要做 rule-based fast path，可以单独建立 `RuntimeRouter` 或轻量 planner，不放进
KnowledgeBackend。

---

## 9. 与 Memstore 的分工

```text
KnowledgeBackend
  - 当前结构化事实
  - entity / fact / relationship
  - 可覆盖、可确认、可审计
  - 适合程序读取和工具参数准备

Memstore
  - 对话记忆
  - 用户偏好背后的背景和原因
  - 非结构化经验、长期摘要
  - 适合语义检索和叙事上下文
```

例子：

```text
Knowledge:
  home.address.city = Example City
  self.preferences.temperature_unit = fahrenheit

Memstore:
  用户经常在早上问天气，主要关心是否下雨和是否适合带孩子出门。
```

同一个 typed fact 不应该同时由 memstore 和 knowledge 竞争成为 source of truth。
当事实是结构化、当前有效、可被程序使用时，权威来源应该是 KnowledgeBackend。

---

## 10. 实现计划

### Phase 1：收敛 backend service

1. 新增 `nanobot/knowledge/backend.py`。
2. 把 `KnowledgeWriter` 和 `KnowledgeStore` 包成 `KnowledgeBackend`。
3. 暴露四个 runtime-facing API：
   - `remember_fact`
   - `confirm_fact`
   - `search_entities`
   - `list_facts`
4. 保持底层 `KnowledgeStore` API 不直接暴露给 LLM tools。

### Phase 2：补 read tools

1. `RememberFactTool` / `ConfirmFactTool` 改为依赖 `KnowledgeBackend`。
2. 新增 `SearchKnowledgeTool`。
3. Tool 返回 compact JSON。

### Phase 3：trace side-channel

1. 引入显式 `ToolExecutionContext`。
2. Knowledge tools 产生 structured debug event。
3. `TraceCollector` 增加 `knowledge.writes` / `knowledge.reads`。
4. Web UI 增加 Knowledge section。

### Phase 4：淡化 preflight provider

1. 默认 runtime wiring 不再传入 `KnowledgeContextProvider`。
2. 保留现有 `KnowledgeContextProvider` 类作为兼容路径，但不新增规则。
3. 观察 agent 使用 `search_knowledge` 的效果。
4. 如果 read tools 足够稳定，移除 weather-specific preflight injection 代码和测试。

---

## 11. Open Questions

1. `list_facts(subject="home")` 解析出多个候选时，返回候选列表还是直接 `needs_clarification`？
2. Read tools 默认是否允许返回 private facts？V1 建议默认不允许，除非用户显式请求并且 policy 允许。
3. Tool result 是否要包含 `entity_id` / `fact_id`？建议包含，方便后续 follow-up。
4. `search_entities` 是否需要 tags/description 搜索？V1 可以先做 alias/name substring，后续再加 FTS/embedding。
5. `KnowledgeContextProvider` 的现有 weather 注入何时删除？建议等 read tools + weather skill 跑通后再删。
