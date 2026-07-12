# Personal Knowledge Store 设计

状态：草案  
日期：2026-07-01  
主题：在 nanobot 中引入个人知识库，并与现有 memstore / transcript 分工协作

> 更新说明（2026-07-11）：本文中的固定 `ENTITY_TYPES`、predicate
> `subject_types/object_types` 和基于 type hint 的隐式写入解析，已被
> `docs/memory/flexible-entity-types-design.md` 取代。相关段落保留为早期设计背景，不代表
> 当前实现方向。
>
> ID 更新（2026-07-12）：新 entity 使用不携带 type 的 opaque decimal string ID。本文
> 保留的 `person:p_01` 等写法仅为早期可读图示，不再代表持久化 ID 格式。

---

## 0. V1 Scope 与关键决策（2026-07-01）

原始设计偏"图引擎"，中间版本又收得太窄，变成 `subject=user` 的 profile
facts。现在 V1 调整成一个**小而可靠、household-scoped、graph-ready 的 entity
facts 层**：先支持家庭成员、非使用者联系人、地点、组织和家庭共享 namespace，再逐步长出更完整的
graph engine。
下文各节按此对齐。

**V1 做：**

1. **三张表**：`knowledge_entities`（实体）+ `knowledge_facts`（属性/关系事实）+
   `knowledge_predicates`（词表 registry，curated 镜像 + learned 注册，§7.3）。V1
   支持 `person` / `place` / `organization` 这几类实体，以及
   property fact 和 entity-to-entity edge fact。见 §5.6。
2. **显式写入**：agent 在用户明确表达耐久事实时调 `remember_fact`（§7），写入路径内含 ConfirmationPolicy（§9）。**不做后台 LLM 抽取**（那是后续 phase）。
3. **两层词表**（§7）：curated（代码钉死，如 profile/address/work/residence/family，零漂移）+ learned（agent 运行时可创建，过 resolver 归一化）。
4. **provenance / supersede / sensitivity / status** —— 这几样是相对 memstore 的核心价值，必做。
5. 首个真实用例 = **家庭 + 天气/单位**：在 `household:default` namespace 下存
   generated `person:*` / `place:*` / `organization:*` 实体；`home`、`dad`、`mom`
   只是 aliases / role hints，不是实体主键；home place 存地址；家庭成员通过 edge 指向
   home/work place；preflight 注入 `system.knowledge`，
   agent 传给 `weather.py`。V1 边界"恰好够服务这条链路"。
6. **产品范围 personal-first + family-enabled**：大多数时候这是一个人的 agent，但家里的
   voice / tablet / display 设备天然会被家庭成员共同使用。V1 支持 household 内几个人作为
   request user 使用 agent；朋友、同事、邻居等可以作为 `person:*` 被记住，但默认只是
   knowledge-only contact，不是 agent 使用者。

**V1 不做（schema 预留，加逻辑不改表）：**

- `fact_events` / `namespace_memberships` 表、embedding 版 resolver、LLM extractor。
- 完整多账号权限解析、通用 shared namespace（见下）。V1 只保留 household 所需字段。
- team / project / enterprise 级协作空间。这是另一个产品方向，不放进 V1。

**两条硬规则：**

- **单一 source of truth**：程序要读取的 typed 字段**唯一权威是 knowledge**。同一事实的 **typed 值只写 knowledge，不在 memstore 重复**（后台抽取上线后，让 compressor 跳过 knowledge 拥有的 predicate）；memstore 只存**动机 / 使用场景 / 偏好背景**（"为什么"），**永不覆盖 typed fact**、读取时也不参与取值。**读取优先级 `KnowledgeStore > runtime metadata > config`**；config 迁移后只作**初始 seed / fallback**，不再是家庭成员、home/work、单位偏好的权威来源。
- **request user / namespace / subject 分离**：`request_user_id` 表示当前请求是谁发起的；
  `namespace_id` 表示知识属于哪个空间，例如 `household:default`；
  `subject_entity_id` 表示事实说的是谁/什么，例如 `person:p_01`、`person:p_02`、
  `place:pl_01`、`organization:org_01`。不要再用 `user` 同时表达这三层。
- **多用户保列 + 默认值**：每行/每 API 都带 `owner_user_id` + `namespace_id`。
  V1 默认 `owner_user_id=DEFAULT_USER`；家庭共享事实默认
  `namespace_id="household:default"`，个人/私有事实进入 `personal:<request_user_id>`。**不建**
  家庭成员权限解析 / namespace membership；等真多 request user 时加一层解析，**不迁移 schema**。

---

## 1. 背景

nanobot 现在已经有几类长期上下文：

1. `transcript / source item`
   - 完整记录每轮对话、工具调用、工具结果。
   - 是可追溯的原始证据层。
2. `memstore`
   - 从 transcript 派生出自然语言 memory item。
   - 适合保存偏好、项目背景、讨论结论、用户长期目标等。
3. `runtime context`
   - 当前时间、位置、channel、session 等本轮元数据。
   - 只对当前 turn 有效。

但是生活助理还需要另一类信息：**稳定、结构化、可更新的家庭/个人事实**。

例如：

- 家庭默认住址在哪里。
- 爸爸、妈妈、孩子分别是谁。
- 某个家庭成员在哪里工作，办公地点在哪里。
- 家庭成员、朋友、同事、邻居是谁。
- 某个人的电话、邮箱、关系、生日。
- 家庭成员常去地点、通勤地点、默认日历、常用购物地点。
- 某个实体之间的关系，例如 “Example Friend 是用户的同事”，“Example Store 是常用购物地点”。

这些信息不太适合只作为自然语言 memory item 存在。它们更像一个小型家庭/个人 knowledge graph / knowledge engine。

---

## 2. 目标

V1 目标：

1. 建立 `KnowledgeStore`，保存 typed entity + typed fact。
2. 与 transcript / memstore 保持清晰分工。
3. 每条 knowledge fact 都能追溯到来源 turn/source item。
4. 支持 query-time 选择性注入，不把所有个人信息常驻 prompt。
5. 支持事实更新、覆盖、supersede，而不是简单追加冲突事实。
6. 给敏感信息预留安全边界，例如住址、电话、邮箱。

V1 不追求：

1. 完整 RDF / ontology。
2. Neo4j 级别的复杂图查询。
3. 自动从所有历史对话大规模回填知识。
4. 企业级团队共享 / 协作知识图谱。
5. 复杂推理，例如多跳路径推理、概率图模型。

一句话：

**V1 先做一个小而可靠、graph-ready 的 household / personal knowledge substrate。**

---

## 3. 核心分工

| 层 | 存什么 | 形式 | 主要用途 |
|---|---|---|---|
| Transcript / Source Item | 原始对话、工具调用、工具结果 | append-only log | 真值层、审计、恢复、回放 |
| Memstore | 对话压缩后的自然语言记忆 | memory item | 召回背景、偏好、项目上下文 |
| KnowledgeStore | 稳定家庭/个人事实、实体、关系 | typed entity + typed fact | 提供当前事实视图、实体检索、结构化上下文 |

重要边界：

```text
transcript 负责 “原始证据是什么”
memstore 负责 “我们聊过什么、为什么有这个上下文”
knowledge store 负责 “系统现在认为哪些事实成立”
```

---

## 4. 为什么不能只用 memstore

memstore 很适合保存类似这样的自然语言：

```text
用户希望 voice 模式下简单问题回答更短。
用户正在把 nanobot 做成生活助理。
用户计划先实现 daily briefing 的 weather + calendar V1。
```

但是它不适合直接承担 structured fact view：

```text
place:pl_01 address.city = Example City
person:p_01 profile.name = Example Parent
person:p_02 work.place -> place:pl_02
place:pl_02 address.city = Mountain View
```

原因：

1. **更新困难**
   - “用户以前住 A，现在住 B” 在 memstore 里可能变成两条自然语言记忆。
   - KnowledgeStore 可以把旧 fact 标记为 `superseded`。

