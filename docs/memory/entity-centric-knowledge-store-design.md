# Entity-Centric Knowledge Store 简版设计

状态：草案  
日期：2026-07-08  
背景文档：`docs/memory/personal-knowledge-store-v1-brief.md`
Entity type/predicate 解耦规则：`docs/memory/flexible-entity-types-design.md`

持久化 entity ID 是不携带 type 的 opaque decimal string，例如 `731894205617438021`。
本文中的 `person:child`、`place:home` 是便于阅读的 `type:label` 图示，不是实际 ID 格式；
真实 type 只来自 `entity_type` 字段。

---

## 1. 背景

当前 Knowledge Store 把两类东西都放在 `facts` 表里：

```text
property fact: person:child profile.gender = male
edge fact:     person:self --family.child--> person:child
```

这个模型比较统一，但有一个实际体验问题：当我们想看一个 entity 的完整状态时，需要把很多 facts 聚合起来。比如一个 person 的名字、昵称、生日、联系方式、医生关系、工作地点都散在 fact rows 里。对 UI、搜索、LLM 更新都不够直观。

新的方向是改成 entity-centric：

```text
Entity 保存当前属性
Relation 保存当前 entity 关系
Narrative Links / Notes 保存弱语义关联
ChangeLog 保存历史变更
```

也就是：

```text
person:child {
  name,
  aliases,
  description,
  summary,
  properties
}

person:self --family.child--> person:child
person:child --family.parent--> person:self
person:child --healthcare.pediatrician--> person:doctor
```

---

## 2. 目标

1. 让 entity 本身成为“知识卡片”。
2. 查询一个 entity 时，可以直接看到它的大部分属性。
3. entity 间关系从属性中拆出来，形成清晰的 graph edges。
4. 为模糊、叙事型、非行动型关系保留轻量表达空间。
5. 减少 property predicate 和 relationship predicate 混在一张 facts 表里的认知负担。
6. 给 LLM 一个更自然的更新对象：读取 entity card，然后输出 patch。
7. 保留历史变更能力，但不为了一个字段更新复制整张 entity card。

---

## 3. 非目标

V1 不做完整 graph database，也不引入 Neo4j/RDF 这类系统。

V1 不要求所有 property key 完全规范化。我们接受一部分 long-tail key 由 LLM 管理，但要给常用字段提供稳定模板。

V1 不急着物理迁移已有 facts。可以先实现 entity-centric view 和写入 change log，
再决定是否改底层表结构。

---

## 4. 目标数据模型

这是目标形态，不要求一步到位迁移。Phase 1 可以先从现有 facts 投影出
`EntityCard`。

### 4.1 Entity

`entities` 表仍然是主体，但增加一个一等公民的 `properties_json` 字段。

不要把用户知识直接塞进通用 `metadata`。`metadata` 留给系统内部扩展；用户可读/可更新的属性应该叫 `properties`。

`description` 和 `summary` 分工：

```text
description  短简介，用于搜索结果、列表展示和快速 disambiguation。
summary      wiki-style entity summary，由 Knowledge Doctor 维护。
```

示例：

```json
{
  "id": "731894205617438021",
  "entity_type": "person",
  "canonical_name": "Baby Example",
  "aliases": ["Baby"],
  "description": "A child in the household.",
  "summary": "Baby Example is a child in the household. Their known profile and care information are maintained in structured properties and relations.",
  "summary_updated_at": "2026-07-08T10:00:00Z",
  "summary_source_change_id": "change:abc123",
  "properties": {
    "profile.gender": {
      "value": "male",
      "sensitivity": "normal",
      "updated_at": "2026-07-08T10:00:00Z"
    },
    "profile.birth_date": {
      "value": "2024-11-20",
      "sensitivity": "private",
      "updated_at": "2026-07-08T10:00:00Z"
    },
    "contact.phone": {
      "value": null,
      "sensitivity": "private"
    }
  }
}
```

### 4.2 Relation

`relations` 表保存当前 active / inactive 关系。它不是完整历史表；历史由
`knowledge_changes` 记录。

```text
relations
  id
  subject_entity_id
  relation_type
  object_entity_id
  sensitivity
  status
  source_turn_id
  created_at
  updated_at
  metadata_json
```

示例：

```text
person:self --family.child--> person:child
person:child --family.parent--> person:self
person:child --healthcare.pediatrician--> person:doctor
person:doctor --work.place--> place:clinic
```

### 4.3 Narrative Links / Notes

