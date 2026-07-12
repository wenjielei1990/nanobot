# Flexible Entity Types 简版设计

状态：核心设计已实现；LocationResolver 与 confirmed `create_new` 待 follow-up
日期：2026-07-11
范围：Knowledge Store 的 entity type 扩展、predicate 解耦和安全写入边界

ID 约定：新 entity 使用不携带 type 的 opaque decimal string，例如
`731894205617438021`。文中的 `person(Mochi)`、`place(home)` 仅是便于阅读的
`type(name/ref)` 展示记法，不是持久化 ID 格式。旧 `person:*` / `place:*` ID 在本地迁移
完成前继续兼容读取和写入。

---

## 1. 背景

Knowledge Store 当前把 entity type 和 predicate 绑定在一起，并包含一个准备移除的
`custom` fallback：

```text
ENTITY_TYPES = person | place | organization | custom  # legacy current state

predicate.subject_types
predicate.object_type
```

这些字段既参与写入校验，也被 resolver 用来消歧和推断新 entity 类型。类型很少时这比较
严谨，但 entity type 开放扩展后会形成一个需要持续维护的 predicate/type matrix：

```text
新增 entity type
-> 重新检查所有 predicates
-> 更新 subject_types/object_type
-> 处理例外
-> 更新消费端假设
```

这与“Agent 可以创建 learned entity type”的目标矛盾。V1 改为两个独立 registry：

```text
Entity Type Registry  管理 entity 是什么
Predicate Registry    管理知识的形状和语义
```

两者之间不维护类型兼容矩阵。

---

## 2. 核心决策

### 2.1 Entity Type Registry 支持 Curated 和 Learned Types

V1 curated types 收缩为有明确使用场景的一组：

```text
person
animal
place
organization
vehicle
```

- `person`：用户、家庭成员、朋友和个人服务提供者。
- `animal`：宠物和其他动物。
- `place`：住宅、办公室、商店和其他物理地点。
- `organization`：公司、学校、诊所集团和其他机构。
- `vehicle`：用户拥有、租赁或经常使用的汽车及其他交通工具。

以下类型不在 V1 提前 seed，需要时由 Agent 创建 learned type：

```text
concept
event
project
work
product
physical_object
```

原因：

- `concept` 等类型是否高频，应由 learned type 使用统计决定。
- `event` 容易与 Calendar、cron 和 temporal override 重叠。
- `project` 容易与“项目状态属于 docs/code”的现有边界冲突。
- `work` 与 `product` 在软件等对象上边界模糊。
- 不使用 `object` 作为 entity type；代码中 `object_entity_id/object_ref` 已表示 relation
  endpoint。确有实物场景时使用更明确的 `physical_object` 或具体 learned type。

暂不引入 subtype、继承或 ontology hierarchy。

### 2.2 Predicate Registry 不再包含 Entity Type

Predicate 只描述知识的结构和语义：

```text
predicate
value_type
cardinality
default_sensitivity
values
aliases
description
examples
inverse_predicate
auto_inverse
```

移除运行时语义：

```text
subject_types
object_type
strict_subject_types
strict_object_type
```

SQLite 现有 `knowledge_predicates.subject_types/object_type` 列可以暂时保留，避免破坏性
migration，但新代码不再读取、写入或展示它们。后续 schema cleanup 再物理删除。

因此：

- 任何 entity type 都可以使用任何语义合适的 predicate。
- Backend 不负责判断 `animal` 能否使用 `residence.place`。
- Agent 根据 predicate description/examples 选择语义。
- Knowledge Doctor 可以报告疑似语义异常，但不做阻断式类型校验。

原则是：

> LLM 负责语义选择，Backend 负责结构完整性，行为消费端验证自己真正依赖的数据能力。

### 2.3 写路径采用 Declaration-First

移除 predicate type hint 后，写路径不能继续依赖裸名和隐式类型推断。

`remember_graph` 的 `set.properties`、`set.relations` 和 `delete` 中：

