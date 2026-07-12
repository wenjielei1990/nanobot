# Personal Knowledge Store V1 简版设计

状态：草案  
日期：2026-07-01  
长版 RFC：`docs/memory/personal-knowledge-store-design.md`

> 更新说明（2026-07-11）：Entity type registry、declaration-first 写入和 predicate/type
> 解耦以 `docs/memory/flexible-entity-types-design.md` 为准。
>
> ID 说明（2026-07-12）：新 entity 使用 opaque decimal string ID。下文的
> `person:p_01` / `place:pl_01` 仅为可读的 `type:label` 图示，不是持久化 ID 格式。

---

## 1. 定位

V1 做一个小而可靠的结构化知识层，服务 personal-first 的生活助理，同时支持家庭成员共同使用。

```text
Transcript     = 原始证据
Memstore       = 叙事记忆、背景、动机
KnowledgeStore = 当前结构化事实
```

它不是企业知识库，也不是完整 graph database。V1 只解决生活助理最需要的稳定 facts：家、家庭成员、工作地点、朋友/同事、偏好、地址等。

---

## 2. 产品边界

**V1 做：**

1. 支持个人 + 家庭场景。
2. 支持家庭成员作为 agent users。
3. 支持朋友、同事、邻居作为被记住的联系人。
4. 保存可更新的 typed facts，并记录 provenance、status、sensitivity。
5. 按 query 选择性注入 facts，不把全部个人信息常驻 prompt。

**V1 不做：**

1. 企业/team/project 协作空间。
2. 完整权限 UI。
3. 后台自动 LLM 抽取历史事实。
4. 多跳图推理、Neo4j/RDF、embedding resolver。

---

## 3. 核心概念

### Request User

`request_user_id` 表示当前这条请求是谁发起的，也就是当前使用 agent 的账号。

Voice 设备 V1 可以先用默认 request user。写入 personal/private facts 前，需要确认或显式指定主体。

### Namespace

```text
household:default        # 家庭共享知识
personal:<request_user_id> # 某个家庭成员的私有知识
```

V1 中，家庭共享事实写 `household:default`；个人偏好和私有信息写 `personal:*`。

### Entity

V1 预置这些 curated entity types，并允许 Agent 按需注册 learned type：

```text
person | animal | place | organization | vehicle
```

`household:default` 是 namespace，不是 entity。真实实体使用生成的稳定 ID；`dad`、`mom`、
`home`、`Example Friend` 这类名字只是 alias、role hint 或 resolver handle，不能作为主键。

例子：

```text
person:p_01        # Example Parent，aliases: dad / 爸爸 / Example Parent
person:p_02        # Mom，aliases: mom / 妈妈
person:p_03        # Son，aliases: son / 儿子 / Baby Example
person:p_04        # Example Friend，普通联系人
place:pl_01        # Home，aliases: home / 家 / 我家
place:pl_02        # Mom work location
organization:org_01
```

### Fact

Fact 可以是属性，也可以是实体关系：

```text
place:pl_01 address.city = Example City
person:p_01 preferences.temperature_unit = fahrenheit
person:p_02 --work.place--> place:pl_02
person:p_01 --family.child--> person:p_03
person:p_03 --family.parent--> person:p_01
person:p_01 --relationship.friend--> person:p_04
```

---

## 4. 使用者 vs 被记住的人

`Person` 不等于 agent user。

```text
person:p_01 account.user_id = user_id_1
person:p_02 account.user_id = user_id_2
person:p_04
```

规则：

1. 有 `account.user_id` 的 person 可以映射成 request user。
2. 没有 `account.user_id` 的 person 是 contact-only / knowledge-only。
3. 朋友、同事、邻居可以有生日、工作、地址、联系方式，但敏感信息默认 private。
4. `self` 不是存储实体，而是 resolver keyword：它总是解析到当前 `request_user_id`
   对应的 person。

### Bootstrap / self 解析

冷启动时，系统必须先能把“当前请求者”和 graph 里的 person 连起来。