2. **检索不够精确**
   - 电话、邮箱、地址这种信息需要 exact retrieval。
   - 向量检索适合语义相近，但不适合精确字段读取。

3. **安全边界不同**
   - 电话、住址、邮箱不应该默认进入所有 prompt。
   - KnowledgeStore 可以按 sensitivity 和 query intent 控制注入。

4. **实体关系需要规范化**
   - “妈妈”、“我妈”、“母亲” 应该指向同一个 person entity。
   - memstore 可以记叙事，KnowledgeStore 负责 canonical entity。

---

## 5. 数据模型

### 5.0 Lightweight personal property graph

这份设计中的 KnowledgeStore 更准确地说是：

```text
entity store + fact/edge store
```

它不是 V1 就要实现 Neo4j/RDF 那种重型 graph engine，但数据模型应该从第一天就支持
property graph：

1. `Entity` 是 node。
2. `Fact` 既可以表示 node property，也可以表示 entity-to-entity edge。
3. 当 `object_entity_id is None` 时，fact 是 literal property。
4. 当 `object_entity_id != None` 时，fact 是 graph edge。

例子：

```text
place:pl_01 address.city = "Example City"             # property fact
person:p_01 --residence.place--> place:pl_01         # edge fact
person:p_02 --work.organization--> organization:org_01 # edge fact
person:p_02 --work.place--> place:pl_02              # edge fact
person:p_01 --family.child--> person:p_03            # person-to-person edge fact
```

V1 要做的是 lightweight personal property graph substrate，而不是完整 graph database。

### 5.1 Entity

Entity 表示一个稳定对象。

代码命名上，模型类放在 knowledge module 里，因此使用短名 `Entity` / `Fact`，避免
`KnowledgeEntity` / `KnowledgeFact` 这种重复前缀。服务边界仍保留 `KnowledgeStore`。

```python
class Entity:
    id: str
    owner_user_id: str
    namespace_id: str
    entity_type: str  # person | place | organization | custom
    canonical_name: str
    aliases: list[str]
    description: str
    tags: list[str]
    status: str       # active | archived
    metadata: dict
    created_at: str
    updated_at: str
```

例子：

```json
{
  "id": "person:p_01",
  "owner_user_id": "user_wenjie",
  "namespace_id": "household:default",
  "entity_type": "person",
  "canonical_name": "Example Parent",
  "aliases": ["Example Parent", "爸爸", "dad"],
  "description": "Father in the household.",
  "tags": ["family", "parent", "dad"],
  "status": "active"
}
```

```json
{
  "id": "place:pl_01",
  "owner_user_id": "user_wenjie",
  "namespace_id": "household:default",
  "entity_type": "place",
  "canonical_name": "Home",
  "aliases": ["家", "home", "我家"],
  "description": "The household's home.",
  "tags": ["home", "household", "default_location"]
}
```

### 5.2 Fact

Fact 表示一个实体上的结构化事实或两个实体之间的关系。

```python
class Fact:
    id: str
    owner_user_id: str
    namespace_id: str
    subject_entity_id: str
    predicate: str
    slot_key: str
    value: str | float | int | bool | dict | None
    value_type: str       # string | number | boolean | entity_ref | address | email | phone | date | json
    object_entity_id: str | None
    confidence: float
    sensitivity: str      # public | normal | private | secret
    status: str           # active | superseded | deleted
    source_item_id: str | None
    source_turn_id: str | None
    supersedes_fact_id: str | None
    valid_from: str | None
    valid_to: str | None
    created_at: str
    updated_at: str
    metadata: dict
```

例子：

```json
{
  "owner_user_id": "user_wenjie",
  "namespace_id": "household:default",
  "subject_entity_id": "place:pl_01",
  "predicate": "address.city",
  "slot_key": "address.city",
  "value": "Example City",
  "value_type": "string",
  "confidence": 0.95,
  "sensitivity": "private",
  "status": "active",
  "source_item_id": "src-..."
}
```

```json
{
  "owner_user_id": "user_wenjie",
  "namespace_id": "household:default",
  "subject_entity_id": "person:p_02",
  "predicate": "work.place",
  "slot_key": "work.place",
  "value": null,
  "value_type": "entity_ref",
  "object_entity_id": "place:pl_02",
  "valid_from": "2022-03",
  "valid_to": null,
  "confidence": 0.9,
  "sensitivity": "normal",
  "status": "active"
}
```

```json
{
  "owner_user_id": "user_wenjie",
  "namespace_id": "household:default",
  "subject_entity_id": "person:p_01",
  "predicate": "family.child",
  "slot_key": "family.child:person:p_03",
  "value": null,
  "value_type": "entity_ref",
  "object_entity_id": "person:p_03",
  "confidence": 0.9,
  "sensitivity": "normal",
  "status": "active"
}
```

### 5.3 Property fact vs edge fact

同一个 `Fact` schema 可以表达两类关系。

Property fact：

```json
{
  "subject_entity_id": "person:p_01",
  "predicate": "preferences.temperature_unit",
  "value": "fahrenheit",
  "value_type": "string",
  "object_entity_id": null
}
```

Edge fact：

```json
{
  "subject_entity_id": "person:p_02",
  "predicate": "work.organization",
  "value": null,
  "value_type": "entity_ref",
  "object_entity_id": "organization:org_01"
}
```

这样 V1 可以先做简单查询：

```text
get active facts where subject=person:p_02 and predicate=work.place
```

后续再扩展到轻量图遍历：

```text
person:p_02 -> work.organization -> organization:org_01
person:p_02 -> work.place -> place:pl_02
```

### 5.3.1 Predicate path（V1）

V1 的 subject 是实体，predicate 表示这个实体上的属性或关系。不要把 subject 藏进
predicate，例如不要写 `user.home.address` 或 `mom_work_address`。推荐使用简短的
**dotted path** 表达属性分组：

```text
profile.name
profile.birth_date
address.street
address.city
address.state
address.zip
place.since
residence.place
work.organization
work.place
relationship.person
family.spouse
family.parent
family.child
preferences.temperature_unit
profile.timezone
```

这样 subject/entity 和 predicate 的边界清楚：

```text
place:pl_01      address.city = Example City
place:pl_01      place.since = 2022-04
person:p_02      work.place -> place:pl_02
person:p_02      work.organization -> organization:org_01
person:p_01      preferences.temperature_unit = fahrenheit
person:p_01      family.child -> person:p_03
person:p_01      relationship.person -> person:p_04 metadata.kind = friend
```

实体 ID 从创建时就是 opaque stable id；`dad`、`mom`、`home`、`Example Friend` 是 alias / role
hint / resolver handle。后续改名或补充关系时，facts 不需要迁移。

V1 限制 predicate dotted path 在 2-3 层，避免把它变成自由 JSON document store。

### 5.3.2 Household starter graph（V1）

初版可以用一个 household namespace 表达家庭助理的基本世界。注意：`household:default`
只是 namespace/scope，不是图里的 household entity。

```text
namespace: household:default

person:p_01
  profile.name = Example Parent
  profile.birth_date = ...
  account.user_id = user_id_1
  aliases = ["Example Parent", "dad", "爸爸"]
  residence.place -> place:pl_01
  family.spouse -> person:p_02
  family.child -> person:p_03
  relationship.person -> person:p_04 metadata.kind = friend

person:p_02
  profile.name = ...
  profile.birth_date = ...
  account.user_id = user_id_2
  aliases = ["mom", "妈妈"]
  residence.place -> place:pl_01
  family.spouse -> person:p_01
  family.child -> person:p_03
  work.organization -> organization:org_01
  work.place -> place:pl_02

person:p_03
  profile.name = Baby Example
  profile.birth_date = ...
  aliases = ["son", "儿子", "Baby Example"]
  family.parent -> person:p_01
  family.parent -> person:p_02

place:pl_01
  canonical_name = Home
  aliases = ["home", "家", "我家"]
  address.street = 123 Example Street
  address.city = Example City
  address.state = EX
  address.zip = 99999
  place.since = 2022-04

organization:org_01
  profile.name = ...

place:pl_02
  address.city = ...

person:p_04
  profile.name = Example Friend
  aliases = ["Example Friend"]
  relationship.person -> person:p_01 metadata.kind = friend
  work.organization -> organization:org_02
  residence.place -> place:pl_03
```