- subject/object 只接受已存在的 entity ID；
- 或接受本次 `entities[]` 中已声明并成功解析的 graph ref；
- `self` 可以作为唯一的系统保留 ref，解析到当前 request user；
- 其他自然语言裸名不能直接作为写 endpoint；
- 新 entity 必须在 `entities[]` 中显式声明 type；
- 写入阶段不自动创建 entity，也不根据 predicate 猜 type。

读路径仍然允许按 canonical name、alias 和自然语言搜索。读到唯一候选后，Agent 应使用
返回的 entity ID 写入；多个候选时 clarification。

这条规则避免以下静默错误：数据库只有 `person:Mochi`，新宠物也叫 Mochi，而 Agent
遗漏 entity declaration。如果写路径允许唯一裸名匹配，`animal.species` 会被写到孩子身上。
Declaration-first 会在 endpoint 校验阶段直接拒绝这次写入。

### 2.4 Entity Identity 的类型一致性始终严格

Predicate 不限制 entity type，但 entity declaration 必须保持 identity 一致：

- 显式 `entity_id` 必须存在。
- 已有 entity 的 type 必须与本次声明 type 一致。
- 不允许 declaration 自动 retype 已有 entity。
- 同名或同 alias 存在其他类型 entity 时返回 clarification，不静默创建重复 entity。
- 同类型存在多个候选时返回 ambiguous candidates。
- 声明 type 必须是已注册类型或本批 staged learned type。

例如已有 `person:mochi`，随后声明 `{"ref":"mochi","type":"animal"}`，系统必须返回
clarification。若现实中确实有两个跨类型同名 entity，需要补充消歧信息；未来可以增加
显式、用户确认式的 `create_new`。该出口已排入与 LocationResolver 相同的 follow-up CL；
当前核心 CL 仍只返回 clarification/ambiguous。

### 2.5 Backend 继续保证结构完整性

以下规则继续硬校验：

- subject/object endpoint 必须解析为存在的 entity ID；
- property 和 relation 不能混用；
- `value_type` 和 enum/date/number 等规范化；
- cardinality 和 active slot 唯一性；
- sensitivity 和 secret confirmation；
- temporal interval；
- predicate/type key 格式；
- entity declaration 的 identity/type 一致性；
- curated registry rows 不可被 Agent 覆盖。

Backend 不再硬校验 predicate 与 entity type 的组合。

---

## 3. Registry 模型

### 3.1 Entity Type Registry

```text
knowledge_entity_types
  entity_type       TEXT
  namespace_id      TEXT
  tier              TEXT        curated | learned
  owner_user_id     TEXT
  description       TEXT
  aliases           JSON
  status            TEXT        active | archived | deprecated
  source_turn_id    TEXT
  source_item_id    TEXT
  created_at        TEXT

  PRIMARY KEY (entity_type, namespace_id)
```

命名规则：

- canonical key 使用单数、小写 `snake_case`；
- 必须以字母开头；
- learned type 必须提供简短 description；
- aliases 用于把输入归一到 canonical type；
- type 必须描述可理解的类别，而不是某个实例专属的名字；即使当前只有一个实例，也可以
  创建准确的 learned type。
- Agent 无法给出有意义的类别时返回 clarification，不创建通用 fallback type。

V1 的 entity 全部位于 `household:default`，因此 learned type 也注册到该 namespace：

```text
namespace_id  = household:default
owner_user_id = 创建 type 的 request_user_id
```

Entity type 不使用 predicate 的 `namespace_for()`。未来支持多个 entity namespace 时，再将
规则推广为“type 跟随目标 entity namespace”。

`custom` 不进入 active registry，也不出现在 tool catalog。若升级时发现已有 `custom:*`
entity，可以保留一个 deprecated legacy registry row 供读取和按 ID 更新，但禁止新的
`custom` declaration。Knowledge Doctor 报告这些 entity，等待未来用户确认式 retype
migration；没有 legacy 数据的新安装不创建该 row。

### 3.2 Predicate Description 约定

