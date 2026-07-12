# Temporal Knowledge Facts V1 设计

状态：草案
日期：2026-07-10
相关文档：

- [Entity-Centric Knowledge Store](entity-centric-knowledge-store-design.md)
- [Flexible Entity Types](flexible-entity-types-design.md)

---

## 1. 问题

有些用户事实是结构化且可操作的，但只在一段时间内成立：

- 从现在到 8 月 10 日休产假，预计白天在家；
- 下周出差，临时住在某个酒店；
- 未来两周暂停通勤；
- 一个月内采用临时饮食限制。

这类信息应进入 **Knowledge Store**，而不是 Memory。Memory 可以记录经历和原因，但不应
负责判断一个状态现在是否仍然有效。

---

## 2. 核心决策

V1 将 temporal fact 建模为 **baseline current view 上的一层临时 override**：

```text
baseline:  work.status = working
override:  work.status = parental_leave
           effective_from = 2026-07-10
           effective_to   = 2026-08-11
```

在 override 生效期间读取 `parental_leave`；过期后不需要重新写入，baseline `working`
自动恢复。

Baseline 是可选的；没有 baseline 时，temporal override 也可以独立表达一个只在有限区间内
成立的 bounded assertion。区间结束后该 slot 回到 unknown/absent，不推断任何相反状态。

现有 entity property / relation 的单 slot current view 保持不变。Temporal override 单独存储，
避免为了临时状态替换或破坏永久事实。

### 2.1 为什么单独存储 override

Baseline 和 override 必须能够同时存在。若复用现有单-slot property/relation row，临时状态会
覆盖 baseline；过期后还必须依赖 Doctor 恢复旧值。未来才生效的状态也可能提前污染当前
视图。仅增加 `scheduled` 状态仍不能解决同一 slot 同时保存 baseline 和若干不重叠时间段的
问题。

因此 V1 明确分工：

```text
entity properties / relations   baseline current view
temporal overrides              temporary and scheduled states
knowledge_changes               append-only history
```

独立表不会形成第二套 current view。对调用方可见的 current view 必须由统一读取层合并产生。

---

## 3. 数据模型

新增轻量表 `knowledge_temporal_overrides`：

```text
id
namespace_id
owner_user_id
kind                   # property | relation
subject_entity_id
predicate
slot_key               # 按 predicate cardinality 生成的单槽标识
value_json             # property 使用
object_entity_id       # relation 使用
effective_from         # NOT NULL；输入省略时由 server 填当前时间
effective_to           # NOT NULL；V1 不支持开放式 override
sensitivity
source_turn_id
source_item_id
created_at
updated_at
```

时间区间统一使用左闭右开语义：

```text
[effective_from, effective_to)
```

“到 8 月 10 日”表示 8 月 10 日全天有效，归一化为用户时区下的 8 月 11 日零点
`effective_to`。

V1 要求每个 override 都有明确结束时间。`effective_from` 在 agent 输入中可以省略，由 server
使用 runtime 当前时间补齐；`effective_to` 缺失时不写入：若语义是长期状态则更新 baseline，
若用户明确表达“临时”但没有结束时间则返回 clarification。

所有时间输入先按用户时区解释，再转换为 UTC。`effective_from/effective_to` 和参与比较的
`as_of` 必须使用固定宽度 canonical UTC 格式：

```text
YYYY-MM-DDTHH:MM:SS.ffffffZ
```

例如输入 `2026-08-11T00:00:00-07:00`，落库存为
`2026-08-11T07:00:00.000000Z`。SQLite 的区间 SQL 只能比较这种已经归一化的值，不能直接
比较带不同 offset 或不同小数秒精度的原始字符串。Date-only 和“到 8 月 10 日全天”先在
用户时区确定边界，再转换为 UTC；DST 和跨时区处理都发生在归一化阶段。

`effective_from/effective_to` 描述事实在现实世界中的生效区间，不用于表示数据库记录何时
被替换或删除。记录时间继续使用 `created_at/updated_at`，历史变化统一写入
`knowledge_changes`。

Temporal override 表保存 current/future rows，以及等待 Doctor 清理的 expired rows；不保存
`superseded/deleted` 历史行，也不设置 `supersedes_item_id`。一行是否在指定时刻生效，完全
由有效区间计算。

