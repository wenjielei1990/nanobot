# 时间化记忆后端设计 — Review & Open Questions

状态：待讨论  
日期：2026-04-10  
关联文档：[temporal-memory-backend-design.md](./temporal-memory-backend-design.md)

---

## 1. 文档结构小问题

Section 11（读取路径）的子标题编号错误：写成了 `### 10.1` ~ `### 10.4`，应改为 `### 11.1` ~ `### 11.4`。

**回复：** 已修复。

---

## 2. 数据删除 / 隐私层设计

整个系统以 append-only 为核心写入模型，但文档完全没有讨论删除语义。一旦面向真实用户，以下问题不可回避：

1. 用户要求"忘掉我说过的 X"——append-only log 怎么处理？
2. GDPR / 右忘权——是做 soft-delete（tombstone）还是物理删除？
3. 如果做 tombstone，downstream 的 current view、L1/L2 memory、embedding index 都要联动清理。

建议在 Section 10（更新语义）之后加一小节"删除与遗忘语义"，至少明确：

1. tombstone vs 物理删除的选择。
2. 删除事件如何向下游传播（current view refresh、embedding 清理、dreaming reconciliation）。
3. V1 是否可以先用 soft-delete + 查询时过滤来兜底。

**回复：** V1 不实现物理删除。人类大脑的遗忘本质上是抑制与衰减，不是物理擦除；V1 对齐这一模型。遗忘通过 soft retraction（append `fact_kind: retraction`）、confidence decay（Dreaming Mode 降低未激活记忆的 confidence）、current view 抑制（被 retract 的 fact 不参与 current view projection）三种机制实现。底层数据（transcript、fact/event log）保持 append-only。硬删除（物理擦除 + 跨层级联清理）作为 future work，在多用户、GDPR 合规或产品化对外服务需求出现时再引入。已将此决策写入设计文档 Section 10.1。

---

## 3. 并发 / 一致性模型

文档提到 current view 有 provisional 和 reconciled 两阶段，但没有讨论并发写入场景：

1. 同一个 `user_id` 在多个 session 同时活跃时，provisional current view 的更新会互相覆盖吗？
2. Dreaming Mode 正在做 reconciliation 的同时，热路径正在 append 新 facts——读写竞争怎么处理？
3. 如果用 PostgreSQL 作为 backend，是否需要 advisory lock 或 MVCC 级别的隔离保证？

建议在 Section 12（写入路径）或 Section 14（数据模型）中补充一个简短的并发安全说明，即使 V1 只支持单 session，也值得把边界画清楚。

**回复：** V1 的并发风险很低，不需要引入复杂的并发控制机制。当前阶段以本地优先、低并发的 `SQLite + sqlite-vec` 路径为主，具体结论：

1. **多 session 更新 provisional current view**：last-write-wins，以后进来的 memory 为准。Provisional current view 本身就是"尽力而为"的快速投影，偶尔短暂不一致由 Dreaming Mode 的 reconciled view 最终修复。
2. **Dreaming Mode 与热路径不冲突**：两者写入不同区域——热路径在 fact log 尾部 append 当天新 facts 并更新 provisional current view；Dreaming Mode 在历史区域做 validity repair / confidence decay / dedup 并写入 reconciled current view。只要 Dreaming Mode 有一个最小沉淀期（不处理当天刚写入的 facts），两者不会碰到同一行数据。
3. **SQLite / PostgreSQL 并发控制**：
   - 当前 V1：不预设重型并发控制，只要求同一 scope 下同一时间只有一个 Dreaming job 运行。
   - 后续迁移到 PostgreSQL：基本读写安全依赖 MVCC，仍不预设 advisory lock 级别的机制。

---

## 4. Fact Extraction 的质量保障与容错

Section 12.1~12.3 详细描述了 agent-side pre-ingest 的设计，但对提取质量和失败路径讨论不足：

1. 如果 LLM 提取出错误的 `fact_kind` 或 `entity_kind`，append-only log 会积累错误数据。怎么修？全靠 Dreaming Mode 事后修复吗？
2. 提取失败时（LLM 超时、格式不合法），热路径是 swallow error 还是 retry？当前代码里 `memory_coordinator.py` 的 `ingest_turns` 已经是 fire-and-forget + exception swallow。

建议补充：