删除 type matrix 后，description/examples 成为 Agent 选择 predicate 的主要语义依据。

Curated 和 learned predicate 都应遵守：

- description 说明这条知识表达什么；
- relation description 用自然语言说明典型起点和终点；
- description 只提供语义示例，不构成 Backend type constraint；
- 容易混淆的 predicate 提供 1-3 个 examples；
- 新 learned predicate 必须显式声明 description，不能只提供 key。

示例：

```text
residence.place
  description: Relation from a person, animal, or other resident entity to the
               entity representing where it lives.
  examples:
    - person:self -> place:home
    - animal:mochi -> place:home

presence.expected_daytime_location
  description: Temporary or baseline relation from an entity to another entity
               that can be resolved into its expected daytime location.
  examples:
    - person:self -> place:home
    - person:self -> organization:office
```

已有 learned type/predicate 重复声明时直接复用注册定义，incoming description/aliases 不覆盖
现有 row。V1 不在线判断两段自然语言 description 是否“语义冲突”。定义更新未来走显式
review/update 接口。

---

## 4. Agent 接口

### 4.1 Graph Declaration

```json
{
  "entity_types": [
    {
      "type": "appliance",
      "description": "A household appliance owned or regularly used by a person"
    }
  ],
  "entities": [
    {
      "ref": "espresso_machine",
      "type": "appliance",
      "name": "My Espresso Machine"
    },
    {
      "ref": "home",
      "type": "place",
      "entity_id": "731894205617438021"
    }
  ],
  "set": {
    "relations": [
      {
        "subject_ref": "espresso_machine",
        "relation_type": "storage.usual_place",
        "object_ref": "home"
      }
    ]
  }
}
```

处理顺序：

```text
1. parse/stage entity_types[]
2. parse/stage predicates[]
3. resolve/create entities[]
4. build ref -> entity_id map
5. validate every set/delete endpoint against ID/ref map
6. write properties/relations/deletes
7. persist entity types and predicates actually used by successful writes/entities
```

类型声明规则：

- 已注册 type 返回 `existing` 并复用原定义；
- 未注册 type 必须在本批 `entity_types[]` 中声明；
- 声明但未被成功 entity declaration 使用的 type 不落库；
- curated type 不可覆盖；
- learned type 固定写入 `household:default`，owner 是 request user。

### 4.2 Type Catalog

AgentLoop 在每个 Agent turn 开始时调用 `get_definitions()`。此时从 registry 生成 type
catalog，方式与现有 predicate catalog 相同：

- 增加 `_entity_type_catalog(backend)`；
- `remember_graph` 和 `search_knowledge` 的 tool description 展示 type + description；
- `search_knowledge.entity_type` 删除硬编码 enum，接受 string；
- 执行过滤前通过 registry canonicalize type alias；
- 同一个 ReAct loop 内不重建 tool schema；
- 本轮创建的 learned type 从下一个 Agent turn 开始进入 catalog。

不需要修改 ContextAssembler，也不需要每次 tool call 后刷新全部 definitions。

### 4.3 Write Result 回显 Entity Type

失去阻断式 predicate/type 校验后，写结果应帮助 LLM 尽早自查。每个 write/delete result
和 confirmation summary 都回显 endpoint：

```json
{
  "predicate": "presence.expected_daytime_location",
  "subject": {
    "entity_id": "428105973624901557",
    "entity_type": "person",
    "name": "Alice"
  },
  "object": {
    "entity_id": "organization:def456",
    "entity_type": "organization",
    "name": "Costco"
  }
}
```

这不是新的校验层，但 Agent 可以在同一 loop 中发现明显误用并修正。Trace/WebUI 也使用
同一结构，避免只显示 opaque IDs。

---

## 5. Follow-up：Capability Validation

本节属于下一个 follow-up CL/commit，不纳入当前 Entity Type Registry 核心实现。当前 commit
只完成 registry、predicate 解耦、declaration-first 写入和相关兼容清理。

程序行为不依赖 nominal entity type，而依赖实际可用数据。共享 capability resolver 放在
`nanobot/knowledge/`，消费端只调用共享实现，不各自复制规则。