V1 对同一 `(namespace, subject, slot_key)` 不允许时间区间重叠；检测到重叠时返回
clarification，不静默选择一个。`slot_key` 必须复用 baseline property/relation 已有的 cardinality
规则生成，不能由 LLM 直接提供。Baseline 写入、override 写入和 resolver merge 三处必须调用
同一个 `predicates.derive_slot_key(predicate, object_entity_id, value)`，不得复制实现。

`namespace_id` 同样不能由 LLM 直接提供。Baseline 与 override 都必须调用现有
`predicates.namespace_for(predicate, request_user_id)` 派生 namespace，保证同一个 predicate 的
两层数据落在相同可见域中。

V1 temporal override 仅支持 `single_property` 和 `single_edge`。`multi_edge`、`multi_literal`
等多值 predicate 的语义是限时增加成员，而不是覆盖单槽 baseline；写入时返回
`unsupported_temporal_cardinality`，不在 V1 中隐式合并。

---

## 4. 写入接口

`remember_graph` 的 property / relation patch 增加可选字段：

```json
{
  "entity_ref": "self",
  "key": "work.status",
  "value": "parental_leave",
  "effective_from": "2026-07-10T00:00:00-07:00",
  "effective_to": "2026-08-11T00:00:00-07:00"
}
```

```json
{
  "subject_ref": "self",
  "relation_type": "presence.expected_daytime_location",
  "object_ref": "home_place",
  "effective_from": "2026-07-10T00:00:00-07:00",
  "effective_to": "2026-08-11T00:00:00-07:00"
}
```

其中 `self` 是系统保留 ref；`home_place` 必须来自同一个 graph 的 `entities[]` declaration，
或改为已有 `place:*` entity ID。Temporal write 与普通 write 一样，不接受未声明自然语言裸名
作为 subject/object endpoint。

以上时间是 agent-facing 输入格式示例；Store 写入前必须将其转换为第 3 节规定的 canonical
UTC 格式，返回值和 changelog 也只使用 canonical UTC。

规则：

- 没有时间字段：写入普通 baseline current view。
- 有 `effective_from` 或 `effective_to`：写入 temporal override。
- 写入 override 前，server 将缺失的 `effective_from` 补为当前时间，并要求
  `effective_from < effective_to`；`effective_to` 不能省略。
- server 负责用户时区解释、canonical UTC 序列化、区间顺序和重叠校验。
- server 使用 `namespace_for(predicate, request_user_id)` 派生 namespace，不接受 agent 自定义值。
- Predicate registry 的 cardinality 必须是 `single_property` 或 `single_edge`。
- subject/object 必须是 entity ID、已声明 graph ref 或系统 `self`；写入阶段不隐式创建 entity。
- 休假和预期位置默认属于 `private`，但不需要 secret 级二次确认。

### 4.1 重叠检查与原子性

SQLite 唯一索引不能表达时间区间不重叠；现有 relation 单-slot 索引也不覆盖独立 override
表。重叠约束由 `KnowledgeStore.insert_temporal_override()` 在一个写事务中保证：

```text
BEGIN IMMEDIATE
  -> derive slot_key
  -> query overlapping rows in the same namespace + subject + slot
  -> overlap: ROLLBACK and return needs_clarification
  -> no overlap: insert override and append knowledge_changes
       operation=set, reason=created
COMMIT
```

必须在查询前执行 `BEGIN IMMEDIATE`，让并发 writer 串行完成“检查 + 写入”。不能在 Backend
先检查、再调用 Store 插入，否则两个进程可能同时通过检查。Override 与 changelog 也必须在
同一个事务内提交。

左闭右开区间的重叠条件为：

```sql
WHERE namespace_id = :namespace_id
  AND subject_entity_id = :subject_id
  AND slot_key = :slot_key
  AND effective_to > :new_from
  AND effective_from < :new_to
```

相邻的 `[a, b)` 与 `[b, c)` 合法；真正相交的区间返回 clarification。SQLite connection 设置
合理的 `busy_timeout`，并将无法取得写锁视为可重试错误。

用于加速检查的非唯一索引：