`relations` 表只保存 strong typed edges：会影响工具调用、查询、权限或生活助理行为的关系。

还有一类 weak narrative edges 更适合放在 entity card 里，而不是进入 typed relation 表。
它们类似 LLM Wiki / Markdown 页面里的自然语言链接。`summary` 可以引用这些背景，
但不能把 weak link 当作 current typed fact：

```text
这个人和某个地方有历史关联
这篇文章提到了某个概念
这个医生曾经看过一次，但不是当前主要医生
这个地点和某个生活事件有关
```

V1 可以在 entity card 中保留轻量字段：

```json
{
  "notes": [
    "Dr. Example once saw Baby Example for an urgent care visit, but is not the current pediatrician."
  ],
  "narrative_links": [
    {
      "target_entity_id": "person:doctor",
      "label": "one-time urgent care visit",
      "description": "Not the current pediatrician; useful context only."
    }
  ]
}
```

规则：

1. 强关系进 `relations`：可查询、可校验、可用于行动。
2. 弱关系进 `notes` / `narrative_links`：可读、可搜索、可解释，但不直接驱动行动。
3. 如果某个 weak link 后续变得稳定且可操作，可以升级成 typed relation。

这层很轻，但给未来的 markdown/wiki layer 留了接口：typed relations 是事实主干，
narrative links 是可读背景。

### 4.4 ChangeLog

`EntityCard` 是 current view，但我们仍然需要 historical view。V1 不建议为了
更新一个 property 就复制整张 entity；也不建议把完整历史塞进 entity JSON。

更好的方式是追加一张 append-only change log：

```text
knowledge_changes
  id
  target_type        # entity_property | relation
  target_id          # entity id or relation id
  operation          # set | delete
  key                # property key or relation type
  before_json
  after_json
  source_turn_id
  source_item_id
  actor_user_id
  created_at
```

更新属性时：

1. 读取 current property。
2. 写一条 `knowledge_changes`。
3. 更新 entity 的 `properties_json` current view。

例子：

```json
{
  "target_type": "entity_property",
  "target_id": "person:abc123",
  "operation": "set",
  "key": "contact.email",
  "before": "old@example.com",
  "after": "new@example.com",
  "source_turn_id": "turn:...",
  "created_at": "2026-07-08T10:00:00Z"
}
```

relation 也一样：`relations` 保存当前边，`knowledge_changes` 保存 set/delete 历史。
`set` 表示 upsert current view：不存在就创建，已存在就更新；真正不同的操作只有
`delete`。

V1 保持单一历史来源：`relations` 只保存当前有效边。替换或删除关系时，必须先向
`knowledge_changes` 追加完整的 before/after snapshot，再更新或物理删除 current row。
因此 current relation 不需要 `active/superseded/deleted` 生命周期状态，也不需要
`supersedes_relation_id`；行存在即表示当前有效。Entity 自身仍可保留 `active/archived`
状态，因为归档实体并不等同于关系或属性的版本历史。

Entity property 本身只保留轻量指针：

```json
{
  "contact.email": {
    "value": "new@example.com",
    "sensitivity": "private",
    "updated_at": "2026-07-08T10:00:00Z",
    "version": 3,
    "last_change_id": "change:abc123"
  }
}
```

默认给 LLM 的 entity card 只包含 current view。只有当用户问“之前是什么”“什么时候改的”
这类问题时，才调用 history API 拉 change log。

`summary` 不在实时写入路径里强制更新。写入路径只更新 current view 和 change log；
Knowledge Doctor 后续根据 entity、relations、notes、narrative links 和 recent changes
生成或刷新 summary。

### 4.5 极简 Registry

即使 property value 不再放在 `facts` 表里，我们仍然需要保留极简 registry。
它的目的不是存储用户事实，而是给 LLM 一个稳定词表：

```text
看到已有字段时，优先复用。
确实没有合适字段时，再创建新字段。
```

V1 可以只保留两张简单注册表。

#### Entity Type Registry

```text
entity_type_registry
  name TEXT
  namespace_id TEXT
  description TEXT
  aliases JSON
  tier TEXT              # curated | learned
  owner_user_id TEXT
  status TEXT            # active | archived | deprecated

  PRIMARY KEY (name, namespace_id)
```

示例：

```text
person        A human individual, including users, family members, friends, and providers.
animal        A pet or other animal.
place         A physical location such as home, office, clinic, or store.
organization  A company, school, clinic group, or other institution.
vehicle       A motor vehicle owned, leased, or regularly used by a person.
```