1. 提取结果是否需要一个 `extraction_status` 字段（`success` / `partial` / `failed`），方便 Dreaming Mode 优先修复 partial/failed 的 turns。
2. 考虑在 fact log 中保留 `raw_input_snapshot`，这样即使首次提取出错，后续仍可重新提取。

**回复：** 两条都采纳，并已补充到设计文档的数据模型中：

1. 增加 `extraction_status`
2. 增加 `raw_input_snapshot`

---

## 5. `valid_from` 的确定性问题

Section 9.1 定义了五个时间字段，设计很好。但有一个实操难题：

当用户不显式提供起始时间时，`valid_from` 怎么填？

例如："我喜欢摇滚乐"——这条偏好的 `valid_from` 应该是什么？是 `mentioned_at`？是 NULL（表示"据我们所知一直如此"）？

如果大量 facts 的 `valid_from` 都是 NULL 或等于 `mentioned_at`，historical-state reconstruction 的精度会大打折扣。建议在 Section 9 中加一条明确的 fallback 规则，例如：

> 当无法从对话中推断 `valid_from` 时，默认设为 `mentioned_at`，并将 `temporal_precision` 标记为 `inferred`。Dreaming Mode 可在后续有更多上下文时尝试回填更准确的值。

**回复：** 采纳 fallback 规则建议。同时为避免时间语义字段膨胀，将时间字段拆为两类：四个核心 column（`mentioned_at`、`occurred_at`、`valid_from`、`valid_to`）作为独立字段用于索引和过滤；其余时间语义（`ingested_at`、`confirmed_at`、`recurrence`、`temporal_precision` 等）放入 `temporal_metadata` JSONB 字段。核心 column 中 `occurred_at` 表达点事件，`valid_from/valid_to` 表达状态区间，两者语义不同不应混用。已更新设计文档 Section 9.1 和 Section 14.2。

---

## 6. 成本模型

这个架构在每个 turn 都要做一次 LLM fact extraction，加上 Dreaming Mode 的 nightly batch——token 成本可能不低。文档完全没有讨论成本预期。

建议在 Section 16（当前阶段建议）中补充一个粗略的成本估算框架：

1. 每轮 fact extraction 大约多少 input/output tokens？
2. 是否可以做基于 heuristic 的预筛选，跳过明显不含有价值 fact 的 turns（纯 tool result、纯代码输出等）？
3. Dreaming Mode nightly job 的预期 token 量级。

当前 `turn_persistence.py` 的 `_build_turn_memory_ingest_entries` 把完整 turn 内容（包括所有 assistant/tool messages）都送入 memory ingest，对于 tool-heavy sessions 这个数据量会很大。

**回复：** 总体方向是控制成本、聚焦核心内容。具体决策：

1. **模型选择**：transcript → fact extraction 使用 nano 或 flash 级别的小模型，不需要大模型。
2. **内容预筛选**：extraction 的输入着重于 user query + final answer，中间输出、tool call output、纯代码输出等应压缩或跳过。
3. **上下文窗口**：extraction 的输入为当前 turn 的 user query + assistant final answer。由于 assistant 回复通常已经将隐含上下文具化，大多数情况下不需要额外的历史轮次。额外回看的历史轮数设为可配参数（默认 0），用于兜底 assistant 回复未充分体现上下文的边缘情况，根据 extraction 质量观测后调优。Future work：如果静态参数无法覆盖足够多的 case，可考虑 dynamic context 模式（extractor 判断信息不足时主动请求更多上下文），但对 V1 来说过重。
4. **Dreaming Mode token 量级**：暂无具体估算，后续实现时再明确。

---

## 7. 从现有代码到目标架构的 Migration Path

文档 Section 18 提到了四个 Phase，但没有说明从当前代码状态到 Phase 1 之间的迁移细节。当前的 `MemoryCoordinator` 和 `TurnPersistencePipeline` 已经有了一套 consolidation + ingest 的管道：

1. 现有的 `ingest_turns` 接口如何演进成文档中的 `add_fact_candidates`？
2. 现有的 `consolidate` 方法与新的 temporal fact log 写入如何共存？
3. 已经积累的 transcript 数据是否需要 backfill 进 fact log？

建议在 Phase 1 之前插一个 Phase 0.5：明确现有接口的演进策略和数据迁移需求。

**回复：** 项目仍在开发阶段，无需考虑版本兼容或数据迁移。现有接口可直接按目标架构重写，不需要 Phase 0.5。

---

## 8. Retrieval Scope 模型的具体化