### 5.1 LocationResolver V1

建议接口：

```text
LocationResolver.resolve(entity_id) -> ResolvedLocation | None
```

V1 capability 规则：

1. entity 存在；
2. 如果同时有 canonical geo latitude/longitude，返回 coordinates；
3. 否则收集 `address.street/city/state/zip/country`，存在可用组合时返回 address query；
4. 两者都没有时返回 `None`。

`ResolvedLocation` 至少包含：

```text
source_entity_id
label
latitude/longitude  optional
address_query       optional
```

它不检查 `entity.entity_type == place`。因此以下 entity 只要有 location capability 都可用：

```text
place:home
organization:office
person:dad
```

如果只有部分地址且下游无法解析，仍返回失败，由消费端 fallback。

### 5.2 Daily Briefing / Weather

读取 `presence.expected_daytime_location` 后：

```text
object_entity_id
-> LocationResolver.resolve(...)
-> success: weather/commute 使用 resolved location
-> None: 记录诊断，fallback home/config location
```

其他需要 location 的模块必须复用同一个 resolver。未来出现新的 capability 时，再增加共享
resolver，不把 capability 重新塞回 Predicate Registry。

### 5.3 用户确认式同名 Entity 创建

本项与 LocationResolver 一起进入 follow-up CL，不纳入当前核心实现。当前 resolver 在以下
两种情况都只返回 clarification/ambiguous，没有强制创建出口：

- 已有同名但不同 type entity，例如已有 `person:Mochi`，又声明 `animal:Mochi`；
- 已有同名且相同 type entity，例如两个不同的 `person:Alex`。

Follow-up 增加显式 `create_new: true` declaration。默认行为不变：

```text
唯一同名同类型匹配  -> 复用已有 entity
同名不同类型        -> clarification
同名同类型多候选    -> ambiguous candidates
用户确认 create_new -> 创建新的稳定 entity ID
```

示例：

```json
{
  "entities": [
    {
      "ref": "alex_neighbor",
      "type": "person",
      "name": "Alex",
      "description": "The neighbor who lives next door",
      "create_new": true
    }
  ]
}
```

约束：

- `create_new` 只能在 Agent 已向用户确认“这是另一个实体”后使用；
- 不把 `create_new` 当作普通 upsert 开关；无冲突时仍走正常 declaration；
- 同名同类型创建时应提供 description 或有区分度的 alias；
- 新 entity 使用独立 ID，同批 writes 通过 graph ref 精确指向它；
- 后续按名字读取多个候选时继续返回 candidates，写入仍必须使用 ID/ref；
- `create_new` 只绕过同名复用/冲突判断，不允许绕过 type registry、entity_id/type 一致性
  或其他结构校验；
- 是否引入一次性 confirmation token，可在实现时与现有 secret confirmation 模式比较后决定。

---

## 6. Curated Entity 建模

### 6.1 Pet

Pet 使用 curated `animal` type；`pet` 是角色关系，不是 type：

```text
animal:mochi
  profile.name = "Mochi"
  animal.species = "dog"
  animal.breed = "Shiba Inu"

person:self --care.pet--> animal:mochi
animal:mochi --residence.place--> place:home
```

`animal.*`、`care.pet` 和 `residence.place` 的 descriptions/examples 应覆盖这些用法，但
Backend 不维护 animal/person/place 的组合白名单。

### 6.2 Vehicle Predicate Pack

`vehicle` 进入 curated entity types 后，以下高频字段同时进入 curated predicate registry，
避免 Agent 为每辆车重复创建近义 learned predicates：

| Predicate | Value Type | Sensitivity | 说明 |
|---|---|---|---|
| `vehicle.make` | string | normal | 品牌或制造商，例如 Toyota |
| `vehicle.model` | string | normal | 车型，例如 RAV4 |
| `vehicle.model_year` | number | normal | 四位 model year |
| `vehicle.color` | string | normal | 车身颜色 |
| `vehicle.odometer` | number | normal | 当前非负里程表读数 |
| `vehicle.odometer_unit` | enum | normal | `miles` 或 `kilometers` |
| `vehicle.license_plate` | string | private | 当前车牌，规范化为大写 |
| `vehicle.vin` | string | private | 17 位 VIN，规范化为大写 |