```sql
CREATE INDEX ix_temporal_override_overlap
ON knowledge_temporal_overrides(
  namespace_id,
  subject_entity_id,
  slot_key,
  effective_from,
  effective_to
);
```

### 4.2 提前结束与取消

Temporal override 不能通过 baseline property/relation 的 delete 路径删除。V1 继续只暴露一个
agent-facing `remember_graph` tool，在其 `delete` group 中增加精确操作：

```json
{
  "delete": {
    "temporal_overrides": [
      {
        "override_id": "override:abc123",
        "effective_at": "2026-07-25T00:00:00-07:00"
      }
    ]
  }
}
```

`effective_at` 省略时默认使用 runtime 当前时间。后端按 override 状态执行：

1. `effective_at <= effective_from`：计划尚未生效，写入
   `operation=delete, reason=cancelled` changelog，然后物理删除 current row。
2. `effective_from < effective_at < effective_to`：状态已经生效，将 `effective_to` 缩短到
   `effective_at`，写入完整 `before_json/after_json` changelog，`reason=ended_early`。Row 随即退出
   current view，之后由 Doctor 清理。
3. `effective_at >= effective_to`：返回 `already_expired`，不重复写入。

修改未来时间在 V1 表达为“取消旧 override + 创建新 override”，两个动作和重叠检查在同一
`BEGIN IMMEDIATE` 事务中提交，顺序必须是：

```text
apply cancel or shorten old override
  -> check replacement overlap against remaining rows
  -> insert replacement
  -> append all changelog rows
  -> commit
```

必须先处理旧 override，再检查 replacement；否则旧区间会与 replacement 产生自冲突。任一步
失败都回滚整个事务。

这里的 `operation` 描述存储变化，而不是用户意图。因此提前结束通过
`operation=set, reason=ended_early` 修改 `effective_to`，虽然用户说的是“取消”或“结束”。

如果用户是在纠正一条录错的数据，而不是现实计划发生变化，property/relation patch 可以带
已有 `override_id`。Store 更新同一 row，写入 `operation=set, reason=correction`；重叠查询必须
排除该 `override_id` 自身。现实计划改期仍使用“取消旧计划 + 创建 replacement”，保留两次
用户意图的审计记录。

---

## 5. 统一 Current View

新增 `KnowledgeCurrentViewResolver`，作为所有 current-view 读取的统一入口。它接收可选
`as_of`，默认使用 runtime 当前时间：

```text
KnowledgeStore
  -> load baseline properties and relations
  -> load effective temporal overrides
  -> KnowledgeCurrentViewResolver.merge_by_slot(as_of)
  -> effective current items/cards
```

有效 override 的条件是：

```text
effective_from <= as_of
AND as_of < effective_to
```

进入查询层前，`as_of` 必须转换成与存储值相同的 canonical UTC 格式。

合并一个 slot 时：

1. 查找 `as_of` 时刻生效的 temporal override。
2. 命中时返回 override，并标记 `source=temporal_override`。
3. 未命中时返回 baseline current value；baseline 也不存在时返回 unknown/absent。

未来 override 在开始前不影响当前回答；过期 override 即使尚未清理，也不会进入当前结果。

以下 public read APIs 必须统一经过 resolver，不能各自实现时间判断，也不能直接把 Store 的
baseline 当作最终 current view：

- `list_items()`
- `list_entity_cards()`
- `get_entity_card()`
- `search_entity_cards()` / `search_knowledge`
- Daily Briefing 和其他读取 Knowledge 的业务模块

底层 `KnowledgeStore` 只负责物理读写；直接读取 baseline/override 的方法属于内部 API。

命中 temporal override 时，结果至少包含：

```json
{
  "source": "temporal_override",
  "override_id": "override:abc123",
  "effective_from": "2026-07-10T07:00:00.000000Z",
  "effective_to": "2026-08-11T07:00:00.000000Z"
}
```

`search_knowledge` 增加 `include_scheduled=false`；用户要求取消、修改尚未生效的安排时设为
`true`，让 agent 能先取得精确 `override_id`。Scheduled rows 作为单独结果返回，不参与
current-view merge；普通 current-view 查询不返回未来 override。

### 5.1 Search 候选收集

搜索不能只用 baseline 选候选，再在 hydrate 阶段合并 override。否则查询“谁正在休产假”时，
只出现在 override 中的 `parental_leave` 无法让对应实体进入候选集。

