# Knowledge Doctor 设计

状态：草案  
日期：2026-07-07  
相关文档：

- `docs/memory/personal-knowledge-store-v1-brief.md`
- `docs/memory/knowledge-store-next-work-plan.md`
- `docs/memory/knowledge-vs-memory-boundary.md`
- `docs/memory/flexible-entity-types-design.md`

## 1. 背景

Knowledge Store 面向真实生活助理后，一次写入很难保证完全正确。

典型过程不是：

```text
用户一次性给出完整信息 -> agent 完美建模 -> 永远正确
```

而是：

```text
先说一半 -> 后面补充 -> 后面纠正 -> 换称呼 -> 发现是另一个 entity -> 需要合并/迁移
```

例如：

```text
第一次：Baby Example 的儿医地址是 123 Example Medical Plaza...
后续：儿医是 Jordan Example, M.D.，电话是 (555) 010-4242
```

第一次系统可能只能创建一个模糊 entity：

```text
place: "Baby Example's pediatrician location"
  address.street = ...
```

但更完整的模型可能是：

```text
person: Jordan Example, M.D.
place: Example Children's Clinic
Baby Example --healthcare.pediatrician--> Jordan Example
Jordan Example --work.place--> Example Children's Clinic
Example Children's Clinic address.street = ...
```

因此需要一个“知识库体检”过程，定期找出可能长歪的结构，先检测、再建议、最后由用户或 agent 确认修复。

## 2. 定位

`Knowledge Doctor` 是一个离线 / 手动触发的诊断器。

V1 只做：

```text
读取 Knowledge Store -> 运行规则检查 -> 输出 issues / suggestions
```

V1 不做：

- 自动修改 DB
- 自动 merge entity
- 自动迁移 sensitive facts
- 替代正常的 `remember_facts` 写入路径
- 做完整 graph reasoning 或 embedding search

一句话：

```text
Knowledge Doctor 是“知识库健康检查”，不是自动大脑重写器。
```

## 3. 目标

1. 找出常见数据质量问题。
2. 给出可解释的修复建议。
3. 为后续 Inspect UI 的“一键修复/确认修复”提供基础。
4. 降低 Knowledge Store 长期漂移风险。
5. 让我们先观察问题分布，再决定哪些修复值得自动化。

## 4. 非目标

- V1 不调用 LLM。
- V1 不做向量搜索。
- V1 不做复杂 schema migration。
- V1 不把 doctor issues 注入 prompt。
- V1 不处理跨用户权限的完整审计。

后续版本可以加入 LLM/embedding 辅助，但第一版先用确定性规则。

## 5. 输出模型

建议统一输出 `DoctorIssue`：

```python
@dataclass
class DoctorIssue:
    issue_id: str
    kind: str
    severity: Literal["info", "warning", "error"]
    title: str
    summary: str
    entity_ids: list[str]
    fact_ids: list[str]
    evidence: dict[str, object]
    suggestions: list[DoctorSuggestion]
```

`DoctorSuggestion`：

```python
@dataclass
class DoctorSuggestion:
    action: str
    confidence: float
    summary: str
    payload: dict[str, object]
```

示例：

```json
{
  "kind": "compound_role_entity",
  "severity": "warning",
  "title": "Entity looks like a role placeholder",
  "summary": "Entity \"Baby Example's pediatrician\" may be a role-specific placeholder rather than a standalone place.",
  "entity_ids": ["place:pl_example_pediatrician"],
  "fact_ids": ["fact:2e8a...", "fact:9d64..."],
  "evidence": {
    "canonical_name": "Baby Example's pediatrician",
    "address_facts": ["address.street", "address.city", "address.zip"],
    "candidate_person_alias": "Baby Example"
  },
  "suggestions": [
    {
      "action": "create_edge",
      "confidence": 0.72,
      "summary": "Create Baby Example --healthcare.pediatrician--> Baby Example's pediatrician.",
      "payload": {
        "subject_hint": "Baby Example",
        "predicate": "healthcare.pediatrician",
        "object_entity_id": "place:pl_example_pediatrician"
      }
    }
  ]
}
```

## 6. V1 检测项