### 5.3.3 Entity modeling rules（V1）

为了避免把所有东西都塞回一个 `user` profile，V1 建模时遵守几条简单规则：

1. **Person 是人**：爸爸、妈妈、孩子、朋友、同事都是 generated `person:*`。
2. **Place 是物理地点**：家、公司办公室、Example Store 门店、学校都是 `place:*`。
3. **Organization 是组织**：公司、学校、医疗机构是 `organization:*`。
4. **Household 是 namespace/scope，不是 entity**：家庭共享 facts 放在
   `household:default` namespace；家庭关系本身用 person-to-person edge。
5. **家庭关系用 edge**：`family.spouse`、`family.parent`、`family.child` 表达关系。
   V1 可以在一次 service transaction 里显式写 inverse edge，例如 spouse 双向、child/parent
   成对写，换取简单查询。
6. **工作关系拆成两层**：`person:p_02 --work.organization--> organization:org_01`
   表示雇主；`person:p_02 --work.place--> place:pl_02` 表示实际通勤地点。
7. **居住关系用 edge**：不要写 `person:p_01.home_address`，而是
   `person:p_01 --residence.place--> place:pl_01`，地址字段属于 `place:pl_01`。
8. **能使用 agent 的人只是 Person 的子集**：只有带 `account.user_id` 或被 voice/session
   映射到某个 `request_user_id` 的家庭成员才是 agent user。朋友、同事、邻居也可以是
   `person:*`，但通常没有 `account.user_id`，只是 knowledge-only contact。
9. **外部联系人也可以有结构化事实**：例如朋友的工作单位、家庭住址、生日、联系方式。这些
   facts 仍然走 sensitivity / confirmation；尤其是他人的住址、电话、邮箱默认 private。

### 5.4 Request user scope：personal-first + household-enabled

从第一版开始，KnowledgeStore 应该显式支持**家庭内多 request user 隔离**，但不把产品范围扩展到
企业级 team / project workspace。

关键字段：

| 字段 | 含义 |
|---|---|
| `owner_user_id` | 这条 entity/fact 的拥有者或创建者 |
| `namespace_id` | 知识所属命名空间，例如 personal / household |

推荐命名：

```text
personal:<user_id>
household:<household_id>
```

V1 家庭助理默认写入：

```text
owner_user_id = request_user_id
namespace_id = household:default
```

个人私有事实可以进入 `personal:<request_user_id>`，家庭共享事实进入
`household:default`。共享知识必须显式写入 household namespace，不能默认跨用户可见。

例子：

| namespace | 内容 |
|---|---|
| `personal:user_a` | 用户 A 的住址、联系方式、个人偏好 |
| `personal:user_b` | 用户 B 的住址、联系方式、个人偏好 |
| `household:family_1` | 家庭 Wi-Fi、家庭购物清单、共享地点 |

朋友、同事、邻居这类外部联系人可以存在于 `household:family_1`（全家都认识）或某个
`personal:<user_id>`（只有某个家庭成员认识）里。关键是：**一个 `person:*` 实体不等于一个
agent 使用者**；只有链接到 `account.user_id` 的 person 才能作为 request user 身份出现。

### 5.4.1 Request user account vs household person

不要把 `user_id_1` 直接当成 person entity id。推荐分开：

```text
request_user_id = user_id_1        # 当前请求者账号 / 当前说话者 / 鉴权主体
person entity = person:p_01        # 家庭成员实体，生成的稳定 id
family role / alias = dad          # alias / relationship metadata，不是主键
```

可以用 facts 连接它们：

```text
person:p_01 account.user_id = user_id_1
person:p_02 account.user_id = user_id_2
person:p_01 family.spouse -> person:p_02
person:p_01 family.child -> person:p_03
person:p_03 family.parent -> person:p_01
```

这样以后家庭内多 request user 自然成立：不同账号可以映射到不同 person，也可以共同属于同一个
`household:default` namespace。朋友、同事等 contact-only person 不需要 `account.user_id`。

### 5.4.2 Bootstrap / self 解析（V1）

冷启动时不能假设 starter graph 已经存在。V1 必须定义最小 onboarding / auto-create 规则：

1. Onboarding 或第一次 knowledge 写入时，自动创建 `household:default` namespace。
2. `self` 不是存储实体。它只是 resolver keyword。
3. 如果 `request_user_id` 还没有对应 person，创建生成 ID 的 person，例如 `person:p_01`，并写入：
   `person:p_01 account.user_id = <request_user_id>`。
4. 如果用户说“我 / me / 我的”，agent 可以传 `subject="self"`；server 根据
   `request_user_id -> account.user_id -> person:*` 解析到具体 person。
5. 如果用户说“我家 / home / 家”，且 home place 不存在，resolver 可以按需创建生成 ID 的
   `place:*`，并加 aliases/tags，例如 `home`、`家`、`default_location`。
6. 如果用户说“爸爸 / dad / 妈妈 / mom”，且对应 person 不存在，resolver 创建生成 ID 的
   person，并把 dad/mom 作为 alias 或 family relationship metadata；不要创建 role-based
   可读主键。

如果 onboarding 已经知道当前用户家庭角色，例如 dad/mom，也仍然创建 generated person id；
角色只写 aliases/tags/metadata 或 `family.*` edge。后续用户说“我是 Example Parent / 我是爸爸”时，
更新同一个 `account.user_id` 对应 person，而不是新建第二个 person。

### 5.5 Fact status

KnowledgeStore 不应该简单覆盖旧事实。推荐使用状态模型：

| status | 含义 |
|---|---|
| `active` | 当前认为成立 |
| `superseded` | 被新事实替代 |
| `deleted` | 用户明确要求删除或系统判定不再可用 |

例如用户说：

```text
我现在搬到 Previous Example City 了。
```

系统可以：

1. 将旧 home place 的 `address.city = Example City` 或 `address.street = ...`
   标记为 `superseded`。
2. 写入新的 home place `address.*` facts。
3. 两条 fact 都保留 source provenance。

### 5.6 V1 落地 schema（三张表）

V1 建三张表：`knowledge_entities` + `knowledge_facts` + `knowledge_predicates`。
`fact_events` / `namespace_memberships` 等到 Phase 2+ 再加。