如果现有 entity type 不合适，LLM 可以创建 learned entity type，但必须写入
`entity_type_registry`，并提供短 description。`concept/event/project/work/product` 等暂不
预置；需要时先作为 learned type，后续根据真实使用统计决定是否晋升 curated。

V1 learned type 与 entity 一样写入 `household:default`。不使用 `object` 作为 entity type，
避免和 relation 的 `object_entity_id/object_ref` 术语冲突；实物场景使用
`physical_object` 或更具体的 learned type。

不提供 active `custom` fallback。Agent 能给出清晰类别时创建 learned type；无法给出有意义
类别时 clarification。已有 `custom:*` entity 只做 legacy read compatibility，不允许继续创建。

#### Predicate Registry

这里的 `predicate` 是广义的字段/关系词表，不要求 value 继续存在 facts 表里。
它可以包含 entity property keys，也可以包含 relation types。

V1 同样保持极简：

```text
predicate_registry
  name TEXT PRIMARY KEY
  value_type TEXT        # string | number | date | entity_ref | ...
  cardinality TEXT       # single_property | multi_literal | single_edge | multi_edge
  description TEXT
  examples JSON
  aliases JSON
  sensitivity TEXT       # public | normal | private | secret
  tier TEXT              # curated | learned
  values JSON
  inverse_predicate TEXT
  auto_inverse BOOLEAN
```

示例：

```text
profile.birth_date       date        single_property  private  A full birth date, YYYY-MM-DD.
contact.phone            phone       multi_literal    private  A phone number associated with an entity.
address.city             address     single_property  normal   City component of an entity's address.
family.child             entity_ref  multi_edge       normal   Relation from a parent entity to a child.
residence.place          entity_ref  single_edge      private  Relation from a resident entity to where it lives.
vehicle.model_year       number      single_property  normal   Four-digit model year of a vehicle.
vehicle.odometer         number      single_property  normal   Current odometer reading; updates preserve history.
vehicle.vin              string      single_property  private  Seventeen-character vehicle identification number.
```

这两张表主要负责减少命名漂移。Predicate registry 不保存 `subject_types/object_type`，
也不维护 predicate/entity type compatibility matrix。`value_type/cardinality/sensitivity`
属于 Backend 结构约束；典型 subject/object 只写在 description/examples 中，供 LLM 理解，
不作为 type gate。

---

## 5. Property Key 稳定策略

这是这个方案最容易漂移的地方：LLM 可能今天写 `birth_date`，明天写 `birthday`，后天写 `dob`。

V1 用四层策略控制漂移。

### 5.1 Registry First

LLM 写入或更新 entity property 前，应该先看 `predicate_registry`。

规则：

1. 如果 registry 里已有合适字段，优先复用。
2. 如果只有近义词，复用已有 canonical key，不新造。
3. 如果确实没有合适字段，声明新的 learned predicate，并提供 description、sensitivity，
   必要时提供 examples。

例子：

```text
用户说：生日
registry 已有：profile.birth_date
=> 使用 profile.birth_date，不创建 birthday / dob
```

### 5.2 常用字段示例

Tool description 可以给常见 entity type 展示一组高频 predicate 示例，帮助 LLM 选择。
这些示例不是白名单，也不由 Backend 组合成 type/predicate matrix；任何 entity type 都可以
使用语义合适、结构匹配的 predicate。

`person` 常用字段：

```text
profile.name
profile.first_name
profile.middle_name
profile.last_name
profile.nickname
profile.birth_date
profile.gender
contact.phone
contact.email
contact.website
```

`place` 常用字段：

```text
address.street
address.city
address.state
address.zip
address.country
contact.phone
contact.website
place.since
```

`organization` 常用字段：

```text
profile.name
contact.phone
contact.email
contact.website
address.city
address.state
```

### 5.3 创建 entity 时预填空字段

当 LLM 决定创建一个 `person`，server 可以根据 type template 初始化常用 property keys，即使当前 value 是 null。

这样有两个好处：

1. LLM 后续更新时能看到已有 key，更可能复用。
2. UI 可以显示稳定的知识卡片结构。

例子：

```json
{
  "profile.name": {"value": "Baby Example", "sensitivity": "normal"},
  "profile.birth_date": {"value": null, "sensitivity": "private"},
  "contact.phone": {"value": null, "sensitivity": "private"}
}
```

### 5.4 Alias / Canonicalization

对常见漂移 key 做 canonical alias：

```text
dob          -> profile.birth_date
birthday     -> profile.birth_date
phone        -> contact.phone
cell         -> contact.phone
email        -> contact.email
```