V1 规则：

1. Onboarding 或第一次写入时，自动创建 `household:default`。
2. 如果 `request_user_id` 还没有对应 person，创建一个生成 ID 的 person，例如
   `person:p_01`，并写：`person:p_01 account.user_id = <request_user_id>`。
3. 用户说“我 / me / 我的”时，agent 可以传 `subject="self"`；server 根据
   `request_user_id -> account.user_id -> person:*` 解析到具体 person。
4. 用户说“我家 / home / 家”时，如果 home place 不存在，resolver 创建生成 ID 的
   `place:*`，并写入 aliases/tags（例如 home、家、default_location）。
5. 用户说“爸爸 / dad / 妈妈 / mom”时，如果对应 person 不存在，resolver 可以按 subject hint
   创建生成 ID 的 person，并把 dad/mom 作为 alias 或 family relationship 的 metadata，而不是
   创建人类可读的 role-based 主键。

---

## 5. V1 Starter Graph

```text
namespace: household:default

person:p_01
  profile.name = Example Parent
  account.user_id = user_id_1
  aliases = ["Example Parent", "dad", "爸爸"]
  residence.place -> place:pl_01
  family.spouse -> person:p_02
  family.child -> person:p_03
  relationship.friend -> person:p_04

person:p_02
  profile.name = ...
  account.user_id = user_id_2
  aliases = ["mom", "妈妈"]
  residence.place -> place:pl_01
  family.spouse -> person:p_01
  family.child -> person:p_03
  work.organization -> organization:org_01
  work.place -> place:pl_02

person:p_03
  profile.name = Baby Example
  aliases = ["son", "儿子", "Baby Example"]
  family.parent -> person:p_01
  family.parent -> person:p_02

place:pl_01
  canonical_name = Home
  aliases = ["home", "家", "我家"]
  address.city = Example City
  address.state = EX
  address.zip = 99999

person:p_04
  profile.name = Example Friend
  work.organization -> organization:org_02
```

---

## 6. V1 数据表

V1 只建三张表：

### `knowledge_entities`

保存实体。

核心字段：

```text
id, owner_user_id, namespace_id, entity_type,
canonical_name, aliases, description, tags,
status, source_turn_id, source_item_id, metadata,
created_at, updated_at
```

### `knowledge_facts`

保存属性事实和关系事实。

核心字段：

```text
id, owner_user_id, namespace_id,
subject_entity_id, predicate, slot_key,
value, value_type, object_entity_id,
confidence, sensitivity, status,
source_turn_id, source_item_id, supersedes_fact_id,
valid_from, valid_to, metadata,
created_at, updated_at
```

约束：

```text
(namespace_id, subject_entity_id, slot_key) 最多一条 active fact
```

`object_entity_id = NULL` 表示 property fact；非空表示 edge fact。

`predicate` 是唯一 canonical semantic key；LLM tool `key`、resolver、curated registry 都归一化到
它。`slot_key` 是 server 派生的内部字段，只用于 active 唯一约束，不暴露给 LLM。
因此 V1 不存在第二套 user-visible key：所有语义匹配、registry lookup、normalizer lookup 都按
`predicate` 进行。

```text
LLM key -> resolve_predicate -> predicate -> derive_slot_key -> unique constraint
```

`slot_key` 按 predicate cardinality 派生：

1. single property / single edge：`slot_key = predicate`，新值会 supersede 旧 active。
2. multi edge：`slot_key = predicate + ":" + object_entity_id`，同一个 subject 可以有多个 active edge。
3. future multi literal：`slot_key = predicate + ":" + stable_value_hash_or_label`。

例子：

```text
address.city                 -> slot_key = address.city
work.place                   -> slot_key = work.place
family.child person:p_03     -> slot_key = family.child:person:p_03
relationship.friend p_04     -> slot_key = relationship.friend:person:p_04
```