```sql
CREATE TABLE knowledge_entities (
  id TEXT PRIMARY KEY,
  owner_user_id TEXT NOT NULL,
  namespace_id TEXT NOT NULL,
  entity_type TEXT NOT NULL,              -- person|place|organization|custom
  canonical_name TEXT NOT NULL,
  aliases TEXT,                           -- JSON array
  description TEXT,
  tags TEXT,                              -- JSON array; deterministic match / filtering
  status TEXT NOT NULL,                   -- active|archived
  source_turn_id TEXT,
  source_item_id TEXT,
  created_at TEXT,
  updated_at TEXT,
  metadata TEXT
);
CREATE INDEX ix_entities_scope_type
  ON knowledge_entities(namespace_id, entity_type, status);
CREATE INDEX ix_entities_name
  ON knowledge_entities(namespace_id, canonical_name, status);

CREATE TABLE knowledge_facts (
  id TEXT PRIMARY KEY,
  owner_user_id TEXT NOT NULL,
  namespace_id  TEXT NOT NULL,
  subject_entity_id TEXT NOT NULL,
  predicate TEXT NOT NULL,               -- canonical（curated 或 resolver 注册的 learned）
  slot_key TEXT NOT NULL,                -- derived internal slot for active uniqueness
  value TEXT,                            -- json 序列化，配合 value_type
  value_type TEXT NOT NULL,
  object_entity_id TEXT,                 -- NULL = property fact; non-NULL = edge fact
  confidence REAL, sensitivity TEXT, status TEXT NOT NULL,   -- active|superseded|deleted
  source_turn_id TEXT, source_item_id TEXT, supersedes_fact_id TEXT,
  valid_from TEXT, valid_to TEXT, created_at TEXT, updated_at TEXT,
  metadata TEXT
);
-- 每个 (namespace, subject, slot_key) 至多一条 active。
-- single-valued predicate: slot_key = predicate
-- multi-valued edge: slot_key = predicate + ":" + object_entity_id 或 predicate + ":" + role
CREATE UNIQUE INDEX ux_facts_one_active
  ON knowledge_facts(namespace_id, subject_entity_id, slot_key)
  WHERE status = 'active';
CREATE INDEX ix_facts_lookup
  ON knowledge_facts(namespace_id, subject_entity_id, predicate, status);

CREATE TABLE knowledge_predicates (
  predicate TEXT NOT NULL,
  tier TEXT NOT NULL,                       -- curated|learned
  owner_user_id TEXT NOT NULL,              -- curated 用全局哨兵 "*"
  namespace_id TEXT NOT NULL,               -- curated 用全局哨兵 "*"
  value_type TEXT NOT NULL,
  default_sensitivity TEXT NOT NULL,
  cardinality TEXT NOT NULL,                -- single|multi
  subject_types TEXT,                       -- JSON array
  object_types TEXT,                        -- JSON array, only for entity_ref
  aliases TEXT,                             -- JSON array; V1 best-effort
  source_turn_id TEXT,
  created_at TEXT,
  updated_at TEXT,
  metadata TEXT,
  PRIMARY KEY (owner_user_id, namespace_id, predicate)
);
CREATE INDEX ix_predicates_scope
  ON knowledge_predicates(owner_user_id, namespace_id, tier);
```

`upsert_fact` 依赖这个 partial unique index：supersede 旧 active + 插新 active 要在**同一
事务**里，靠约束兜底"同一个 slot 至多一条 active"。

`predicate` 是唯一 canonical semantic key；resolver、curated registry、tool `key` 都归一化到
`predicate`。`slot_key` 是 server 派生的内部存储列，只用于 active fact 唯一约束，不暴露给
LLM，也不参与 predicate registry。
因此 V1 不存在第二套 user-visible key：所有语义匹配、registry lookup、normalizer lookup 都按
`predicate` 进行。

数据流：

```text
LLM key -> resolve_predicate -> predicate -> derive_slot_key -> unique constraint
```

`slot_key` 由 predicate spec 决定：

```text
profile.name                 single property -> slot_key = profile.name
address.city                 single property -> slot_key = address.city
preferences.temperature_unit single property -> slot_key = preferences.temperature_unit
work.place                   single edge     -> slot_key = work.place
family.child                 multi edge      -> slot_key = family.child:<object_entity_id>
relationship.person          multi edge      -> slot_key = relationship.person:<object_entity_id>
```

这样既能防止同一个 home place 的 `address.city` 出现多个 active，又允许
`person:p_01 family.child -> person:p_03/person:p_05` 多条 active edge。注意这里不直接把
`object_entity_id` 放进通用 unique key，因为 `work.place` 这类 **single edge** 需要不同
object 之间互相 supersede；是否把 object 纳入唯一槽位由 predicate 的 cardinality 决定。

推导规则：

1. single property / single edge：`slot_key = predicate`。
2. multi edge：`slot_key = predicate + ":" + object_entity_id`。
3. future multi literal：`slot_key = predicate + ":" + stable_value_hash_or_label`。

### 5.7 短期 working-set 层（非 V1）

长期层之上，未来可加一个**有界的会话级 working set**（recency+salience 淘汰，如 ~20
entity），对应大脑的工作记忆 / discourse model。它的职责**不是**会话内指代消解（LLM 的
context 已在做），而是：

1. **扛住 history 压缩**——老 turn 被压掉后，仍保留最近实体的 canonical 绑定。
2. **consolidation staging**——新观察到的 provisional 实体/事实先暂存，确认或稳定后再巩固进长期。
3. **给 resolver 划范围**——先查活跃集，再查长期。

定位是**海马式暂存 / salience 层（易逝 + provisional）**，不是长期层的读缓存：里面大多本
该丢，只有一小部分被 dreaming mode 巩固进长期。**非 V1**：当前 LLM 的 context 就是这个短期
层；等"多实体 + 长对话 + 自学习"齐了再做，和 §15 Phase 5 的 dreaming 配对。

---

## 6. 与 memstore 的整合方式

### 6.1 写入链路

#### V1：显式写入（in-turn）

V1 没有后台抽取链路。写入发生在 turn **内**——agent 判断用户明确表达了耐久事实，就调
`remember_fact` 工具：

```mermaid
flowchart TD
    A["User states a durable fact in-turn"] --> B["agent calls remember_fact(subject, key, value)"]
    B --> C["resolve_predicate / resolve_entity (§7.3)"]
    C --> D["curated normalize / learned register (§7.4)"]
    D --> E["ConfirmationPolicy (§9)"]
    E -->|write| F["KnowledgeStore.upsert_fact"]
    E -->|needs_confirmation| G["ask user → 确认后 upsert"]
```

`MemstoreCompressor` 照常从 transcript 派生自然语言 memory,与此**并行、互不写对方的
typed 字段**(§0 硬规则)。

#### Future（非 V1）：后台抽取

以后可加一条 turn 完成后的**后台抽取**链路(先 shadow、再低风险自动写),复用同一套
resolve + ConfirmationPolicy:

```mermaid
flowchart TD
    A["Chat turn completed"] --> B["Transcript / SourceItem"]
    B --> C["MemstoreCompressor → L2 MemoryItem"]
    B --> D["KnowledgeExtractor → candidate facts"]
    D --> E["resolve + ConfirmationPolicy"]
    E --> F["KnowledgeStore"]
```

### 6.2 读取链路

query-time context assembly 时，memstore 和 knowledge 并列参与：

```mermaid
flowchart TD
    A["User query"] --> B["QuerySketch / Intent hints"]
    B --> C["Memory Retrieval"]
    B --> D["Resolve Allowed Namespaces"]
    D --> E["Knowledge Retrieval"]
    C --> F["ContextAssembler"]
    E --> F
    F --> G["Provider prompt"]
```

注入时建议分成独立 prompt component：

```text
system.knowledge
system.memory.l2
system.reference.snippets
```

不要把 knowledge 混到 memory.l2 里。这样 debug UI、prompt budget 和 retrieval policy 都能分开观察。

多用户情况下，Knowledge Retrieval 必须先解析当前用户允许访问的 namespaces：

```python
allowed_namespaces = [
    "household:default",
    f"personal:{request_user_id}",
]
```

然后所有查询都必须带上 scope：

```python
knowledge.search_facts(
    request_user_id=request_user_id,
    namespace_ids=allowed_namespaces,
    query=user_text,
)
```

不能只靠 query 文本检索全库，否则会产生严重隐私问题。

---

## 7. 写入：两层词表 + resolve-then-register

V1 是**显式写入**：agent 在用户明确表达耐久事实时调用 `remember_fact`。**不做后台
LLM 抽取**（KnowledgeExtractor 后推，见 §7.6）。

核心矛盾：predicate/entity 若由 LLM 自由生成会**漂移**（`preferences.temperature_unit`
vs `temperature_unit` vs `unit_preference`），读取就 miss；但全封闭 allowlist 又杀掉
**自主学习**。解法不是二选一，而是**两层词表 + 一个归一化关口**。

### 7.1 两层词表

| | 谁定义 | 严格度 | 用于 |
|---|---|---|---|
| **Tier 1 curated** | 代码 registry | 强（value_type / sensitivity / 枚举 / normalizer 全钉死） | 高价值通用事实：profile、address、residence、work、family、vehicle、preferences |
| **Tier 2 learned** | agent 运行时创建，落 DB registry | 弱（通用 string、默认 sensitivity、无 normalizer） | 长尾、agent 自学的新事实 |