如果 key 不在 schema，也没有 alias，允许 LLM 创建 long-tail property，但要记录为
learned predicate，并保留 description、sensitivity、tier。新增 learned property 后，
也写入 `predicate_registry`，这样下次同类 entity 更新时，LLM 能看到已有字段并复用。

---

## 6. LLM 更新方式

不要让 LLM 直接“重写整个 entity JSON”。更稳的方式是给它 entity card，然后让它输出 patch。

示例输入：

```json
{
  "entity": {
    "id": "person:child",
    "type": "person",
    "name": "Baby Example",
    "properties": {
      "profile.birth_date": {"value": null},
      "profile.gender": {"value": "male"}
    }
  }
}
```

LLM 输出 patch。这里不使用 `set_properties` / `add_relations` 这种顶层动词前缀。
V1 只需要两个 operation，并按 operation 分组：

```text
set     upsert current value / relation
delete  delete current value / relation
```

```json
{
  "entities": [
    {
      "ref": "child",
      "type": "person",
      "name": "Baby Example"
    },
    {
      "ref": "doctor",
      "type": "person",
      "name": "Dr. Example"
    }
  ],
  "set": {
    "properties": [
      {
        "entity_ref": "child",
        "key": "profile.birth_date",
        "value": "2024-11-20"
      }
    ],
    "relations": [
      {
        "subject_ref": "child",
        "relation_type": "healthcare.pediatrician",
        "object_ref": "doctor"
      }
    ],
    "notes": [
      {
        "text": "Dr. Example once saw Baby Example for an urgent care visit, but is not the current pediatrician."
      }
    ],
    "narrative_links": [
      {
        "target_ref": "doctor",
        "label": "one-time urgent care visit",
        "description": "Context only; not an active healthcare.pediatrician relation."
      }
    ]
  },
  "delete": {
    "properties": [
      {"key": "contact.email"}
    ],
    "relations": [
      {"relation_type": "healthcare.pediatrician", "object_ref": "doctor"}
    ],
    "notes": [
      {"id": "note:abc123"}
    ],
    "narrative_links": [
      {"id": "link:abc123"}
    ]
  }
}
```

`set` 可以缺省为空或省略。`delete` 只有在用户明确要求删除、忘记、纠正时使用。
删除 note / narrative link 时优先使用 id，避免靠文本匹配误删。

server 负责：

1. resolve `entities[]` 中的 refs。
2. canonicalize property key。
3. 对照 `entity_type_registry` 校验声明 type；对照 `predicate_registry` 校验
   value_type/cardinality/sensitivity，不校验 entity type compatibility。
4. 暂存 patch 声明的 learned entity type / learned predicate，只在成功 entity/write 实际
   使用后落 registry。
5. 敏感字段走 confirmation。
6. 根据 `set` / `delete` 追加 `knowledge_changes`。
7. 更新 `properties_json` / `relations` / notes / narrative links current view。

---

## 7. Entity Resolution

自然名字只用于 `entities[]` declaration 和读路径搜索。`set/delete` 的 subject/object 必须是
已存在 entity ID、本批成功声明的 graph ref，或系统保留的 `self` ref；写路径不能直接用
自然名字 endpoint。

推荐 patch 结构是 entity declaration first：

```json
{
  "entities": [
    {"ref": "child", "type": "person", "name": "Baby Example"},
    {"ref": "doctor", "type": "person", "entity_id": "731894205617438021"}
  ],
  "set": {
    "relations": [
      {
        "subject_ref": "child",
        "relation_type": "healthcare.pediatrician",
        "object_ref": "doctor"
      }
    ]
  }
}
```

Resolver 规则：

1. 如果 entity declaration 带 `entity_id`，后端验证 entity 存在且 type 匹配。
2. `self` / `me` 解析到当前 `request_user_id` 对应的 person。
3. 如果 declaration 有 `name` / `aliases` / `type`，按 canonical name 和 alias 搜索。
4. 唯一同类型匹配时绑定到已有 entity。
5. 同名存在其他类型或同类型多个候选时返回 candidates/clarification。
6. 没有匹配、且 declaration 明确提供已注册或 staged type 时，创建 entity。
7. `set/delete` 构建前先生成 ref-to-ID map；任何未命中 endpoint 都拒绝写入。
8. 不根据 predicate 推断 type，不在 write item 阶段隐式创建 entity。