```text
collect candidates from baseline + effective overrides
  -> merge current view by slot
  -> score candidates
  -> hydrate top entity cards
```

### 5.2 延迟约束

每次读取最多增加一次批量 override 查询，不允许逐 item 查询 override。合并使用内存中的
`(namespace_id, subject_entity_id, slot_key) -> item` 字典，不能仅按 `slot_key` 合并，否则不同
实体或 namespace 会串槽。复杂度为 `O(baseline + overrides)`。家庭规模数据下预期额外成本
约 `1-3ms`，冷缓存目标仍应低于 `10ms`。

建议索引：

```text
(namespace_id, effective_from)
(namespace_id, subject_entity_id, slot_key, effective_from, effective_to)
```

若后续 profiling 证明有必要，可以为“namespace 当前没有 override”增加缓存 fast path；V1
不为此增加额外复杂度。

---

## 6. 过期与 Knowledge Doctor

查询正确性不能依赖 Doctor 是否准时运行。时间过滤是第一道保证；Doctor 只负责维护存储。

Doctor 定期扫描：

```text
effective_to <= now
```

`now` 必须先归一化为 canonical UTC。

对每条过期 override：

1. 向 `knowledge_changes` 写入 `operation=delete`、`reason=expired` 和完整 `before_json`。
2. 从 temporal current table 删除该行。
3. 不删除 changelog。

`knowledge_changes` 增加 `reason` 字段。其他 target 可以为空，但
`target_type=temporal_override` 时必须使用以下 canonical mapping：

| operation | reason | 含义 |
| --- | --- | --- |
| `set` | `created` | 创建 override |
| `set` | `correction` | 修正 value、object 或有效区间 |
| `set` | `ended_early` | 缩短有效区间，提前结束 |
| `delete` | `expired` | Doctor 清理已经到期的 row |
| `delete` | `cancelled` | 在生效前取消计划 |
| `delete` | `user_delete` | 用户明确撤回一条错误保存的 assertion |

不得使用表外自由文本 reason。`user_delete` 是保留审计记录的逻辑撤回；隐私擦除使用 hard
delete，并同时删除相应 changelog，不属于上述生命周期。

这里的删除针对 current table：先成功追加 changelog，再物理删除 override。V1 不在 override
表里保留 `deleted` tombstone；历史真值只有 `knowledge_changes` 一份。

到期删除的 changelog 必须保存完整 override snapshot：

```json
{
  "target_type": "temporal_override",
  "target_id": "override:abc123",
  "operation": "delete",
  "key": "work.status",
  "reason": "expired",
  "before_json": {
    "id": "override:abc123",
    "namespace_id": "household:default",
    "kind": "property",
    "subject_entity_id": "person:example",
    "predicate": "work.status",
    "slot_key": "work.status",
    "value_json": "parental_leave",
    "object_entity_id": null,
    "sensitivity": "private",
    "effective_from": "2026-07-10T07:00:00.000000Z",
    "effective_to": "2026-08-11T07:00:00.000000Z"
  },
  "after_json": null,
  "created_at": "2026-08-11T07:05:00.000000Z"
}
```

提前结束时使用 `operation=set, reason=ended_early`，`before_json/after_json` 都保存完整 snapshot，
不能只保存改变后的 `effective_to`。最小 snapshot 契约包含 override id、kind、namespace、
subject、predicate、slot key、`value_json/object_entity_id`、sensitivity 和完整有效区间。

Override changelog 遵循 Entity-Centric Knowledge Store 第 9.5 节的统一敏感信息策略：默认不
进入 prompt，Inspect/trace 默认 redacted；只有显式历史查询通过权限与 sensitivity 检查后，
才能读取原始 `before_json/after_json`。Temporal 模块不另建一套脱敏规则。

---

## 7. 历史查询

默认 entity card 和 `search_knowledge()` 只返回当前 `as_of` 视图。

当用户明确询问历史状态，例如“我 8 月 5 日是不是在休假”，backend 使用
`knowledge_changes` 中保存的 temporal override snapshot，按有效期重建结果。

Changelog 必须保留完整 value、subject/object、sensitivity 和有效区间；否则只能审计变更，
不能可靠回答历史状态。