Tier 1 保证关键字段**零漂移**；Tier 2 给 agent **自主造 key / entity** 的能力。

### 7.2 `remember_fact` 工具（开放 key）

不是 enum，而是开放 `key`，靠服务端 resolver 归一化：

```json
{
  "name": "remember_fact",
  "parameters": {
    "type": "object",
    "properties": {
      "subject": {"type": "string",
	      "description": "who or what this fact is about, e.g. self, dad, mom, son, home, mom work"},
      "key":     {"type": "string",
                  "description": "what is remembered, e.g. profile.name, address.city, work.place, preferences.temperature_unit. Reuse an existing key if one fits."},
      "value":   {"type": "string"},
      "valid_from": {"type": "string", "description": "optional ISO date/month when this fact or relationship started"},
      "valid_to":   {"type": "string", "description": "optional ISO date/month when this fact or relationship ended; omit for current"},
    },
    "required": ["subject", "key", "value"]
  }
}
```

LLM 只给 `(subject, key, value)`；`subject_entity_id` / `object_entity_id` /
`value_type` / `sensitivity` / canonical 形式全部
**服务端确定性补齐**，不由 LLM 生成。工具 description 里把 curated + 高频 learned key
列给 agent，引导它复用而非乱造。

自指事实的约定：

```text
用户说“我 / my / 我的” -> agent 传 subject="self"
server 用 request_user_id 解析 self 到具体 person
```

### 7.3 resolve-then-register（归一化关口）

严格度从"封闭枚举"挪到"单一归一化点"——新概念随便造，但每个概念只此一份 canonical：

```text
LLM 给 (subject_hint, key_phrase, value)
       1. resolve_predicate(key_phrase):
        a. normalize → 小写 + dotted snake_case
        b. 查 curated registry → 命中：用 curated spec 强校验 value（见 7.4）
        c. 查 learned registry（exact / alias）→ 命中：复用
        d. 都没有 → 注册新 canonical learned predicate（记 provenance）
       2. resolve_entity(subject_hint)：爸爸/妈妈/home/公司 → 搜索复用或新建（§8）
       3. 如果 predicate.value_type == entity_ref，也对 value 做 resolve_entity
       4. upsert_fact(canonical_subject, canonical_predicate, value/object, …)
```

learned registry 是一张轻表：

```text
knowledge_predicates
  predicate            # canonical
  tier                 # curated | learned
  owner_user_id        # curated: 全局哨兵(如 "*")；learned: 归属用户
  namespace_id         # curated: 全局；learned: household/personal scope
  value_type           # 默认 string
  default_sensitivity  # learned 由 classify_sensitivity 定，偏保守
  cardinality          # single | multi
  subject_types        # JSON: allowed entity types, e.g. ["person"], ["place"]
  object_types         # JSON: entity_ref 允许指向的类型
  aliases              # 归一化别名
  created_at / source_turn_id
```

**scope 规则**:**curated predicates 全局**(所有用户共享同一套 canonical + normalizer);
**learned predicates 带 `owner_user_id` / `namespace_id`,按用户/命名空间隔离**。resolve 时
先查全局 curated,再查**当前 request user 的** learned——避免未来多用户时,A 造的 learned alias
串到 B 身上。

curated 的在代码里种子化（也可镜像进此表供 resolver 查）。

### 7.4 curated registry + value 归一化

curated predicate 自带 spec，value 也归一化（否则 "摄氏/C/celsius" 又漂）：

```python
@dataclass(frozen=True)
class PredicateSpec:
    predicate: str
    value_type: str                        # 系统定
    sensitivity: str                       # 系统定
    cardinality: str                       # single | multi
    subject_types: tuple[str, ...]         # 允许的 subject entity types
    object_types: tuple[str, ...] | None   # entity_ref 的目标类型
    values: tuple[str, ...] | None         # 枚举（如有）
    normalize: Callable[[str], str | None] # 归一化 / 校验；None = 非法

PREDICATES = {
  "preferences.temperature_unit": PredicateSpec(
      "preferences.temperature_unit", "string", "normal", "single",
      ("person",), None,
      ("celsius", "fahrenheit"), _norm_temp_unit),   # 摄氏/c/celsius→celsius
  "profile.name": PredicateSpec("profile.name", "string", "normal", "single",
      ("person", "organization"), None, None, str.strip),
  "profile.birth_date": PredicateSpec("profile.birth_date", "date", "private", "single",
      ("person",), None, None, _norm_date),
  "profile.timezone": PredicateSpec("profile.timezone", "string", "normal", "single",
      ("person", "place"), None, None, _norm_iana_tz),
  "account.user_id": PredicateSpec("account.user_id", "string", "private", "single",
      ("person",), None, None, str.strip),
  "address.street": PredicateSpec("address.street", "string", "private", "single",
      ("place",), None, None, str.strip),
  "address.city": PredicateSpec("address.city", "string", "private", "single",
      ("place",), None, None, str.strip),
  "address.state": PredicateSpec("address.state", "string", "private", "single",
      ("place",), None, None, str.strip),
  "address.zip": PredicateSpec("address.zip", "string", "private", "single",
      ("place",), None, None, str.strip),
  "place.since": PredicateSpec("place.since", "date", "normal", "single",
      ("place",), None, None, _norm_month_or_date),
  "residence.place": PredicateSpec("residence.place", "entity_ref", "private", "single",
      ("person",), ("place",), None, None),
  "work.organization": PredicateSpec("work.organization", "entity_ref", "normal", "single",
      ("person",), ("organization",), None, None),
  "work.place": PredicateSpec("work.place", "entity_ref", "private", "single",
      ("person",), ("place",), None, None),
  "family.spouse": PredicateSpec("family.spouse", "entity_ref", "normal", "multi",
      ("person",), ("person",), None, None),
  "family.parent": PredicateSpec("family.parent", "entity_ref", "normal", "multi",
      ("person",), ("person",), None, None),
  "family.child": PredicateSpec("family.child", "entity_ref", "normal", "multi",
      ("person",), ("person",), None, None),
  "relationship.person": PredicateSpec("relationship.person", "entity_ref", "normal", "multi",
      ("person",), ("person",), None, None),
}
```

`family.*` 用来表达家庭成员之间的结构化关系；`relationship.person` 的关系类型放在 fact metadata
里，V1 推荐先用少量字符串，例如
`friend`、`colleague`、`neighbor`、`family_friend`。它表达的是"谁认识谁"，不是 agent 使用权限；
agent 使用权限只由 `account.user_id` / session / voice speaker mapping 决定。

服务端处理：

```python
def remember_fact(subject, key, value, *, request_user_id, source_turn_id, source_item_id,
                  valid_from=None, valid_to=None):
    namespace_id = resolve_namespace(request_user_id)       # V1 默认 household:default
    subject_id = resolve_entity(subject, request_user_id, namespace_id)   # 查/写用同一 id
    predicate = resolve_predicate(key, request_user_id)     # 7.3：curated / learned 复用/注册
    spec = PREDICATES.get(predicate)
    object_entity_id = None
    if spec is not None:                          # curated：强路径
        validate_subject_type(subject_id, spec.subject_types)
        if spec.value_type == "entity_ref":
            object_entity_id = resolve_entity(value, request_user_id, namespace_id,
                                              type_hint=spec.object_types)
            canonical = None
        else:
            canonical = spec.normalize(value)
            if canonical is None or (spec.values and canonical not in spec.values):
                return NeedsClarification(predicate, value)   # 不写脏 value
        value, value_type, sensitivity = canonical, spec.value_type, spec.sensitivity
    else:                                         # learned：弱路径
        value_type = "string"
        sensitivity = classify_sensitivity(predicate, value)   # ← 不再默认 normal，见下

    # ConfirmationPolicy（§9）在写入路径内，V1 的安全边界才是真的、不只是文档
    prior = store.get_fact(subject_entity_id=subject_id, predicate=predicate,
                           owner_user_id=request_user_id, namespace_id=namespace_id)
    decision = confirmation_policy(predicate, value, sensitivity, prior=prior)
    if decision == "reject":
        return Rejected(predicate, value)
    if decision == "needs_confirmation":          # private/secret、或覆盖旧值置信不足
        pending_id = pending_store.put(           # session-scoped，见 §9.4
            subject_id=subject_id, predicate=predicate, value=value,
            value_type=value_type, object_entity_id=object_entity_id,
            sensitivity=sensitivity, namespace_id=namespace_id,
            valid_from=valid_from, valid_to=valid_to,
            source_turn_id=source_turn_id, source_item_id=source_item_id,
            request_user_id=request_user_id)
        return PendingConfirmation(pending_id, predicate, value)

    return store.upsert_fact(
        subject_entity_id=subject_id, predicate=predicate,
        value=value, value_type=value_type, object_entity_id=object_entity_id,
        sensitivity=sensitivity, namespace_id=namespace_id,
        valid_from=valid_from, valid_to=valid_to,
        source_turn_id=source_turn_id, source_item_id=source_item_id,
        owner_user_id=request_user_id)
```