当前核心实现对第 5 条没有强制创建出口。与 LocationResolver 同一个 follow-up CL 将增加
用户确认式 `create_new: true`：现实中确有两个同名 entity 时，不论 type 相同或不同，确认后
都可创建新的稳定 ID；默认复用/clarification/ambiguous 行为保持不变，后续写入使用 ID/ref
消歧。

这样 LLM 负责提出建模意图，后端负责稳定解析和最终写入。

---

## 8. Relation 双向关系

relation schema 可以声明 inverse：

```json
{
  "relation_type": "family.child",
  "inverse_relation_type": "family.parent",
  "repair_missing_inverse": true
}
```

理想路径：

1. LLM 看到用户说“我有个孩子”。
2. LLM 显式写：
   - `self --family.child--> child`
   - `child --family.parent--> self`
3. 后端检查 curated inverse 是否缺失。
4. 如果缺失，后端补齐作为 repair fallback。

对 learned relation，后端不猜。LLM 如果认为它是双向的，需要声明并写两边。

---

## 9. 搜索模型

Entity-centric 后，搜索会更自然。

### 9.1 Entity Search

搜索 entity 时匹配：

1. `canonical_name`
2. `aliases`
3. `description`
4. stable property values
5. 后续可加 embedding

`description` 很重要，它是 entity 的语义摘要，适合向量搜索。

### 9.2 Relation Search

强关系查询走 relation 表：

```text
Baby Example 的儿医是谁？
-> find entity Baby Example
-> relation healthcare.pediatrician
-> object doctor
```

如果 query 只找到 entity，但 relation type 不确定，可以把 entity card + relation inventory 给 LLM 选择。

### 9.3 Narrative Link Search

弱关系查询可以搜索 entity `description`、`notes` 和 `narrative_links`：

```text
Baby Example 之前看过哪些医生？
这个诊所和我们有什么关系？
这家公司为什么在知识库里？
```

这些结果应该以“背景/可能相关”的方式呈现，不直接当作 current typed facts 使用。

### 9.4 History Search

历史查询不走默认 entity card。只有用户明确问历史时，才查 `knowledge_changes`：

```text
这个邮箱之前是什么？
Baby Example 什么时候换过儿医？
我家地址以前改过吗？
```

普通问答默认只使用 current view，避免把旧地址、旧电话、旧 email 常驻 prompt。

### 9.5 Sensitive History

`knowledge_changes` 里会保存旧值，例如旧地址、旧电话、旧 email。它默认不进入
prompt，Inspect 面板也应该默认 redacted。只有用户明确查询历史、并且权限/敏感性策略允许时，
才读取原始值。

---

## 10. Knowledge Doctor

Knowledge Doctor 是后台维护者，不在每次用户写入时阻塞主流程。它可以周期性或按需运行：

1. 找出 summary 缺失或 stale 的 entity。
2. 读取 entity properties、typed relations、notes、narrative links 和 recent changes。
3. 更新 `summary`、`summary_updated_at`、`summary_source_change_id`。
4. 检查 summary 是否错误地把 weak link 写成 current typed fact。
5. 标记重复 entity、predicate 漂移、缺失 inverse relation 等健康问题。

这样 `summary` 就是轻量 wiki layer：人和 LLM 都容易读，但事实主干仍然来自
properties / relations。

---

## 11. 迁移路线

### Phase 1：Entity Card View

先不改物理表。

从现有 facts 聚合出：

```text
EntityCard {
  entity fields
  description
  summary
  properties
  outgoing relations
  incoming relations
  notes
  narrative links
}
```

用于 UI、debug、LLM prompt。

### Phase 2：写入 API 改成 Patch

新增 agent-facing tool：

```text
update_entity(entity_ref, patch_json)
add_relation(...)
```

或者保留 `remember_graph`，但后端内部先生成 entity patch。

### Phase 3：物理拆表

当 entity card 模型稳定后，再把底层拆成：

```text
entities.properties_json
relations
knowledge_changes
entity_type_registry
predicate_registry
```

旧 facts 表可以保留一段时间作为兼容层或 migration source。

---

## 12. 初步结论

这个方向值得做，但不建议立刻大迁移。

最稳的下一步是先做 `EntityCard`：

1. 从现在的 facts 生成 entity-centric view。
2. 在 Inspect 面板里用知识卡片展示 entity。
3. 让 LLM 更新时看到 entity card，而不是散乱 facts。
4. 写入时先记录 change log，再更新 current view。
5. 验证 property key 稳定性、关系建模质量和历史查询体验。

如果这个体验明显更好，再进入物理表结构迁移。