这样一个人可以有多个 `family.child` / `relationship.friend` active edge；但 `work.place`
仍然只有一个 active 目标。
因此 V1 不把 `object_entity_id` 直接塞进所有唯一约束；是否把 object 纳入唯一槽位，由
`derive_slot_key` 按 predicate cardinality 决定。

**cardinality 是 `PredicateSpec` 上的显式字段**（`single_property | single_edge |
multi_edge | multi_literal`），`derive_slot_key` 查它派生 slot_key。**learned predicate
无 spec → 默认 `single`**（新值 supersede 旧 active）：宁可先当单值、日后需要再提升成
multi，也不自动多值导致失控增长。

### `knowledge_predicates`

保存 predicate registry。

```text
curated  # 代码内置，高价值 key，强 normalizer
learned  # agent 运行时学习，弱约束，后续整理
```

---

## 7. V1 Curated Predicates

第一批 curated predicates（`# 后为 cardinality`）：

```text
profile.name                 # single_property
profile.birth_date           # single_property
profile.timezone             # single_property
account.user_id              # single_property

address.street               # single_property
address.city                 # single_property
address.state                # single_property
address.zip                  # single_property
place.since                  # single_property

residence.place              # single_edge
work.organization            # single_edge
work.place                   # single_edge

family.spouse                # single_edge
family.parent                # multi_edge
family.child                 # multi_edge
relationship.friend          # multi_edge
relationship.coworker        # multi_edge
relationship.neighbor        # multi_edge

vehicle.make                 # single_property
vehicle.model                # single_property
vehicle.model_year           # single_property
vehicle.color                # single_property
vehicle.odometer             # single_property
vehicle.odometer_unit        # single_property
vehicle.license_plate        # single_property, private
vehicle.vin                  # single_property, private

preferences.temperature_unit # single_property
```

建模规则：

1. 地址属于 `place:*`，不要写 `person:p_01.home_address`。
2. 居住关系用 `person:* --residence.place--> place:*`。
3. 工作关系拆成 `work.organization` 和 `work.place`。
4. 家庭关系用 person-to-person edge，例如 `family.spouse`、`family.parent`、`family.child`。
5. 非家庭人际关系尽量用具体 edge，例如 `relationship.friend`、`relationship.coworker`、
   `relationship.neighbor`；其他明确关系可用 learned `relationship.*`。
6. agent 使用权限只由 `account.user_id` / session / voice speaker mapping 决定。

---

## 8. 写入流程

V1 不做后台抽取。只有 agent 在当前 turn 明确判断用户表达了耐久事实时，才调用 `remember_fact`。

```json
{
  "subject": "self",
  "key": "preferences.temperature_unit",
  "value": "fahrenheit"
}
```

自指规则：

```text
用户说“我 / my / 我的” -> agent 传 subject="self"
server 用 request_user_id 解析 self 到具体 person
```

### Tool schema 保持短

`remember_fact` 是有副作用的写入动作，所以必须是 tool；但 tool description 不应该塞完整
curated predicate 列表，否则每次 provider call 都固定消耗 tokens。

V1 的 tool description 只放最小规则：

```text
Call this only when the user explicitly states a durable personal/household fact.
Use subject/key/value. Prefer existing dotted keys when obvious.
Do not call for current weather, current time, current traffic, transient locations, or guesses.
If unsure which key to use, read the knowledge-store predicate guide.
```

### Predicate guide 动态加载

完整 curated predicate 说明、建模规则和例子放到动态文档或 skill，例如：

```text
knowledge-store predicate guide
```

只有当 agent 不确定 key 怎么写，或者要处理复杂实体关系时，才读取这份 guide。

平时简单事实可以直接调用：

```json
{
  "subject": "home",
  "key": "address.city",
  "value": "Example City"
}
```

如果 agent 给了非标准 key，例如 `home city`，server resolver 仍然可以归一化到
`address.city`。如果归一化失败，server 可以注册 learned predicate、要求澄清，或拒绝写入。

最终原则：

```text
remember_fact tool = 写入入口
predicate guide    = 动态说明，不常驻 prompt
server registry    = source of truth，负责最终 normalize / validate / policy
```