Section 8 的 `user_id` / `agent_id` / `session_id` 三维 scope 是合理的，但讨论过于抽象。建议补充：

1. **默认 scope 行为**：当 query 没有显式指定 scope 时，默认是 `user_id` 级别还是 `session_id` 级别？
2. **跨 agent 记忆共享**：同一个 user 的不同 agent 之间，fact log 是否共享？current view 是否共享？如果用户在 agent A 说"我喜欢摇滚"，agent B 能看到吗？
3. **Scope 与 Dreaming Mode 的关系**：nightly consolidation 是 per-user 粒度还是 per-agent 粒度？

**回复：**

1. **backend API 不允许空 scope，但 query-time 可以有默认组合**：
   - backend 写入/查询必须至少收到一个 scope 维度
   - current-state memory query 默认查 `user-shared lane`，再叠加当前 `agent-private lane`
   - exact reference query 默认先查当前 `session_id`
2. **跨 agent 共享按 ownership_scope 决定**：
   - `user-owned facts` 跨 agent 共享
   - `agent-owned facts` 不跨 agent 共享
   - `session-owned facts` 不跨 session 共享
3. **Dreaming Mode 粒度分两类**：
   - 用户共享层按 `per-user` consolidate
   - agent 私有层按 `per-(user, agent)` consolidate
   - session 层主要做短期沉淀与归档，不是 nightly 主粒度

---

## 9. Eval 中的 Regression 策略

Section 17 的 Eval 设计很全面，但缺少一个关键点：如何做 regression detection。

当 fact extraction prompt 或 dreaming consolidation 逻辑发生变化时，如何确保不会把之前已经能正确处理的 case 搞坏？建议在 17.5 中加一条：

> 每次变更 extraction / consolidation / retrieval 逻辑时，必须在本地 benchmark 上跑 full regression；CI 中至少跑核心 case 子集。

**回复：** Regression 测试分两层解耦：

1. **Backend regression**（必跑，CI 必含）：直接往 memory backend 塞预构造好的 facts，验证 current view、historical query、supersedes/negates 关系、temporal filter 等。纯确定性，不依赖 LLM，零成本，几秒跑完。先手动构建 20-30 条 golden case（覆盖 current-state、historical-state、state change、event、abstention 五类），用 pytest + YAML golden dataset 驱动。
2. **Extraction regression**（低频，改 prompt 时跑）：给定原始 turns，检查 LLM extraction 输出的 facts 是否符合预期。有 LLM 调用，成本更高、有波动，适合在改了 extraction prompt 后单独运行。

Golden dataset 必须自己手动构造，没有现成 benchmark 覆盖我们的 temporal memory 语义。等数据集积累到 50+ 条、需要实验对比时，再接 LangSmith / Braintrust 等平台。

---

## 10. 其他小建议

| # | 位置 | 建议 |
|---|---|---|
| A | Section 7.2 | `fact_kind` 的枚举值建议给出初始集合，例如 `preference`, `event`, `plan`, `profile_fact`, `state_change` |
| B | Section 10 | `fact_key` 的命名规范建议明确——是自由文本还是受控词表？如果是自由文本，dedupe 会很难做 |
| C | Section 14.2 | 缺少 `embedding` 字段或至少标注 embedding 存在哪里（同表 vs 独立表） |
| D | Section 15/16 | 技术选型已改为 SQLite + sqlite-vec（V1），PostgreSQL + pgvector 作为后续升级路径 |
| E | Section 12.4 | "两阶段 current-view 更新"中提到 reconciled view 由 Dreaming Mode 更新，但没说明如果 Dreaming Mode 还没跑过（系统刚启动），current view 的冷启动来源是什么 |

**回复：**

| # | 回复 |
|---|---|
| A | 已补充初始 `fact_kind` 集合：`preference`、`profile_fact`、`event`、`plan`、`state_change`、`relation`、`retraction`。 |
| B | 已明确 `fact_key` 不应是自由文本，采用受控 `domain.slot[:entity]` 形式，例如 `music.genre_preference:rock`。 |
| C | 已明确 embedding 不内联主表，采用独立 `fact_embeddings` 表 / 索引层。 |
| D | 已与正式设计对齐：V1 为 `SQLite + sqlite-vec`，后续升级路径为 `PostgreSQL + pgvector`。 |
| E | 已补充 cold start 规则：无 reconciled view 时先用 provisional view，再从 fact log 临时现算，最后回退 transcript。 |