V1 不通过 `supersedes_item_id` 回溯历史。历史查询按 target、key/relation type 和
`created_at, rowid` 读取 append-only changes；`BEGIN IMMEDIATE` 保证同一 SQLite DB 的写入
顺序，`rowid` 作为相同时间戳的本地稳定 tie-break。若未来引入外部合并或冲突版本，再单独
设计显式 lineage。

同一个 override 可能产生 `created(set) -> ended_early(set) -> expired(delete)` 多条 changes。
V1 按 `target_id` 分组，并按 `created_at, rowid` 顺序 fold：

1. `set/created`、`set/correction` 和 `set/ended_early` 都使用 `after_json` 作为最新完整
   snapshot。
2. `delete/expired` 使用 `before_json` 作为最终有效区间，然后标记生命周期结束。
3. `delete/cancelled` 表示计划从未生效，不进入 historical effective view。
4. `delete/user_delete` 表示 assertion 被逻辑撤回，不进入 historical effective view；audit
   changelog 仍保留。Hard delete 则连 audit history 一并删除。
5. `ended_early` 后续 snapshot 中缩短后的区间覆盖原计划区间。

V1 回答的是最终确认后的现实有效区间，不重建“系统在过去某一时刻当时相信什么”。后者属于
transaction-time/bitemporal 查询，超出 V1。

---

## 8. Daily Briefing 使用

V1 将 Daily Briefing 依赖的三个 predicate 预置为 curated，避免 learned predicate 命名漂移，
并让 tool schema 明确 value shape、cardinality 和语义：

```text
work.status
  value_type: string enum
  cardinality: single_property
  sensitivity: private
  values: working | parental_leave | vacation | sick_leave |
          unemployed | retired | other
  description: Current or scheduled work status associated with an entity.

presence.expected_daytime_location
  value_type: entity_ref
  cardinality: single_edge
  sensitivity: private
  description: Relation from an entity to another entity that can be resolved
               into its expected daytime location.
  examples: person:self -> place:home |
            person:self -> organization:office

travel.status
  value_type: string enum
  cardinality: single_property
  sensitivity: private
  values: not_traveling | planned | traveling
  description: Current or scheduled travel status associated with an entity.
```

Predicate registry 不保存或读取 `subject_types/object_type`。典型 endpoint 写在
description/examples 中供 Agent 理解，不构成 Backend type gate。

`work.status` 与现有 `work.organization`、`work.place`、`work.title` 共用一个命名空间，
不再引入近义的 `employment.*` 前缀。

Daily briefing 查询当前用户的 active temporal state：

```text
work.status
presence.expected_daytime_location
travel.status
```

读取 `presence.expected_daytime_location` 后，不检查 object nominal type，而是调用共享：

```text
nanobot.knowledge.location_resolver.LocationResolver
  .resolve(object_entity_id) -> ResolvedLocation | None
```

`LocationResolver` 及 Daily Briefing 接入属于 Entity Type Registry 核心 commit 之后的
follow-up CL；当前 commit 只删除 predicate type contract 并保留这项明确的消费端要求。

V1 resolver 优先使用完整 geo coordinates，否则组合 entity 上的
`address.street/city/state/zip/country`。没有可用 location capability 时返回 `None`，Briefing
记录诊断并 fallback 到 home/config location。Weather、commute 等其他消费端必须复用同一个
resolver，不能各自实现 nominal type 检查或地址拼装。

在产假期间，可以：

- 天气以 home 为默认地点；
- 省略或降低通勤信息优先级；
- 更关注家庭、天气和已有日程。

8 月 11 日起 override 失效，briefing 自动恢复 baseline 行为。

---

## 9. V1 非目标

- 不做完整 bitemporal database。
- 不支持重叠 override 的自动优先级推断。
- 不做 recurring temporal rules。
- 不支持没有 `effective_to` 的开放式 override。
- 不支持 `multi_edge`、`multi_literal` 等多值 temporal predicate。
- 不重建 transaction-time view；V1 只重建最终确认的现实有效区间。
- 不让 Memory 覆盖 Knowledge temporal state。
- 不依赖 Doctor 才使状态失效。
- 不在 current tables 中同时维护第二套 superseded/deleted 历史。