服务端流程：

```text
remember_fact(subject, key, value)
  1. resolve_namespace(request_user_id)
  2. resolve_entity(subject)
  3. resolve_predicate(key)
  4. 如果 predicate 是 entity_ref，再 resolve value entity
  5. normalize / validate value
  6. run ConfirmationPolicy
  7. upsert_fact
```

写入规则：

1. 低敏感、明确表达的 facts 可以直接写。
2. 住址、电话、邮箱、医疗、账号等 private/secret 需要确认。
3. 覆盖旧 active fact 时，如果不确定，需要确认。
4. 当前天气、当前时间、当前交通不写入 KnowledgeStore。

### Namespace 选择

默认规则：

1. 家庭共享 facts 写 `household:default` namespace 下的具体实体：home place、家庭成员关系、家庭共享地点。
2. 个人 facts 写 `personal:<request_user_id>`：个人偏好、私人联系人、个人联系方式。
3. `preferences.*` 默认个人。真正 household-level default 不写成 household entity fact；V1
   可以先回退到 config/runtime，后续再加 namespace settings。
4. 读取时可以按 `personal:<request_user_id> -> household:default -> config/runtime fallback` 的顺序回退。

---

## 9. 读取与 Prompt 注入

KnowledgeStore 不全量常驻 prompt。Query-time 根据 intent 注入少量相关 facts。

| Query | 注入 |
|---|---|
| 天气 | home place 地址、温度单位偏好 |
| 通勤 | 当前 request user 对应 person 的 `residence.place`、`work.place` |
| 日历 | 常用地点、timezone、必要 aliases |
| 联系人 | person aliases、relationship，必要时 contact info |

Prompt component 独立：

```text
system.knowledge
system.memory.l2
system.reference.snippets
```

敏感信息默认不注入，除非 query 明确需要。

---

## 10. 与 Memstore 的边界

同一事实的 typed 值只写 KnowledgeStore，不重复写进 memstore。

例子：

```text
User: 我家在 Example City。以后天气用华氏度。
```

KnowledgeStore：

```text
household:default / place:pl_01 address.city = Example City
personal:<request_user_id> / self -> person:p_01 / preferences.temperature_unit = fahrenheit
```

Memstore：

```text
用户正在配置 daily briefing 的天气偏好。
```

冲突时：

```text
KnowledgeStore active fact > runtime metadata > config
```

Memstore 只提供背景和动机，不覆盖 typed fact。

---

## 11. Implementation Plan

### Phase 0：纵切片先跑通

先做最短可用链路：

```text
request_user_id -> generated person
generated home place
address.city/state/zip
preferences.temperature_unit
weather query -> system.knowledge 注入
```

目标：先让“我家在 Example City，以后天气用华氏度”能被写入，并在天气查询里用起来。

### Phase 1：存储与模型

1. `Entity` / `Fact` dataclass，放在 knowledge module 里。
2. `PredicateSpec` + curated predicate registry。
3. SQLite `KnowledgeStore` 三张表。
4. entity upsert/get/search。
5. fact upsert/get/search/delete/history。
6. 测试 bootstrap、starter graph、edge fact、supersede、active 唯一约束。

### Phase 2：显式写入

1. `remember_fact` tool。
2. entity resolver。
3. predicate resolver。
4. ConfirmationPolicy。
5. pending confirmation。

### Phase 3：读取与注入

1. `KnowledgeContextProvider`。
2. 按 query sketch / intent 注入 facts。
3. trace 显示 lookup/write/injected knowledge。
4. Web UI 显示 knowledge trace。

---

## 12. V1 成功标准

V1 完成时，nanobot 应该能：

1. 记住家在哪里。
2. 记住家庭成员是谁。
3. 记住家庭成员的工作地点。
4. 记住朋友/同事这类联系人。
5. 为天气、通勤、日历、联系人查询注入少量 facts。
6. 不把 sensitive facts 污染到所有 prompt。
7. 支持事实更新和 supersede。