### 6.1 Compound Role Entity

检测形态：

```text
Baby Example's pediatrician
Mom's work
Dad's company
宝宝的儿医
我的公司
```

这些 entity 名字里包含 “某人 + 角色”，可能应该拆成：

```text
person --role edge--> place/person/organization
```

规则：

- entity canonical_name / alias 命中 possessive pattern：
  - English: `X's Y`
  - Chinese: `X 的 Y`
- `X` 能匹配一个 person alias。
- entity 上有 address/contact/work/provider 等 facts。

建议：

- 创建 edge，例如 `healthcare.pediatrician`、`work.place`、`relationship.<role>`。
- 暂不自动迁移 entity type。

### 6.2 Orphan Place / Organization

检测形态：

```text
place 有地址，但没有任何 incoming edge。
organization 有电话/地址，但没有任何关系指向它。
```

可能说明它是一个独立地点，也可能是漏了关系。

规则：

- entity_type in `place | organization`
- 有 address/contact facts
- 没有任何 fact 的 `object_entity_id = entity.id`
- canonical_name 含有 role words：doctor、pediatrician、work、school、clinic、office、company 等

建议：

- 标为 possible orphan。
- 如果名字里含 person alias，建议创建 edge。

### 6.3 Duplicate Entity Candidates

检测形态：

```text
Baby Example
Example Child Fullname
Example Child
Baby Ex
Jordan Example
Jordan Example, M.D.
Dr Jordan Example
```

规则：

- 同 entity_type。
- canonical_name / alias 之间有 exact、case-fold、punctuation-normalized、substring 或 token overlap。
- phone/email/website 等唯一字段相同。

建议：

- `merge_entities(source, target)`。
- 合并 alias。
- target 默认选择 fact 更多、canonical_name 更完整、非 provisional 的 entity。

### 6.4 Missing Predicate Group

检测形态：

用户/agent 查了：

```text
predicates=["address"]
```

但实际存的是：

```text
address.street
address.city
address.state
address.zip
```

这类问题可以通过 trace/tool telemetry 发现，也可以静态检查 learned predicate。

V1 静态规则：

- facts 中存在 `address.*`，但 search tool 没有 predicate group alias。
- learned predicate 形如 `address`、`phone`、`doctor_address`，可能应该映射到 curated predicates。

建议：

- 增加 predicate group alias：`address -> address.street/city/state/zip`。
- 对 learned predicate 建议 canonical migration。

### 6.5 Entity Type Suspicion

检测形态：

```text
entity_type=place, canonical_name="Jordan Example, M.D."
entity_type=person, name contains "Clinic" / "Office"
```

规则：

- person indicators：M.D.、Dr、医生、儿医、人名结构。
- place indicators：office、clinic、hospital，以及明显表示物理地点的 description。
- organization indicators：Inc、LLC、Health、Medical Group、公司。

`address.*` 不再单独作为 place indicator；person/organization 也可能合理拥有 location
capability。

建议：

- 建议未来执行用户确认式 `migrate_entity_type(entity_id, new_type)`，创建新 ID 并迁移图。
- 或建议拆分 person + place。

V1 只报 warning，不自动修改。

### 6.6 Predicate Semantic Anomaly

检测形态示例：

```text
person animal.species = ...
organization profile.birth_date = ...
```

Predicate Registry 不再保存或读取 `subject_types/object_type`，Backend 也不维护
predicate/entity type compatibility matrix。Doctor 因此不能把 nominal type mismatch 当作
确定性 schema error。

规则：

- 根据 predicate description/examples、entity card 和实际 properties/relations 做
  LLM/heuristic anomaly detection。
- 只报告高概率语义误用，并展示完整 evidence。
- severity 默认为 info/advisory，不阻断后续写入。
- address/location 等可被多个 nominal types 合理使用的 capability predicates 不应仅因
  entity type 不同而报告问题。

建议：

- 建议用户确认 predicate 是否选错、entity 是否错型，或是否确实是合理的开放语义用法。
- 确认错型后，未来通过用户确认式 entity migration 修复；V1 不自动 retype 或移动知识。

### 6.7 Sensitive Value In Unsafe Place