所有字段都是 `single_property`。`vehicle.odometer` 的新读数 supersede 当前 active value，
旧读数通过 change history 保留；value 和 unit 分开，避免把 `42100 miles` 存成不可计算字符串。

Backend 只校验 model year、非负数字、单位枚举和 VIN 格式，不强制里程单调递增。现实中存在
录入纠错、仪表更换和单位修正，单调性异常未来由 Knowledge Doctor advisory 报告更合适。

车牌和 VIN 属于个人资产标识，默认 `private`，但不是认证凭据，因此不使用 `secret`
confirmation。Predicate description/examples 说明典型 vehicle subject，runtime 仍不建立
predicate/entity type compatibility matrix。

---

## 7. 当前核心 CL 实现工作

### 7.1 Model 和 Store

- 新增 `EntityTypeRecord` 和 `knowledge_entity_types` CRUD。
- seed `person/animal/place/organization/vehicle`。
- 增加 type canonicalization、alias resolution 和 namespace 查询。
- curated type 不可覆盖；被使用的 type 只能 archive。
- `custom` 不允许新建；仅在检测到 legacy `custom:*` entity 时保留 deprecated read compatibility。
- Predicate model/runtime spec 删除 `subject_types/object_type` 读取和写入。
- 物理旧列暂时保留但完全停用，并记录未来 cleanup migration。
- Predicate 增加可选 `examples`；learned declaration 要求 description。

### 7.2 Backend 和 Resolver

- 将硬编码 `ENTITY_TYPES` 替换为 Entity Type Registry lookup。
- 增加 staged `entity_types[]` declaration。
- 保留 entity_id/type 一致性、同名错型 clarification 和禁止自动 retype。
- `set/delete` endpoint 只接受 entity ID、成功 graph ref 或系统 `self` ref。
- 删除写路径裸名解析、default-person 创建和 predicate expected-type 分支。
- 移除 predicate declaration/write 的 subject/object type 校验。
- 读路径继续支持 name/alias 搜索和 ambiguity candidates。
- 成功使用后才持久化 staged entity type/predicate。

### 7.3 Agent Tools

- `remember_graph` 支持 `entity_types[]`，并明确 declaration-first 规则。
- 每个 Agent turn 生成 type catalog。
- `search_knowledge.entity_type` 移除 enum，并 canonicalize alias。
- Predicate catalog 展示 description/examples，不展示 subject/object types。
- write/delete/confirmation result 回显 subject/object 的 ID、type 和 name。

### 7.4 Curated Predicate 文案

- 清理 curated definitions 中的 `subject_types/object_type`。
- 更新 relation descriptions，说明典型 endpoint 语义。
- 为容易混淆的 predicates 增加 examples。
- 增加常用 curated `vehicle.*` property predicates 和 deterministic normalizers。
- learned predicate 没有 description 时返回 clarification。

### 7.5 Knowledge Doctor

- 删除基于 predicate `subject_types/object_type` 的 mismatch 检查。
- 保留 entity identity/type 自相矛盾、未注册 type、命名漂移和重复 type 检查。
- 可增加 LLM/heuristic 语义异常报告，但仅 advisory，不阻断写入。
- 疑似错型 entity 只报告，不自动 retype。

### 7.6 Tests