两个要点:

- **先 `resolve_entity` 再查/写**:查 prior 和 upsert 都用同一个 `subject_id`,避免
  "妈妈" / "mom" / 某个 generated person id 查写不一致。
- **learned 不默认 `normal`**:`classify_sensitivity(predicate, value)` 是个**确定性分类器**
  ——key/value 命中 phone / email / address / SSN / payment / medical 等模式就设 `private`
  甚至 `secret`,从而进 confirmation。宁可误判偏敏感(多问一次),也不让 `mom_phone` /
  `alice_email` 这类漏成 `normal` 直写。curated 的 sensitivity 由 spec 钉死,不走分类器。

写入判定三态 `write | needs_confirmation | reject` 由 ConfirmationPolicy（§9）给：
`private`/`secret`（住址、电话、邮箱）默认 **needs_confirmation**；覆盖旧 active 且置信不足
也走确认；只有低敏感、明确表达的才 **write** 直写。

### 7.5 Namespace 选择规则（V1）

默认不要把个人偏好过度共享到 household namespace。

1. 家庭共享 facts 写在 `household:default` namespace 下的具体实体上：home place、家庭成员关系、家庭共享地点、家庭 Wi-Fi。
2. 个人 facts 写 `personal:<request_user_id>`：个人偏好、私人联系人、个人联系方式。
3. `preferences.*` 默认个人。真正 household-level default 不写成 household entity fact；V1
   可以先回退到 config/runtime，后续如果需要再加 namespace settings。
4. 读取时按 `personal:<request_user_id> -> household:default -> config/runtime fallback`
   回退。比如天气单位先看当前 request user 的个人偏好，没有再看 config/runtime 默认。

例子：

```text
“以后天气用华氏度。”       -> personal:<request_user_id> / self -> generated person / preferences.temperature_unit
“家里以后天气都用华氏度。” -> V1 先确认是否作为 namespace setting / config fallback；不写 household entity
```

### 7.6 诚实的取舍 + 后续

没法同时白拿"完全开放"和"完美一致"，所以按 **stakes** 切：

- **高价值（curated）**：代码钉死 → 零漂移。
- **长尾（learned）**：resolver 尽力收敛 → 偶尔近义重复 key（`grocery_store` vs
  `favorite_grocery`）。交给**异步 consolidation（dreaming mode，§15 Phase 5）**合并/提级，
  不在写入热路径强求完美。
- **提级**：learned key 用稳了就升成 curated（补 normalizer/枚举），dreaming mode 可主动
  propose。

**后续 phase**（非 V1）：`KnowledgeExtractor` 每轮后台抽取 candidate facts，先 shadow
（只产候选、不写、看误报漏报），再对低敏感高置信自动写、private/secret 走确认。写入仍复用
7.3 的 resolve-then-register 与 §9 的 ConfirmationPolicy。

---

## 8. EntityResolver

EntityResolver 是 §7.3 归一化关口在 **entity 侧**的对应：agent 可运行时**新建 entity**，
但一律先搜索、能复用就复用，避免"我妈/妈妈/mother"分裂成多个 person，也避免
"家/home/我家"分裂成多个 place。

V1 采用确定性优先、语义搜索后置的顺序：

```text
resolve_entity(subject_hint, type_hint, namespace)
  1. scope filter：只在 allowed namespaces 内搜
  2. exact canonical / alias match
  3. tag match
  4. lexical / fuzzy match
  5. description vector search（可 Phase 2；V1 先保留 description 字段）
  6. confident → reuse
     ambiguous → ask clarification
     no match → create new entity
```

V1 内置 starter scope / resolver handles：

```text
household:default namespace
self             # resolver keyword，不落库
home             # resolver handle；按需创建 generated place entity
```

也允许创建新的 `person:*` / `place:*` / `organization:*`：

```text
subject_hint = "self"       -> account.user_id 映射到的 person；没有则创建 generated person
subject_hint = "我"         -> 同 self
subject_hint = "妈妈"       -> alias/relationship 匹配到 generated person；无匹配则创建 generated person
subject_hint = "家"         -> alias/tag 匹配到 generated home place；无匹配则创建 generated place
subject_hint = "妈妈公司"   -> generated organization 或 place（取决于 predicate type）
subject_hint = "Example Store"     -> generated place；若多个候选，问澄清
```

`description` 用于语义召回，`tags` 用于确定性过滤/匹配。例如：

```json
{
  "id": "place:pl_01",
  "description": "The household's home.",
  "tags": ["home", "household", "default_location"]
}
```

V1 可以先不做向量索引，只存 `description` 和 `tags`；Phase 2 再给 description 加 embedding。

---

## 9. ConfirmationPolicy

个人知识库会保存敏感信息，所以不能所有抽取都自动写入。

### 9.1 自动写入

可以自动写入：

1. 低敏感、明确表达的偏好。
2. 用户明确陈述的稳定事实。
3. 用户刚刚确认过的信息。

例子：

```text
以后天气用华氏度。
```

可以写：

```json
self -> person:p_01 preferences.temperature_unit = "fahrenheit"
```

### 9.2 需要确认

建议确认：

1. 住址、电话、邮箱。
2. 付款、账号、证件、医疗相关信息。
3. 覆盖旧事实时置信度不足。
4. 从模糊话语中推断出的事实。

例子：

```text
我明天从 Previous Example City 出发。
```

不应该立刻覆盖 home place 的 `address.*`。它可能只是临时出发地点。

### 9.3 不写入

不要写入：

1. 当前天气、当前时间、当前交通。
2. “用户问过天气” 这类低价值 meta memory。
3. 工具调用过程。
4. assistant 猜测出来但用户没有确认的个人事实。

这和 memstore 写入过滤保持一致。

### 9.4 Pending confirmation 生命周期（V1）

`needs_confirmation` 不能只返回一个提示就丢——要能在下一轮找回来写入。V1 用一个
**session-scoped pending action store**（内存或 workspace 小 JSON 即可，随 session 过期）：

1. `remember_fact` 判定 `needs_confirmation` 时，把**已归一化的完整候选**（`subject_id`、
   canonical `predicate`、`value`、`value_type`、`sensitivity`、provenance、`request_user_id`）
   连同一个 `pending_id` 存进 pending store，agent 向用户复述并询问。
2. 用户下一轮说"是的 / 确认 / 对" → agent 调 `confirm_pending_fact(pending_id)`：从
   pending store 取回候选，直接 `upsert_fact` 写入（**不再重新 resolve/normalize**，避免二次
   漂移），然后移除该 pending。
3. 用户否定 / 改口 / 超时未确认 → 丢弃 pending，不写。

```python
def confirm_pending_fact(pending_id, *, request_user_id) -> Fact | None:
    cand = pending_store.pop(pending_id, request_user_id)   # 找不到/非本人 → None
    if cand is None:
        return None
    return store.upsert_fact(**cand.to_upsert_kwargs())
```