检测形态：

- private/secret fact value 被写入 normal sensitivity。
- private value 出现在 memory item。
- private value 出现在 entity description / alias。

V1 可以先只检查 knowledge DB：

- address.street / address.zip / contact.phone / contact.email / profile.birth_date 应为 private。
- token/password/SSN-like value 应为 secret。

建议：

- 更新 sensitivity。
- 后续 redaction job 清理 trace/memory。

### 6.8 Search Text Missing / Stale

这是为未来 vector/hybrid search 做准备。

如果后续增加 `knowledge_search_index`，doctor 应检查：

- entity/fact 更新后 search_text 没更新。
- search_text 缺少 aliases/tags/predicate labels。
- private value 被放进 remote-embedding text。

V1 可以先不实现，只在文档里预留。

### 6.9 Missing Reciprocal / Inverse Edge

有些关系不是孤立 edge，而是存在反向关系约束。LLM 写入时很容易只写一边：

```text
Baby Example 是我的儿子
```

可能只写成：

```text
self --family.child--> Baby Example
```

但缺少：

```text
Baby Example --family.parent--> self
```

这会导致查询不稳定：

```text
我的孩子是谁？     # 能答
Baby Example 的爸爸是谁？ # 可能答不出来
```

V1 需要一个小的 inverse registry：

```text
family.child   inverse -> family.parent
family.parent  inverse -> family.child
family.spouse  inverse -> family.spouse
```

后续可以扩展：

```text
relationship.friend  inverse -> relationship.friend
work.manager         inverse -> work.direct_report
```

但 V1 先只做 family。

检测规则：

```text
subject --predicate--> object
```

如果 `predicate` 有 inverse，则检查是否存在：

```text
object --inverse_predicate--> subject
```

示例：

```json
{
  "kind": "missing_inverse_edge",
  "severity": "warning",
  "title": "Family edge is missing its inverse",
  "summary": "self --family.child--> Baby Example exists, but Baby Example --family.parent--> self is missing.",
  "entity_ids": ["person:self", "person:p_example_child"],
  "fact_ids": ["fact:f_example_child_edge"],
  "suggestions": [
    {
      "action": "create_edge",
      "confidence": 0.95,
      "summary": "Create Baby Example --family.parent--> self.",
      "payload": {
        "subject_entity_id": "person:p_example_child",
        "predicate": "family.parent",
        "object_entity_id": "person:self"
      }
    }
  ]
}
```

注意：不是所有关系都应该强制双向。下面这些可以支持反向查询，但不一定需要存真实 inverse fact：

```text
person --healthcare.pediatrician--> doctor/place
person --work.place--> place
person --residence.place--> place
```

这类反向边可能涉及隐私、权限和多值爆炸。例如 `doctor --patient--> person` 就不一定适合作为默认存储事实。

原则：

```text
只有 inverse registry 明确声明的 predicate 才检查。
写入路径先保持保守。
Doctor 检测 missing inverse。
Inspect UI 让用户确认后补齐。
```

## 7. CLI 设计

建议命令：

```bash
nanobot knowledge doctor
nanobot knowledge doctor --json
nanobot knowledge doctor --kind compound_role_entity
nanobot knowledge doctor --include-info
```

输出示例：

```text
Knowledge Doctor found 3 issues.

[warning] Entity looks like a role placeholder
  Entity: place:pl_example_pediatrician "Baby Example's pediatrician"
  Evidence: has address.street/city/zip; no incoming edge; name contains "Baby Example's"
  Suggestion: create edge Baby Example --healthcare.pediatrician--> place:pl_example_pediatrician

[info] Predicate group alias may be useful
  address.* facts exist, but "address" is not a predicate group alias.
  Suggestion: add address -> address.street/city/state/zip expansion.
```

JSON 输出给 Web UI 使用。

## 8. Web UI / Inspect 集成

V1 Inspect 面板可以增加一个 `Doctor` tab：

```text
Inspect
  Knowledge
  Memory
  Doctor
```

Doctor tab:

- Run Doctor
- issue list
- severity filter
- entity/fact links
- suggestion payload folded JSON