- curated/learned type seed、注册、namespace、alias 和不可覆盖。
- 新 entity declaration 使用 `custom` 时拒绝。
- legacy `custom:*` entity 仍可读取和按 ID 更新，但不会进入 active type catalog。
- 未使用 staged type 不落库；成功 entity declaration 使用后落库。
- entity_id/type mismatch、同名错型和多候选返回 clarification/ambiguous。
- set/delete 使用裸名 endpoint 时拒绝。
- set/delete 使用 ID、declared ref 和 `self` 时成功。
- 未声明新 entity 不会由 writer/resolver 隐式创建。
- 任意 entity type 可以使用任意结构匹配的 predicate。
- property/relation/value/cardinality/sensitivity/temporal 校验仍生效。
- write result 和 confirmation summary 回显 endpoint type/name。
- type catalog 按 turn 刷新；search type alias 正确过滤。
- `animal --residence.place--> place` 端到端成功。
- 旧 predicate type columns 即使有值也不影响 runtime 行为。

---

## 8. Follow-up CL：LocationResolver 与同名 Entity 确认创建

### 8.1 LocationResolver

- 新增 `nanobot/knowledge/location_resolver.py`。
- 定义 `ResolvedLocation` 和 address/coordinates 解析顺序。
- Daily Briefing、weather 和 commute 只调用共享 resolver。
- 失败时统一记录诊断并 fallback。
- 测试 place/organization/person 上的 address 或 coordinates。
- 测试无 location capability 时返回 None，并由 briefing 使用 fallback。

### 8.2 Confirmed Duplicate Entity Creation

- `entities[]` 增加用户确认后的显式 `create_new: true`。
- 支持同名不同 type 和同名相同 type 创建新的稳定 ID。
- 默认唯一匹配复用、冲突 clarification/ambiguous 行为保持不变。
- 要求同名同类型的新 entity 提供 description 或可区分 alias。
- 写结果回显新 entity ID/type/name，后续写入只使用 ID/ref。
- 测试默认拒绝、确认后创建、同批 ref 写入和后续 read-side candidates。

---

## 9. 非目标和已接受限制

V1 不做：

- subtype、继承或 RDF/OWL ontology；
- predicate/entity type compatibility matrix；
- 自动推断新 entity type；
- 写路径自然语言 endpoint resolution；
- 未确认情况下绕过同名 entity clarification/ambiguity；
- 自动 retype；
- 每轮自动 promote learned type 为 curated。

### 9.1 Retype 保留 Identity

新 entity ID 不再包含 type，因此确认“这是同一个 entity 的分类修正”后，可以保留 ID，
更新 `entity_type` 并记录 change history，不需要重连 properties、relations 或 temporal facts。

Retype 仍不能自动执行，因为系统必须先区分：

```text
同一个 entity 分类错了 -> 保留 ID，确认式更新 entity_type
现实中有两个同名 entity -> 创建新 ID，不修改原 entity
```

旧 typed IDs 在本地迁移完成前仍可运行，但其 type prefix 可能与 `entity_type` 漂移；因此旧
entity 的 retype 应等待 ID migration tool 执行完毕。此前 Knowledge Doctor 只报告。

本地迁移工具默认只做 dry-run：

```bash
uv run nanobot knowledge migrate-entity-ids --verbose
```

确认计划后，停止正在使用 Knowledge DB 的 nanobot 进程，再执行：

```bash
uv run nanobot knowledge migrate-entity-ids --apply --verbose
```

也可以直接运行 `scripts/migrate-knowledge-entity-ids.py`。Apply 默认先创建带 UTC timestamp
的 SQLite backup，然后在 `BEGIN IMMEDIATE` transaction 中更新 entity、relation、temporal、
slot key 和 change-history references；任一校验失败都会 rollback。迁移保留
`knowledge_entity_id_aliases`，让旧 ID 继续解析到新数字 ID。`--no-backup` 只用于已有外部
备份的受控环境。

### 9.2 Curated Type 晋升

Learned type 的 entity 数量、使用频率、跨用户重复率和命名漂移，是是否晋升 curated 的
依据。先运行 learned mechanism，再根据真实数据晋升，避免提前 seed 模糊类型并掩盖需求
信号。

---

## 10. 待评审问题

1. V1 canonical geo predicate 使用 `geo.latitude/geo.longitude`，还是复用已有 metadata？
3. Learned type 晋升 curated 的最小使用阈值如何定义？