pending 只是**写入意图的暂存**，不是 knowledge fact；它不进 `knowledge_facts`，也不参与检索。

---

## 10. Query-time 注入策略

KnowledgeStore 不应全部常驻 prompt。推荐按 query intent 选择性注入。

### 10.1 常驻少量 profile

可以常驻或高频注入：

```text
Current user preferred temperature unit: Fahrenheit
Home city: Example City, EX
```

取值遵循 §0 的优先级 **`KnowledgeStore > runtime metadata > config`**：优先用 knowledge 的
active fact;没有时回落到 runtime 的设备位置,再回落到 config 的初始 seed / default。config
只作 seed / fallback,不是权威来源。

### 10.2 按需注入

| Query 类型 | 可注入 knowledge |
|---|---|
| 天气 | home place 的地址、当前 request user 对应 person 的单位偏好；个人无值时回退 household 默认 |
| 通勤 | 当前 request user 对应 person 的 `residence.place`、`work.place` |
| 日历 | `place:*` entities、常用 calendar、`profile.timezone` |
| 联系人 | person aliases、relationship、必要时 contact info |
| reminders/shopping | 常用地点、购物清单实体 |

### 10.3 敏感信息默认不注入

例如电话、邮箱、具体住址：

1. 普通聊天不注入。
2. 用户问“给 Example Friend 发邮件”时可以注入 Example Friend 的 email。
3. 用户问“我家地址是什么”时可以注入 home address。
4. Trace / Web UI 显示时需要考虑 redaction。

---

## 11. 与 memory compression 的关系

同一轮对话可以同时产生 memory item 和 knowledge fact。

例子：

```text
User: 我家在 Example City。以后 daily briefing 里天气用华氏度就行。
```

KnowledgeStore：

```json
[
  {"namespace": "household:default", "subject": "place:pl_01", "predicate": "address.city", "value": "Example City"},
  {"namespace": "personal:<request_user_id>", "subject": "self -> person:p_01", "predicate": "preferences.temperature_unit", "value": "fahrenheit"}
]
```

memstore（只写**动机 / 场景**，不重复 typed 值 —— §0 硬规则）：

```text
用户正在配置 daily briefing 的天气偏好（设置了家的位置和单位）。
```

注意 memstore **不**再写"天气用华氏度"这种句子——那是 `preferences.temperature_unit` 的 typed
值,只归 knowledge。两者的分工:

1. KnowledgeStore：结构化、可覆盖的 current view,程序据此取值。
2. Memstore：自然语言的**动机 / 使用场景 / 背景**,帮 agent 理解"为什么有这个偏好",但不承载可读取的字段。

冲突时,KnowledgeStore 的 `active` fact 负责当前事实;memstore 只作背景,不覆盖 typed fact。

---

## 12. 存储实现选择

### 12.1 V1 推荐：SQLite + JSON

用 SQLite。完整 schema 分几张表，但 **V1 只建前三张**，其余 Phase 2+ 再加（见 §0 / §5.6）：

```text
knowledge_entities               # V1
knowledge_facts                  # V1
knowledge_predicates             # V1（learned 词表 registry，§7.3）
knowledge_aliases                # Phase 2+（V1 aliases JSON 足够）
knowledge_fact_events            # Phase 2+（审计；V1 用 supersede 链已够）
knowledge_namespace_memberships  # Phase 2+（多用户访问控制）
```

优点：

1. 不引入额外服务。
2. 和当前 file-based / SQLite 方向兼容。
3. 方便做 exact lookup、status update、source provenance。
4. 未来迁移到独立服务也简单。

`knowledge_namespace_memberships` 未来可用来描述哪些家庭成员可以访问哪些 household /
personal namespaces：

```text
namespace_id
user_id
role          # owner | editor | viewer
created_at
```

V1 可以先只实现 `household:default` 和必要的 `personal:<request_user_id>` namespace；表结构预留
namespace membership，不一定立刻开放 UI。team / project 级 shared namespace 不属于当前产品范围。

### 12.2 不推荐 V1 直接上 Neo4j / RDF

Neo4j、RDFLib 等适合更复杂的知识图谱，但 V1 主要需要：

1. 家庭/个人事实。
2. 可更新 current view。
3. 精确检索。
4. 安全策略。

完整图数据库会增加部署和调试成本，不是当前瓶颈。

---

## 13. API 草案

### 13.1 V1 store 接口

V1 有 entity API，但不做自由文本全库 search；resolver 只在 allowed namespace 内做
exact/alias/tag/lexical 查找。`upsert_fact` 内建 supersede。

**`request_user_id` vs `owner_user_id`**:上层入口(`remember_fact` / provider)统一收
**`request_user_id`**("谁在请求/写"),由它内部计算 `owner_user_id`("事实归属")和
`namespace_id`。V1 默认 `owner = request_user`；共享事实默认 `namespace = household:default`，
个人事实写 `personal:<request_user_id>`。但**接口保留 `request_user_id`**,多用户时才能区分
"A 帮 household 写一条"这种归属 ≠ 请求者的情况——届时
不改 store 层签名。下面 store 方法用 `owner_user_id`(已由上层解析),都走默认。

```python
class KnowledgeStore(Protocol):
    # Entity ---------------------------------------------------------------

    def upsert_entity(self, *, entity_id: str, entity_type: str,
                      canonical_name: str, aliases: list[str] | None = None,
                      description: str = "", tags: list[str] | None = None,
                      owner_user_id: str = DEFAULT_USER,
                      namespace_id: str | None = None,
                      source_turn_id: str | None = None,
                      source_item_id: str | None = None,
                      metadata: dict | None = None) -> Entity: ...

    def get_entity(self, entity_id: str, *,
                   owner_user_id: str = DEFAULT_USER,
                   namespace_id: str | None = None) -> Entity | None: ...

    def search_entities(self, *, query: str,
                        entity_types: list[str] | None = None,
                        tags: list[str] | None = None,
                        owner_user_id: str = DEFAULT_USER,
                        namespace_ids: list[str] | None = None,
                        limit: int = 10) -> list[Entity]: ...

    # Fact ----------------------------------------------------------------

    def upsert_fact(self, *, subject_entity_id: str, predicate: str,
                    value, value_type: str = "string",
                    object_entity_id: str | None = None,
                    sensitivity: str = "normal", confidence: float = 1.0,
                    source_turn_id: str | None = None,
                    source_item_id: str | None = None,
                    valid_from: str | None = None,
                    valid_to: str | None = None,
                    metadata: dict | None = None,
                    owner_user_id: str = DEFAULT_USER,
                    namespace_id: str | None = None) -> Fact: ...
        # 同 (namespace, subject, slot_key) 的旧 active 值不同 → 置 superseded，插新 active

    def get_fact(self, *, subject_entity_id: str, predicate: str,
                 slot_key: str | None = None,
                 object_entity_id: str | None = None,
                 owner_user_id: str = DEFAULT_USER,
                 namespace_id: str | None = None) -> Fact | None: ...
        # single-valued predicate 可只传 predicate；multi-valued predicate 传 slot_key 或 object_entity_id

    def search_facts(self, *, subject_entity_id: str | None = None,
                     predicates: list[str] | None = None,
                     include_sensitive: bool = False, limit: int = 20,
                     owner_user_id: str = DEFAULT_USER,
                     namespace_ids: list[str] | None = None) -> list[Fact]: ...

    def delete_fact(self, fact_id: str, *,
                    owner_user_id: str = DEFAULT_USER) -> None: ...   # 软删 status=deleted

    def history(self, *, subject_entity_id: str, predicate: str,
                slot_key: str | None = None,
                owner_user_id: str = DEFAULT_USER,
                namespace_id: str | None = None) -> list[Fact]: ...  # active+superseded 链
```

**上层入口**(收 `request_user_id`,内部解析 owner/namespace):`remember_fact`(§7.4,做
resolve-then-register + curated 校验 + ConfirmationPolicy,再调 `upsert_entity` /
`upsert_fact`)和 `confirm_pending_fact`(§9.4,确认后写入暂存候选)。`supersede_fact`
不单独暴露，V1 由 `upsert_fact` 内建 supersede。