V1 不提供 Apply 按钮。

Phase 2 再加：

- Apply suggestion
- Dismiss issue
- Mark as false positive

## 9. 和修复能力的关系

Doctor V1 只负责检测，不负责修复。

后续修复 API 可以复用 DoctorSuggestion：

```text
DoctorSuggestion(action="merge_entities", payload={...})
DoctorSuggestion(action="create_edge", payload={...})
DoctorSuggestion(action="move_facts", payload={...})
DoctorSuggestion(action="migrate_entity_type", payload={...})
```

执行路径：

```text
Doctor detects issue
User reviews in Inspect UI
User confirms
KnowledgeBackend applies repair
Doctor re-runs and issue disappears
```

这样避免后台 job 自动改坏知识库。

## 10. 和 Learned Edge 的关系

Doctor 可以帮助 learned edge 从“模型随便写”变成“有规则地长出来”。

例子：

```text
Baby Example's pediatrician
```

Doctor 发现它是 compound role entity 后，可以建议：

```text
predicate = healthcare.pediatrician
subject = Baby Example
object = Baby Example's pediatrician
```

这并不要求 curated predicate 预先覆盖所有关系。V1 可以允许 suggestion 里的 learned edge key 命中 prefix allowlist：

```text
healthcare.*
provider.*
service.*
relationship.*
```

但 apply 前需要用户确认。

## 11. 和向量搜索的关系

Doctor 不是 search engine，但它能为 search engine 做体检。

未来如果加 `knowledge_search_index`：

- Doctor 检查哪些 entity/fact 没有 search_text。
- Doctor 检查 search_text 是否过旧。
- Doctor 检查 private value 是否被放进 embedding text。
- Doctor 可以建议给 entity 加 tags/description，提升召回。

这和用户提出的 entity description / predicate description / vector search 方向是互补的。

## 12. 实施计划

### Phase 1：CLI-only deterministic doctor

文件建议：

```text
nanobot/knowledge/doctor.py
nanobot/cli/knowledge.py
tests/test_knowledge_doctor.py
```

实现检测：

1. compound role entity
2. orphan place / organization
3. duplicate entity candidates
4. predicate semantic anomaly（advisory，不读取 type matrix）
5. sensitivity mismatch
6. missing reciprocal / inverse edge

不做自动修复。

### Phase 2：Inspect UI Doctor tab

- `/debug/knowledge/doctor`
- Doctor tab
- 点击 issue 跳转 entity/fact card

### Phase 3：suggestion apply preview

- 只支持低风险操作：
  - create edge
  - add alias
  - update sensitivity
- merge / move facts 继续只生成建议。

### Phase 4：LLM-assisted diagnosis

对于复杂 entity refinement：

```text
Baby Example's pediatrician + Jordan Example, M.D. + Example Children's Clinic
```

可以让 LLM 读 redacted entity/fact graph，生成 candidate repair plan。

但 V1 不做。

## 13. 当前例子

当前 DB：

```text
person:p_example_child "Example Child Fullname" aliases: ["Example Child Fullname", "Baby Example"]

place:pl_example_pediatrician "Baby Example's pediatrician"
  address.street = 123 Example Medical Plaza
  address.city = Example City
  address.zip = 99999
```

缺失：

```text
person:p_example_child --healthcare.pediatrician--> place:pl_example_pediatrician
```

Doctor V1 应报告：

```text
[warning] compound_role_entity
Entity "Baby Example's pediatrician" looks like a role placeholder.
Suggestion: create edge Baby Example --healthcare.pediatrician--> Baby Example's pediatrician.
```

后续当用户提供：

```text
Jordan Example, M.D.
Phone: (555) 010-4242
Website: ...
```

Doctor 可能进一步建议：

```text
Create person "Jordan Example, M.D."
Create/place or organization "Example Children's Clinic"
Move address facts from "Baby Example's pediatrician" to the office place
Create Baby Example --healthcare.pediatrician--> Jordan Example
Create Jordan Example --work.place--> Example Children's Clinic
Archive or merge "Baby Example's pediatrician" placeholder
```

这些属于 Phase 3+，需要确认后执行。