### 13.2 Context provider

Context assembly 侧可以再包一层：

```python
class KnowledgeContextProvider:
    def get_context(
        self,
        *,
        user_text: str,
        query_sketch: QuerySketch | None,
        runtime_context: RuntimeContext,
        request_user_id: str,
        namespace_ids: list[str],
    ) -> list[KnowledgeContextItem]:
        ...
```

这样底层 store 保持通用，上层 provider 负责 query-time policy。

---

## 14. Trace 与 Debug UI

**V1（显式写入）trace**：记录每次 `remember_fact` 的结果——resolve 到哪个 canonical
predicate、curated 还是 learned、policy 判定、写入/确认/拒绝:

```json
	{
	  "turn_id": "turn-...",
	  "remember_fact": {
	    "raw_key": "temperature unit",
	    "resolved_subject": "person:p_01",
	    "resolved_predicate": "preferences.temperature_unit",
    "tier": "curated",
    "value": "celsius",
    "sensitivity": "normal",
    "policy": "write",                 // write | needs_confirmation | reject
    "result": "upserted",
    "superseded_fact_id": "fact-..."
  },
	  "injected_knowledge": ["person:p_01/preferences.temperature_unit", "place:pl_01/address.city"]
	}
```

**Future（抽取上线后）**：再加 `candidate_facts` / `filtered_facts` 那套 extraction trace。

Web UI 建议独立显示:resolve 结果、policy decision、写入/确认状态、以及注入 prompt 的
active knowledge——避免 knowledge 写入变黑盒。

---

## 15. V1 实施计划

### Phase 0：先做端到端纵切片

先跑通最短可用链路：

```text
request_user_id -> generated person
generated home place
address.city/state/zip
preferences.temperature_unit
weather query -> system.knowledge 注入
```

目标：让“我家在 Example City，以后天气用华氏度”可以被写入，并在下一次天气查询中被使用。

这个阶段只需要最小 curated predicates：

```text
account.user_id
address.city
address.state
address.zip
preferences.temperature_unit
```

contacts / relationships / work place 可以跟在后面，不阻塞第一条可用路径。

### Phase 1：entity + facts substrate

1. 新增 `Entity` / `Fact` dataclass + `PredicateSpec` / curated registry。
2. 新增 SQLite-backed `KnowledgeStore`（`knowledge_entities` + `knowledge_facts` +
   `knowledge_predicates` 三表）。
3. Entity 方法：upsert / get / search（exact/alias/tag/lexical）。
4. Fact 方法：upsert（内建 supersede，靠 `slot_key` partial unique index）/ get / search / delete / history。
5. 暂不自动抽取。
6. 单元测试覆盖 starter household namespace、entity reuse、edge fact、supersede（含 active
   唯一约束）、learned 注册、sensitivity。

> 独立 alias 表、embedding resolver、namespace membership 移到 Phase 2+；V1 aliases/tags
> 先存在 `knowledge_entities` JSON 字段里。

目标：先把可靠存储和查询跑通。

### Phase 2：query-time knowledge context

1. 新增 `KnowledgeContextProvider`。
2. 根据 query sketch / intent 注入少量相关 facts。
3. 在 prompt budget / trace 里显示 `system.knowledge`。
4. 默认不注入 private/secret，除非 query 明确相关。

目标：让 agent 可以使用结构化事实，但不污染所有 prompt。

### Phase 3：KnowledgeExtractor shadow mode

1. 每轮 turn 后运行 extractor。
2. 只产出 candidate facts，不写入 store。
3. Trace 中观察误报、漏报。
4. 建立 predicate allowlist 和 policy rules。

目标：先评估抽取质量。

### Phase 4：低风险自动写入

1. 对明确、低敏感、高置信度事实自动写入。
2. 对 private/secret 事实进入 pending confirmation。
3. 支持用户自然语言纠正：
   - “不是这个”
   - “我搬家了”
   - “删掉这个电话”

目标：开始形成可维护的 household / personal knowledge graph。

### Phase 5：与 memstore / dreaming mode 深度整合

1. Dreaming mode 可以离线清理 entity aliases。
2. 识别冲突 facts 并生成 review proposal。
3. 从 memstore 中发现可结构化的稳定事实，提出迁移建议。
4. 不自动大规模迁移，先 suggest-first。

---

## 16. 风险与边界

### 16.1 错误写入家庭/个人事实

风险：

```text
用户说“明天从 Previous Example City 出发”，系统误写为 home place 的 `address.city = Previous Example City`。
```

缓解：

1. home place 的 `address.*` 这类 facts 需要高置信度。
2. 临时语义如 “明天从...” 不应覆盖 stable fact。
3. 覆盖 old fact 时优先确认。

### 16.2 敏感信息泄露到 prompt

风险：

电话、邮箱、住址进入无关 prompt。

缓解：

1. `sensitivity` 必填。
2. `include_sensitive=False` 默认。
3. Web UI / trace 对 private/secret 可 redaction。

### 16.3 memstore 与 knowledge 冲突

风险：

memstore 里有旧自然语言记忆，knowledge store 里有新 active fact。

缓解：

1. 当前事实以 KnowledgeStore active fact 为准。
2. memstore 作为背景，不作为 overwrite source。
3. context 中标明 source 和更新时间。

### 16.4 多用户数据串漏

风险：

用户 A 的 query 检索到了用户 B 的 personal namespace，或未授权的 household namespace，
导致住址、联系人、偏好泄露。

缓解：

1. 所有 entity/fact 必须带 `owner_user_id` 和 `namespace_id`。
2. 所有 search/upsert API 必须带 `request_user_id`。
3. Query-time retrieval 必须先解析 `allowed_namespaces`。
4. V1 默认只访问 `household:default` 和 `personal:<request_user_id>`；未来如果引入其它
   household namespace，必须显式授权。
5. 测试中必须覆盖 cross-user isolation。

### 16.5 共享 voice 设备的身份不确定

风险：

家里的 voice 硬件可能被爸爸、妈妈、孩子共同使用；如果系统不知道当前说话者是谁，就可能把
个人私有偏好或联系人写到错误的 `personal:<request_user_id>`。

缓解：

1. V1 voice 可以先使用默认 request user，但只自动写 household 共享事实。
2. 写入 personal/private facts 前要求显式确认或显式指定主体。
3. 后续再做 speaker profile / voice account switch，不影响 entity/fact schema。

---

## 17. Open Questions

1. KnowledgeStore 是否应该和 memstore 共用同一个 SQLite 文件，还是独立文件？
   - V1 倾向独立文件，边界更清楚。
2. private/secret facts 是否允许显示在 Web UI trace？
   - V1 倾向默认 redacted，用户可以本地配置打开。
3. 自动写入的第一批 predicate 应该多小？
   - V1 倾向非常小：`profile.*`、`address.*`、`residence.place`、`work.*`、
     `preferences.temperature_unit`、`family.spouse`、`family.parent`、`family.child`、
     `relationship.person`。
4. 是否需要 pending fact review UI？
   - V1 可以先只 trace，不做完整 UI。
5. 家庭成员权限 / voice speaker identity 是否应该在 V1 开放？
   - V1 产品能力先做 `household:default` + 默认 request user；更复杂的家庭成员权限和 speaker
     identity 后推。

---

## 18. 总结

KnowledgeStore 不是 memstore 的替代品，而是 household / personal assistant 需要的另一层长期状态：

```text
Transcript = 原始证据
Memstore = 叙事记忆
KnowledgeStore = 当前结构化事实
```

V1 最重要的不是图数据库能力，而是：

1. typed facts
2. entity-to-entity edge facts
3. provenance
4. supersede
5. sensitivity
6. request user / namespace / subject scope
7. query-time selective injection

先把这些边界做好，nanobot 才能逐步拥有一个可靠、可维护、不会乱污染 prompt 的个人知识引擎。
