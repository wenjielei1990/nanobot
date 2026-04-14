# 时间化记忆后端设计

状态：草案  
日期：2026-04-07  
主题：时间化记忆后端 / 以 Transcript 为根的 Memory Service  
范围：定义一套适用于 nanobot 的记忆架构。它借鉴 Mem0 的按轮次事实提取模式，但补上时间语义、历史状态检索、transcript grounding，以及更适合当前阶段的存储策略。

## 1. 为什么需要这份设计

最近几轮讨论逐渐收敛到几个关键结论：

1. `Transcript` 应继续作为精确历史的 source of truth。
2. Mem0 的“每轮对话提取 facts”模式很有价值，值得借鉴。
3. Mem0 默认的“当前状态 memory”模式不足以满足 nanobot。
4. nanobot 既要能回答：
   - 现在什么是真的？
   - 上个月 / 去年什么是真的？
5. nanobot 还需要一条清晰的路径，把：
   - 原始对话
   - 低层事实 / 事件
   - 高层记忆整理
   - 稳定长期 profile memory
   串起来。

这份文档的目标，就是保留 Mem0 的优点，同时补上两块对我们最重要的缺口：

1. 时间语义太弱
2. 缺少以 transcript 为根的历史状态检索能力

## 2. 核心结论

推荐方向如下：

1. 保持 `Transcript` 为精确真值层
2. 在每轮完成后提取简单的 `atomic facts / events`
3. 将这些低层事实写入一个 `append-only temporal fact log`
4. 当用户状态变化时，不直接覆盖旧 memory
5. 通过 `Dreaming Mode` / 后台整理生成更高层的 memory view
6. 当前状态问题优先从派生出来的 current view 回答
7. 历史状态问题优先从 fact/event log 的时间窗口回答，必要时再回退到 transcript

一句话概括：

**底层存储带时间语义的事实与事件；上层存储派生出来的 current view 和抽象记忆。**

## 3. 与现有设计文档的关系

这份设计可以看作几份现有文档之间的桥梁：

1. [Memory System Design](./memory-system-design.md)
   - 记忆后端的大方向
2. [Per-Turn Memory Ingest And Consolidation](./per-turn-memory-ingest-and-consolidation-design.md)
   - transcript 保持为 truth；ingest 与 consolidation 分离
3. [Dreaming Mode Design](./dreaming-mode-design.md)
   - 高层记忆提升与清理应在热路径之外完成
4. [Reference Search Policy V1 Design](./reference-search-policy-design.md)
   - transcript / internal reference 仍然是精确证据路径

这份文档聚焦的具体问题是：

**未来的 memory backend 应该如何存储和检索带时间语义的用户状态，而不是把 transcript、episodic memory 和 profile memory 混成一个桶。**

## 4. 我们从 Mem0 借什么

最值得借鉴的是这个模式：

1. 每一轮完成的对话都可以被处理成一小组 `facts`
2. 这些 facts 可以持续写入 memory backend
3. 重型 consolidation 不必发生在热路径上

这个模式很适合 nanobot，因为它能提供：

1. 对对话的持续写入可见性
2. 自然衔接到后台 consolidation
3. 作为结构化检索的良好基础

在 nanobot 里，这条链会变成：

1. 持久化 transcript turn
2. 提取 `atomic facts / events`
3. 将其 append 到 temporal fact log
4. 后续由 `Dreaming Mode` 生成更高层的 memory

## 5. 我们不应该照搬 Mem0 的地方

Mem0 有两项默认设定并不适合 nanobot。

### 5.1 不要把 memory 只理解成 current state

Mem0 最擅长的是：

1. 存“现在大致为真的东西”
2. 随时间更新当前状态

但 nanobot 还必须支持：

1. 现在什么是真的？
2. 过去什么是真的？
3. 什么时候发生了变化？

这要求系统原生支持 historical-state retrieval。

### 5.2 不要把覆盖旧状态当成唯一的持久化方式

如果用户先说：

1. “我喜欢歌手 A”

之后又说：

2. “我现在不怎么喜欢歌手 A 了”

那我们不应该只保留新的 current state。

还应该保留：

1. 旧偏好曾经存在过
2. 它后来发生了变化
3. 变化发生在什么时候
4. 它来自 transcript 的哪一段

这样系统才有能力回答：

1. 我现在喜欢什么音乐？
2. 我去年喜欢什么音乐？
3. 我的口味是什么时候变的？

## 6. 与 OpenViking 的对比

OpenViking 可以作为另一类系统的参考样本。

如果说 Mem0 更像“结构化长期记忆层”，那么 OpenViking 更像“面向 agent 的上下文文件系统 / context database”。

它最有价值的地方，不在于它已经解决了时间化记忆，而在于它提供了另一套思路：

1. 将内容真值层与索引层分离
2. 把上下文组织成可导航的层级结构
3. 用 `L0 / L1 / L2` 做渐进加载
4. 用 `find()` / `search()` 区分轻量检索和重型检索

但它并不是我们要直接复制的目标形态。

### 6.1 值得借鉴的点

1. `truth` 与 `index` 分离
   - OpenViking 把真实内容放在 AGFS / VikingFS，把向量索引只当检索层。
   - 这和我们坚持 `Transcript` 作为 source of truth 的方向是相容的。
2. `L0 / L1 / L2` 渐进加载
   - 先看短摘要，再决定是否下钻细节，这对于 token 控制和 latency 控制很有价值。
3. `find()` / `search()` 双路径
   - 简单问题走轻路径，复杂问题再走带 planning 的重路径。
   - 这和我们的 `preflight + loop` 分工有相似之处。
4. `session -> archive -> memory extraction` 的异步链路
   - 每次 commit 后先归档，再后台做 summary 和 memory extraction。
   - 这与我们的 per-turn ingest + `Dreaming Mode` 非常接近。
5. schema-driven memory
   - 不同 memory type 用不同 schema、不同目录、不同 merge 规则。
   - 这一点对我们的 `L0 / L1` 或 current view 设计很有启发。

### 6.2 不适合直接照搬的点

1. 它没有把 `historical view / current view` 作为系统一等公民
   - OpenViking 更像“文件 + 摘要 + 检索系统”。
   - 它有 session archive，也有 events 目录，但没有我们要的 temporal memory model。
2. 它把复杂 query planning 放进 backend 的 `search()`
   - 这对产品内置检索很方便，但对我们来说边界太重。
   - 我们更希望 planning 信号主要来自 `preflight` 和 `agent loop`，而不是 memory backend 内置 planner。
3. 它的分层摘要存在明显的信息损失风险
   - OpenViking 会把 `L0 / L1 / L2` 都放进向量索引。
   - 但目录的 `L0 / L1` 本来就是摘要，而很多文本文件的 `L2` 默认又采用 `summary_first` 的 embedding 策略。
   - 这意味着检索面经常会被摘要主导，低频但关键的细节容易被漏掉。
4. 它更像“schema 化文件集合”，而不是“时间化记忆基底”
   - 它的 memory 更接近按类型组织的文件视图。
   - 这和我们要的 `append-only temporal fact log + current projection + dreaming reconciliation` 不是一回事。

### 6.3 如果迁移它的优点到 nanobot，应当怎么改

1. 保留 `truth / index` 分离
   - 但 truth 层不直接照搬 AGFS 风格的统一 context filesystem。
   - 对我们来说，更合适的是：
     - `TranscriptStore` 作为 exact truth
     - `Temporal Fact / Event Log` 作为 append-only memory substrate
     - `Current View` 作为派生视图
2. 保留 `L0 / L1 / L2`
   - 但应把它们降级成“加载优化层”和“检索优化层”，而不是唯一检索面。
3. 收回 query planning 的控制权
   - `preflight` 负责 lightweight semantic sketching
   - `loop` 负责更强的 structured retrieval intent
   - backend 主要负责执行，而不是替 agent 做高层规划
4. 不要让摘要 embedding 主导一切
   - `L0 / L1` 可以继续用摘要
   - `L2` 更适合保留 chunk-level 原文 embedding 或更高保真的文本片段
   - exact / temporal query 仍应优先走 transcript 和结构化时间过滤
5. 把它的异步整理思想接到 `Dreaming Mode`
   - 白天做轻量 ingest
   - 夜间做 dedupe、validity repair、promotion、current view reconciliation

一句话概括：

**OpenViking 最值得借的是“truth/index 分离、渐进加载、异步整理”；最不该照搬的是“backend 内置 planner”和“过度依赖摘要 embedding”。**

## 7. 存储语义

这套设计有意把下面几层分开：

1. `Transcript`
   - 精确真值层
2. `Fact / Event Log`
   - append-only、带时间语义、结构化、由 transcript 派生
3. `Recent Episodic Layer`
   - 位于 active context 与长期 current view 之间的近期情景层
4. `Current Views`
   - 派生出的“当前状态”视图
5. `Abstract Memory Layers`
   - 更高层、更压缩的长期记忆

### 7.1 Transcript

`Transcript` 继续承担：

1. 精确历史的 source of truth
2. 精确证据的最终回退路径
3. 用于验证原话、具体事件、具体参数与 provenance

Semantic memory 不应取代 transcript。

### 7.2 时间化 Fact / Event Log

这是这份设计里最重要的新层。

每轮完成后，可以产出零条或多条记录，例如：

1. 明确表达的偏好
2. 明确表达的计划
3. 活动、访问、见面等事件
4. 偏好或状态的变化
5. 稳定 profile facts

这些记录应采用 append-only 写法。

它们不是最终的 profile memory。

它们是后续派生 profile memory 与 episodic memory 的原始时间化基底。

#### 7.2.1 初始 `fact_kind` 集合

V1 不应把 `fact_kind` 做成完全开放的自由文本。

建议先收成一个小而稳定的初始集合：

1. `preference`
2. `profile_fact`
3. `event`
4. `plan`
5. `state_change`
6. `relation`
7. `retraction`

后续可以扩展，但 retrieval、current view projection、Dreaming consolidation 都应优先基于这组受控枚举工作。

#### 7.2.2 `fact_key` 的命名规则

`fact_key` 也不应是完全自由文本。

更稳的做法是：

1. 使用受控 domain/slot
2. 必要时拼接规范化实体
3. 保持 ASCII、稳定、可比较

推荐格式：

1. `domain.slot`
2. `domain.slot:entity`

例如：

1. `music.genre_preference:rock`
2. `food.allergy:nuts`
3. `profile.job_title`
4. `travel.recent_destination:tokyo`

这样做的好处是：

1. current view projection 更容易聚合
2. dedupe / supersede 更容易做
3. historical reconstruction 时可以沿稳定 key 回放状态变化

### 7.3 Recent Episodic Layer

除了 `Transcript` 和 `Fact / Event Log`，系统还需要一层语义上的 `recent episodic`。

它位于：

1. 当前 prompt / active working context 之下
2. 长期 `current view` 与更高层 memory 之上

它最适合承接这些信息：

1. 最近几轮里高价值但尚未完全 consolidation 的事件
2. 最近确认过的 referent 与对象
3. 最近一段时间内的状态变化与临时趋势
4. 当前 session 中刚从 prompt 挪出的、但仍有较高再访问概率的信息

这层存在的原因是：

1. `prompt` 容量很小，不能无限保留最近上下文
2. 直接扫 transcript 太重
3. 直接查长期 `current view` 又太粗，容易漏掉刚发生但尚未沉淀的内容

所以更合理的策略是：

**从 active context 挪出去，不等于丢掉；优先降级到 `recent episodic`。**

在 query-time，这一层最适合回答：

1. “最近我们主要在忙什么？”
2. “前几天我提到过哪个餐厅？”
3. “最近我的口味有什么变化？”
4. “我们最近讨论到哪了？”

V1 不必把它做成一个独立的大型 backend。

更推荐先做成一个轻量的“虚拟层 / retrieval profile”，主要由以下内容组成：

1. 最近窗口内的 fact/event log
2. 最近的 transcript anchors
3. 尚未被 Dreaming fully reconcile 的 recent deltas
4. 当前 session 中仍然活跃的 unresolved entities / active tasks

也就是说：

1. 语义上需要 `recent episodic`
2. 实现上 V1 可以先依附于 transcript 与 temporal fact log

### 7.4 Current Views

系统可以在 fact/event log 之上派生一些当前视图，例如：

1. 当前音乐偏好
2. 当前工作背景
3. 当前经常去的餐厅或习惯

这些是 view，不是 truth。

它们可以被重新计算，也可以被修复。

更准确的理解应该是：它们与 historical view 是同一套 memory substrate 上的两种查询视角：

1. `historical view`
   - 所有历史事实、事件与变化过程
2. `current view`
   - 系统当前对“现在什么是真的”的最佳投影

所以不要把它理解成“历史之上的更高级第二层”。

更合适的理解是：

1. 一个 historical view
2. 一个 current-state view
3. 二者都来自同一个以 transcript 为根的 temporal memory substrate

### 7.5 更高层的 Memory

只有当证据足够稳定时，系统才应把内容向上晋升为更长期的 memory。

长期语义层仍可保留：

1. `L0`
   - 核心身份 / 核心协作风格
2. `L1`
   - 稳定履历 / biography / 长期稳定事实
3. `L2`
   - 中期主题与重复模式

时间化 fact/event log 位于这些层之下，作为 temporal base。

## 8. Retrieval Scope 模型

这里建议复用我们从 Mem0 中喜欢的 scope 概念：

1. `user_id`
2. `agent_id`
3. `session_id`

这三个维度应贯穿：

1. 每轮 fact ingest
2. memory retrieval
3. internal reference retrieval
4. dreaming / consolidation job

它们的职责分别是：

1. `user_id`
   - 长期用户作用域
2. `agent_id`
   - agent 专属通道 / persona 通道
3. `session_id`
   - 当前线程 / 当前任务 / 近期交互边界

这样可以更清楚地区分：

1. 当前 session 上下文
2. 跨 session 的用户记忆
3. agent 专属记忆

### 8.1 Scope 不是单一层级，而是三条 lane

更准确地说，`scope` 不只是三个 ID，而是三条检索与写入 lane：

1. `user-shared lane`
   - 由 `user_id` 标识
   - 存用户共享的长期事实与 current view
2. `agent-private lane`
   - 由 `(user_id, agent_id)` 或 `agent_id` 标识
   - 存该 agent 对该用户的私有工作记忆、agent-specific preference、tooling style
3. `session-private lane`
   - 由 `session_id` 标识
   - 存当前线程/任务的短期上下文、临时任务状态、未晋升的近期 episodic 信息

因此，底层 fact/event 不只要带 `user_id / agent_id / session_id`，还应带一个显式的：

1. `ownership_scope`
   - `user`
   - `agent`
   - `session`

这能避免后面把“存在哪个 scope 下”和“它本来属于谁”混在一起。

### 8.2 默认 scope 行为

这里要区分两件事：

1. backend API 是否允许空 scope
2. query-time 默认检索组合是什么

这两者不是同一个问题。

对 backend API 来说：

1. **不允许空 scope**
2. `MemoryBackend` 的写入与查询都必须至少收到一个 scope 维度

对 query-time 来说，runtime 应提供默认组合：

1. **current-state memory query**
   - 默认查 `user-shared lane`
   - 再叠加当前 `agent-private lane`
   - 如有必要，再叠加当前 `session-private lane` 的 recent deltas
2. **historical-state memory query**
   - 默认查 `user-shared historical lane`
   - 必要时叠加当前 `agent-private historical lane`
3. **exact reference query**
   - 默认先查当前 `session_id`
   - 再按策略扩展到同一 `user_id` 的历史 transcript/reference

也就是说：

**backend 不接受“无 scope”的请求；但 runtime 可以有明确的默认 scope 组合。**

### 8.3 跨 agent 记忆共享

推荐明确做成：

1. `user-owned facts`
   - 跨 agent 共享
2. `agent-owned facts`
   - 不跨 agent 共享
3. `session-owned facts`
   - 不跨 session 共享

例如：

1. 用户在 agent A 说“我喜欢摇滚乐”
   - 这是 `user-owned fact`
   - agent B 应可见
2. agent A 针对该用户形成的工具使用偏好或工作套路
   - 这是 `agent-owned fact`
   - agent B 默认不可见

所以：

1. `fact log` 可以物理上放在同一套表里
2. 但 query-time 是否可见，应由 `ownership_scope + scope filters` 决定

### 8.4 Scope 与 Dreaming Mode 的关系

`Dreaming Mode` 也不应只有单一粒度。

推荐拆成两类 consolidation：

1. `per-user shared consolidation`
   - 用于更新用户共享的长期事实、shared current view、L1/L2 shared memory
2. `per-(user, agent) private consolidation`
   - 用于更新 agent 私有层的 current view 和更高层 memory

`session-private lane` 则不应成为 nightly consolidation 的主粒度。

它更适合：

1. 会话收尾归档
2. 近期 episodic summarization
3. 短期状态清理

一句话说：

**用户共享层按 `per-user` consolidate，agent 私有层按 `per-(user, agent)` consolidate，session 层主要负责短期沉淀与归档。**

## 9. 时间模型

这是 nanobot 应该明显超越 Mem0 的地方。

不能只依赖 `created_at / updated_at`。

我们需要显式的 temporal semantics。

### 9.1 推荐的时间字段

时间字段分为两类：核心 column 和扩展 metadata。

#### 核心 column（独立字段，需要索引）

以下四个字段是查询热路径上需要高效过滤的，必须作为独立 column 存储：

1. `mentioned_at`
   - 用户在对话中提到它的时间
   - 几乎所有查询都需要按此排序或过滤
2. `occurred_at`
   - 底层事件发生的时间
   - 适合表达点事件，例如一次聚餐、一次见面
   - 事件类查询的核心过滤条件
3. `valid_from`
   - 这条状态开始有效的时间
   - 适合表达持续状态，例如一段时间的偏好、一段工作经历
   - 历史状态查询的核心过滤条件
4. `valid_to`
   - 这条状态停止有效的时间
   - 当前状态查询的核心过滤条件（`WHERE valid_to IS NULL`）

`occurred_at` 与 `valid_from/valid_to` 表达的是两种不同的时间语义，不应混用：

1. `occurred_at` 是**点事件**——某件事发生在某个时刻
2. `valid_from/valid_to` 是**状态区间**——某个状态在一段时间内为真

不同 `fact_kind` 自然侧重不同的字段：

1. `event` 类型（吃饭、见面、出行）
   - 主要用 `occurred_at`
   - `valid_from/valid_to` 通常为 NULL
2. `preference` / `state` 类型（喜欢摇滚、在某公司工作）
   - 主要用 `valid_from/valid_to`
   - `occurred_at` 通常为 NULL
3. 混合场景（"昨天开始不喜欢摇滚了"）
   - `occurred_at` = 昨天（变化发生的时刻）
   - 旧偏好补上 `valid_to` = 昨天

这些字段彼此不能混用。

例如：

1. “昨天我和 John 吃了晚饭”
   - `occurred_at` 是昨天
   - `mentioned_at` 是今天
2. “我以前喜欢歌手 A，现在不喜欢了”
   - 旧偏好最终应被补上 `valid_to`
   - 新状态应有新的有效区间

#### 扩展 metadata（JSONB，不需要独立 column）

`ingested_at` 以及未来可能出现的其他时间语义放进 `temporal_metadata` JSONB 字段：

1. `ingested_at` — 可用数据库 `created_at` 默认值替代
2. `confirmed_at` — 用户后来再次确认了这条事实
3. `last_accessed_at` — 上次被检索命中的时间
4. `promoted_at` — 被 Dreaming Mode 晋升到 L1/L2 的时间
5. `recurrence` — 周期性事实，例如"每周一去健身房"
6. `duration` — 持续时长，例如"学了三个月吉他"
7. `temporal_precision` — 标记时间来源的精度（`exact` / `inferred` / `unknown`）

这样做的好处是：

1. 核心表 schema 长期稳定，不需要频繁 migration
2. 新增时间语义只需往 JSONB 里加 key
3. PostgreSQL 的 JSONB 支持 GIN 索引，仍然可查询
4. 不同 `fact_kind` 可以有不同的时间字段组合

当某个 JSONB 字段频繁出现在 WHERE 条件中时，再将其提升为独立 column。

#### `valid_from` 的 fallback 规则

当无法从对话中推断 `valid_from` 时，默认设为 `mentioned_at`，并在 `temporal_metadata` 中将 `temporal_precision` 标记为 `inferred`。Dreaming Mode 可在后续有更多上下文时尝试回填更准确的值。

### 9.2 相对时间的处理

像下面这些相对时间表达：

1. `today`
2. `yesterday`
3. `last week`
4. `last month`
5. `last year`
6. `previous`

不应该只由 backend 处理，也不应该只交给 LLM 随机理解。

推荐拆分如下：

1. `preflight / loop`
   - 从自然语言中抽取时间意图
   - 例如 `time_scope = last_month`
2. `time normalization layer`
   - 结合当前日期与时区，将其归一化成绝对时间窗口
3. `backend`
   - 执行真正的 temporal filter

这样既能保持 backend 的确定性，又能把自然语言理解放在上游完成。

## 10. 更新语义

这套系统不应以“覆盖旧 memory”为主要写入模型。

更推荐：

1. append 新的 fact/event 行
2. 可选地记录行与行之间的语义关系
3. 再从这些行中派生 current views

有用的关系字段包括：

1. `supersedes_fact_id`
2. `negates_fact_id`
3. `fact_key`
   - 例如 `music_preference`、`job_title`、`restaurant_visit`
4. `confidence`
5. `source_ref`
   - 指回 transcript snippet 或 turn id

这样系统可以在不删除旧证据的前提下回答：

1. current-state query
2. historical-state query
3. change-over-time query

### 10.1 删除与遗忘语义

V1 不实现物理删除（hard delete）。

遗忘通过以下机制实现，与人类记忆的"抑制与衰减"模型对齐：

1. `soft retraction`
   - 用户要求"不再提起 X"时，append 一条 `fact_kind: retraction` 记录
   - `negates_fact_id` 指向被抑制的原始 fact
   - current view 中不再可见
2. `confidence decay`
   - Dreaming Mode 在 consolidation 时降低长期未被激活、低价值记忆的 confidence
   - 低 confidence 的记忆自然从 retrieval 结果中下沉
3. `current view 抑制`
   - 被 retract 的 fact 不参与 current view 的 projection
   - retrieval 按 confidence / validity 排序，被抑制的内容不会主动浮现

底层数据（transcript、fact/event log）保持 append-only，不做物理擦除。

这一设计选择的理由是：

1. 人类大脑的遗忘本质上是抑制与衰减，不是物理擦除
2. 保留底层数据使系统在需要时仍可回溯历史
3. 当前阶段为单用户个人助手，合规性压力较低

硬删除（物理擦除 + 跨层级联清理）作为 future work，在以下条件出现时再引入：

1. 多用户场景
2. GDPR 等数据合规要求
3. 产品化对外服务

## 11. 读取路径

### 11.1 精确证据型问题

对于这类问题：

1. “我上个月和谁吃过饭？”
2. “我们昨天跑了什么命令？”
3. “我们提到的那个文件路径是什么？”

优先走：

1. `Transcript`
2. `Internal Reference`

temporal fact/event log 可以辅助缩小范围，但 transcript 仍然是证据路径。

这里还需要区分两个层次：

1. `first-search layer`
   - query-time 第一跳先去哪里找候选答案
2. `final evidence layer`
   - 当需要原话、参数、精确对象、精确时间时，最终回到哪里确认

长期更合理的原则是：

**`Transcript` 是 truth layer，但不一定总是 first-search layer。**

对于很多“发生过什么”“最近聊过什么”“某段时间做过什么”这类问题，
更高效的第一跳通常应当是：

1. 底层 `fact / event log`
2. `recent episodic` 视图
3. 其他结构化的底层 memory substrate

然后只在需要 quote、原话、参数或精确证据时，再回到 transcript 做最终 grounding。

所以更推荐的长期读取策略是：

1. 先查底层 memory substrate
2. 再在需要时回 transcript 验证

也就是说，比较稳的 query-time 路径应当是：

1. `memory-first`
   - 先查 `current view`、`recent episodic`、`fact / event log`
2. `transcript-on-miss`
   - 如果 memory 没命中，但 query 明显仍在问过去的内部经历或事实
3. `transcript-for-verification`
   - 如果 memory 命中了，但用户要求更硬的精确证据
   - 例如原话、具体时间、具体对象、参数、路径

因此，transcript 更适合作为：

1. `miss fallback`
2. `verification fallback`

而不是所有内部 query 的默认第一跳。

不过在 V1 阶段，考虑到现有实现已经有 transcript search，而底层 memory-first query path 还未完全建好，
可以接受一个过渡方案：

1. 暂时保留有限的 transcript search
2. 把它作为 exact reference 的过渡实现
3. 后续逐步迁移到 `memory-first, transcript-for-verification`

一句话总结：

**短期：transcript search 继续顶上。**  
**长期：query-time 应优先搜底层 memory，transcript 负责最终 grounding 与纠偏。**

### 11.2 近期情景型问题

对于这类问题：

1. “最近我们主要在忙什么？”
2. “前几天我提到过哪个餐厅？”
3. “最近我的口味有什么变化？”

优先走：

1. `recent episodic` 视图或 retrieval profile
2. 最近窗口内的 fact/event log
3. 最近 transcript anchors

必要时再回退：

1. `current view`
2. 更底层 transcript

这类问题的关键不是“现在什么是真的”，也不是“某条 exact 证据是什么”，而是：

1. 最近发生了什么
2. 最近哪些对象仍然活跃
3. 最近哪些变化尚未完全沉淀

这类问题尤其不适合把 transcript 当作默认第一跳。

更自然的顺序应该是：

1. 先从 `recent episodic` 和底层 fact/event log 找候选事件
2. 只在需要精确细节时，再回到 transcript anchors

如果 recent episodic / fact-event log 没命中，但 query 仍明显是近期内部回忆问题，
则可以把 transcript 作为第二跳 fallback，而不是第一跳默认入口。

因此，近期情景型 retrieval 的长期方向也应是：

**memory-first, transcript-assisted**

### 11.3 当前状态型问题

对于这类问题：

1. “我现在喜欢什么音乐？”
2. “我当前的工作重心是什么？”

优先走：

1. 派生出来的 current view
2. 当前仍然有效的最新 facts
3. 必要时回退 transcript

排序时通常应更看重：

1. validity
2. confidence
3. recency

而不是仅仅看写入时间。

### 11.4 历史状态型问题

对于这类问题：

1. “我去年喜欢什么音乐？”
2. “我们上个月去过哪些餐厅？”

优先走：

1. 在 fact/event log 上做时间过滤
2. 必要时做 historical snapshot reconstruction
3. 需要精确证据时再回 transcript

这正是 temporal fields 与 append-only 存储最重要的价值所在。

### 11.5 Query-time 的 view 选择

在 query-time，系统不应总是优先看 `current view`。

应优先选择与问题语义形态匹配的 view：

1. 现状问题
   - 优先 `current view`
2. 近期情景问题
   - 优先 `recent episodic`
3. 显式带时间范围的问题
   - 优先 `historical view`
4. 变化过程问题
   - 优先 `historical view`

例如：

1. “我喜欢什么音乐？”
   - `current view`
2. “最近我们主要在忙什么？”
   - `recent episodic`
3. “我去年喜欢什么音乐？”
   - `historical view`
4. “我的口味是什么时候变的？”
   - `historical view`

所以更精确的规则是：

**query-time 应优先选择与问题匹配的 view；只有在“现状问题”里，`current view` 才是默认入口；近期问题应优先走 `recent episodic`。**

## 12. 写入路径

推荐写入流程：

1. 先把 completed turn 写入 transcript
2. 再做轻量 fact/event extraction
3. 将提取结果 append 到 temporal fact log
4. 可选地为部分记录做 embedding，以支持语义检索
5. 在 `Dreaming Mode` 里做后台 consolidation
6. 产出更高层的 memory view 与 promotion

这样可以保持热路径较轻，同时保留丰富的下游检索能力。

### 12.1 Agent 侧 pre-ingest 与上下文补全

每轮 turn 里的用户表述，往往并不是自足的。

例如：

1. 前几轮在讨论摇滚乐
2. 当前轮用户说：“我确实在过去一段时间很喜欢听。”

如果只把当前这句裸消息送进 memory backend，那么：

1. “听什么”这个主体是不完整的
2. backend 很可能无法稳定恢复 referent
3. 最终写入的 memory 会变得模糊甚至错误

因此，写入 memory 之前，agent 侧应做一层很薄的 pre-ingest 处理。

这一层适合负责：

1. referent resolution
2. 上下文补全
3. 时间补全
4. 将隐含事实改写成更明确的 fact candidates

例如：

1. 原话：`我确实在过去一段时间很喜欢听`
2. 补全后 candidate：`用户最近一段时间很喜欢听摇滚乐`

这里的关键原则是：

**memory backend 不应负责会话级语义补全；这一步更适合由 agent memory coordinator 完成。**

原因是：

1. 这类补全依赖当前会话上下文
2. 可能依赖前几轮 referent、tool result、当前工作记忆
3. backend 更适合负责存储、冲突处理、时间视图和 consolidation

### 12.2 送入 memory backend 的推荐输入形态

对我们的系统来说，raw transcript 与 memory ingest 不应是同一个接口语义。

更推荐的方式是：

1. raw turn 全量进入 transcript truth layer
2. memory ingest 只接收经过筛选的 memory candidates

这些 candidates 最好至少带：

1. `content`
2. `normalized_value`
3. `entity_kind`
4. `time_scope`
5. `confidence`
6. `source_turn_refs`
7. `source_ref`
8. `inference_note`

也就是说，memory backend 最好接收的是：

**带 provenance 的明确 fact/event candidates**

而不是：

1. 裸消息协议
2. 未补全上下文的 user utterance
3. 大量未筛选的 tool noise

### 12.3 Agent-side pre-ingest 与 backend-side inference 的边界

如果 agent 侧已经做了 pre-ingest 和 fact candidate 生成，那么 backend 再做一遍类似 `infer=True` 的消息级抽取，就会产生明显冲突。

典型问题包括：

1. 重复抽取
2. 改写漂移
3. 事实粒度不一致
4. agent 已补全的 referent 又被 backend 重新误解
5. 同一条事实被写成两个不同版本

因此，推荐明确区分两种 ingestion mode：

1. `add_messages(...)`
   - 用于早期原型、fallback 路径、或极简集成
   - backend 可以自行做 `infer=True`
2. `add_fact_candidates(...)`
   - 用于正式生产路径
   - agent 已完成上下文补全与浅层语义提取
   - backend 不应再重复做消息级 inference

更短的原则是：

**一旦采用 agent-side pre-ingest，backend 就应尽量只做 storage、conflict resolution、temporal views 和 consolidation，而不再重复做同类语义抽取。**

### 12.4 两阶段 current-view 更新

`Current view` 不应该只在一个地方更新。

更稳的设计是维护两阶段：

1. `provisional current view`
   - 每轮完成后更新
   - 便宜、增量式
   - 可用规则或小模型
   - 强调 read-after-write 新鲜度
2. `reconciled current view`
   - 由 `Dreaming Mode` 更新
   - 可用更大的模型或更谨慎的流程
   - 强调冲突修复、validity 修复与全局一致性

这样兼顾了两件事：

1. 系统可以快速响应用户刚刚说出的新信息
2. 夜间 / 后台流程可以修复热路径里不够完美的更新
3. current-state memory 始终只是 projection，而不是唯一 truth

这也意味着更实用的运行形态可能是：

1. `historical fact/event log`
   - append-only 的底层源
2. `base current snapshot`
   - 慢一些，但更可靠的 reconciled view
3. `recent deltas`
   - 尚未完全 reconcile 的快速增量更新

那么 query-time 的 current-state retrieval 可以组合使用：

1. `base current snapshot`
2. 加上 recent deltas
3. 再辅以 transcript fallback

这比“每轮都重写整份 current-state memory”更合理。

同样地，超出 active context 预算、但短期内仍有较高再访问价值的信息，也不应直接丢弃，而应优先降级到 `recent episodic` 层。

#### 冷启动规则

当系统刚启动、`Dreaming Mode` 还没有产出过 `reconciled current view` 时，默认走以下顺序：

1. 若已有 `provisional current view`
   - 直接使用
2. 若没有 provisional view
   - 从 fact/event log 按 `valid_to is null` 或当前仍有效的记录临时现算一个 current projection
3. 若连 fact/event log 也还没有
   - 回退到 transcript/reference

也就是说：

**Dreaming 负责让 current view 更稳定、更便宜；但 current view 不应依赖 Dreaming 才能第一次工作。**

### 12.5 并发与一致性边界

V1 假设的是本地优先、低并发环境，不引入重型并发控制。

当前阶段的原则是：

1. `provisional current view`
   - last-write-wins
2. 热路径写入
   - 只 append 到 fact/event log 尾部
3. `Dreaming Mode`
   - 只处理经过最小沉淀期的历史区间
4. 后台 job
   - 同一 scope 下同一时间只允许一个 Dreaming job 运行

如果后续迁移到 PostgreSQL：

1. 基本读写安全依赖 MVCC
2. V1 不预设 advisory lock 等更重机制

## 13. Dreaming Mode 的角色

`Dreaming Mode` 是执行重型 memory maintenance 的合适位置，这些工作不应该放在热路径。

推荐职责包括：

1. 去重低层 fact candidates
2. 检测重复模式
3. 给过时 facts 补 `valid_to`
4. 构建 current-state views
5. 将稳定模式晋升到 `L1`
6. 生成保守的 `L0` proposal
7. 衰减或清理低价值噪声

这样底层可以保持丰富且 append-only，而上层保持精选且稳定。

一个很重要的推论是：

**maintenance-time 必须看 historical view，而不能只看 current view。**

换句话说，`Dreaming Mode` 应该读取：

1. 最近一段时间的 historical facts/events
2. 已存在的长周期 memory
3. current projection 作为可选输入

然后决定如何：

1. consolidate
2. repair
3. promote
4. refresh reconciled current view

## 14. 建议的数据模型

### 14.1 Transcript truth layer

现有 transcript 存储继续作为 source of truth。

### 14.2 Fact/event log 表

建议字段：

1. `id`
2. `user_id`
3. `agent_id`
4. `session_id`
5. `ownership_scope` — `user` / `agent` / `session`
6. `fact_kind`
7. `fact_key`
8. `entity_kind`
9. `content`
10. `normalized_value`
11. `mentioned_at` — 核心时间 column
12. `occurred_at` — 核心时间 column（点事件）
13. `valid_from` — 核心时间 column（状态区间起点）
14. `valid_to` — 核心时间 column（状态区间终点）
15. `temporal_metadata` — JSONB，承载 `ingested_at`、`confirmed_at`、`recurrence`、`temporal_precision` 等扩展时间语义
16. `confidence`
17. `source_turn_id`
18. `source_ref`
19. `supersedes_fact_id`
20. `negates_fact_id`
21. `extraction_status` — `success` / `partial` / `failed`，便于 Dreaming Mode 优先修复
22. `raw_input_snapshot` — 原始输入快照，支持失败后重新提取
23. `metadata` — JSONB，非时间类扩展字段

#### Embedding 的存储位置

embedding 不建议直接内联在 `fact/event log` 主表里。

更稳的做法是使用一张独立表或独立索引层，例如：

1. `fact_embeddings`
   - `fact_id`
   - `embedding`
   - `embedding_model`
   - `chunk_kind`
   - `updated_at`

这样做的好处是：

1. 主表保持紧凑，结构化查询更稳定
2. 更容易重建 embedding
3. 更容易在 `sqlite-vec` 与 `pgvector` 之间切换

V1 在 SQLite 路径下可以将它实现为：

1. SQLite 主表 + `sqlite-vec` 索引表

后续迁移到 PostgreSQL 时，可映射为：

1. Postgres 主表 + `pgvector` embedding 表

### 14.3 Current-state view

一开始可以实现成：

1. SQL view
2. materialized view
3. 后台维护表

它应表达：

1. 每个稳定 key 当前最可信的状态
2. 已根据 confidence 与 validity 过滤过的结果

### 14.4 更高层 memory 表

对于 `L1/L2` 风格的 memory，建议字段包括：

1. `memory_id`
2. `memory_level`
3. `summary`
4. `supporting_fact_ids`
5. `supporting_transcript_refs`
6. `confidence`
7. `valid_from`
8. `valid_to`
9. `is_current`

## 15. 技术选型

这里我倾向于明确一点。

我们这套 memory 设计里最难的问题并不是 ANN vector search。

真正难的是：

1. transcript-grounded truth
2. temporal filtering
3. current-state vs historical-state retrieval
4. append-only fact storage
5. structured metadata 与 scope filtering

因此，system of record 应优先选择强关系型数据库。

### 15.1 方案 A：SQLite + sqlite-vec（当前选择）

优点：

1. 非常简单的本地优先方案，零运维
2. 很适合 transcript truth 与 append-only logs
3. sqlite-vec 通过 `pip install sqlite-vec` 即可安装，提供基本的向量存储和相似度搜索
4. 适合单用户开发阶段，开发循环最快
5. pytest 直接用，不需要任何外部服务

缺点：

1. 作为独立 backend service 的路径较弱
2. 并发读写扩展能力有限
3. sqlite-vec 功能不如 pgvector 成熟（索引策略较少）
4. JSON 函数不如 PostgreSQL JSONB 强

结论：

1. **当前阶段的首选方案**
2. 快速开发优先，最小依赖，本地即可完整运行
3. 通过 `MemoryBackend` 接口隔离，后续切换到 PostgreSQL 时 backend 以上的代码不需要变动

### 15.2 方案 B：PostgreSQL + pgvector

优点：

1. 一套系统同时处理：
   - 关系数据
   - 时间窗口
   - JSON metadata
   - 全文检索
   - 向量相似度
2. 很自然地适配：
   - append-only fact/event logs
   - current-state views
   - temporal filters
   - scope filters
3. 比过早拆 truth store 与 vector store 更容易保证一致性
4. 更容易作为独立 backend service 暴露出去

缺点：

1. 比 SQLite 更重
2. 对本地优先开发者来说运维复杂度更高
3. 在很大规模下，不如专用向量数据库专业

结论：

1. 推荐作为后续升级路径的默认选择
2. 适合以下需求出现时切换：
   - 需要作为独立 memory backend service 部署
   - fact 量级增长到需要更强的向量索引（HNSW）
   - 需要多用户并发支持

### 15.3 方案 C：PostgreSQL + 专用向量数据库（例如 Qdrant）

优点：

1. 在大规模场景下，职责分离更彻底
2. 专用向量检索特性更强
3. 如果未来 semantic retrieval 成为主瓶颈，升级路径更自然

缺点：

1. 两套系统而不是一套
2. 一致性与 backfill 复杂度更高
3. 当前阶段大概率用不上这么重的组合

结论：

1. 对当前阶段来说偏早
2. 更适合作为后续升级路径，而不是现在直接上

## 16. 当前阶段的具体建议

当前阶段推荐的技术栈：

1. `SQLite`
   - 作为 canonical memory backend store
2. `sqlite-vec`
   - 作为第一版 vector search layer（`pip install sqlite-vec`）
3. transcript truth 与 derived memory tables 保持分离
4. exact transcript/reference retrieval 继续作为单独路径存在
5. `MemoryBackend` 接口隔离存储实现，为后续切换到 PostgreSQL + pgvector 预留路径

为什么它最适合现在：

1. 快速开发优先，零运维，本地即可完整运行
2. 结构化时间查询（temporal filter、current/historical view）是核心需求，SQLite 完全胜任
3. 语义检索通过 sqlite-vec 支持，V1 的 fact 量级下性能足够
4. 不需要为当前阶段引入 PostgreSQL 的部署和运维成本

升级路径：

1. 当 fact 量级增长到 sqlite-vec 性能不足时 → 切换到 PostgreSQL + pgvector
2. 当需要作为独立 service 部署时 → 切换到 PostgreSQL
3. 当需要多用户并发时 → 切换到 PostgreSQL
4. 切换时只需要实现新的 `MemoryBackend`，上层代码不变

## 17. Memory Eval 设计

如果我们要把这套 memory system 做成一个可独立演进的 backend 或 library，那么 evaluation 不是附属品，而应该是主设计的一部分。

原因很简单：

1. 这不是一个普通的 RAG 系统
2. 它既有写入路径，也有读取路径
3. 它既要处理 current view，也要处理 historical view
4. 它还要处理时间语义、状态变化、冲突修复和 abstention

因此，单纯看最终问答准确率是不够的。

### 17.1 需要评测的四个层面

#### A. 写入路径 correctness

这一层回答的问题是：

1. transcript 是否被正确抽取成 fact/event
2. fact 的 `fact_kind`、`fact_key`、`entity_kind`、`time_scope` 是否正确
3. `supersedes`、`negates`、`valid_to` 是否被正确设置
4. current view 的轻量更新是否正确
5. provenance / lineage 是否可回溯

建议指标：

1. fact extraction precision / recall
2. field-level accuracy
3. update semantics accuracy
4. provenance completeness

#### B. 检索路径 correctness

这一层回答的问题是：

1. 现状查询是否优先命中 current view
2. 历史查询是否优先命中 historical view
3. exact query 是否能回到 transcript/reference
4. 带时间窗口的 query 是否能正确过滤

建议指标：

1. `hit@k`
2. `MRR`
3. exact evidence recall
4. temporal filter accuracy
5. current-vs-historical routing accuracy

#### C. 变化与时间语义 correctness

这是我们和很多现有 memory 系统差异最大的部分。

需要重点测试：

1. “我现在喜欢什么” 与 “我去年喜欢什么” 是否能同时成立
2. “什么时候开始不喜欢” 这类变化查询是否能回答
3. relative time 是否能被正确解释
4. 冲突信息出现后，系统是否保留历史同时更新现状

建议指标：

1. temporal QA accuracy
2. state reconstruction accuracy
3. change-detection accuracy
4. abstention accuracy

#### D. 端到端与系统指标

最终还是要看真实 agent 使用效果。

建议指标：

1. answer accuracy
2. judge score
3. p50 / p95 retrieval latency
4. token cost
5. ingest latency
6. storage growth

### 17.2 推荐的数据集结构

我更推荐我们自己构建一个专门面向 memory system 的 benchmark，而不是只依赖通用 RAG benchmark。

至少应包含四类 case：

1. `ingest/update cases`
   - 给定一段 transcript
   - 检查写入后的 fact log、current view、lineage 是否符合预期
2. `current-state queries`
   - 例如：我现在喜欢什么音乐？
3. `historical queries`
   - 例如：我去年喜欢什么音乐？
   - 例如：上个月我们去过哪些餐厅？
4. `change queries`
   - 例如：我是什么时候开始不喜欢那个歌手的？
   - 例如：我后来为什么改主意了？

每条 case 最好同时带：

1. 输入 transcript / turns
2. gold fact rows
3. gold current-state rows
4. gold historical answer
5. gold provenance refs

### 17.3 可以借鉴的外部 benchmark

外部 benchmark 适合作为回归基线，但不能替代我们自己的数据。

比较值得借的是：

1. `LoCoMo`
   - 更适合长对话记忆问答
2. `LongMemEval`
   - 更适合多 session、时间推理、知识更新、abstention

此外，Mem0 自己的 evaluation 也有参考价值，但要注意它更偏 end-to-end QA：

1. [evaluation/README.md](/Users/wenjielei/Projects/claw/memory_system/mem0/evaluation/README.md)
2. [evaluation/evals.py](/Users/wenjielei/Projects/claw/memory_system/mem0/evaluation/evals.py)
3. [evaluation/prompts.py](/Users/wenjielei/Projects/claw/memory_system/mem0/evaluation/prompts.py)
4. [evaluation/src/memzero/search.py](/Users/wenjielei/Projects/claw/memory_system/mem0/evaluation/src/memzero/search.py)

它主要测：

1. BLEU
2. F1
3. LLM judge
4. latency
5. token consumption

这套可以借，但还不够覆盖我们的时间化 memory 设计。

### 17.4 推荐使用的 eval framework

这里我不建议寻找“一个包打天下的 memory eval framework”。

更合理的组合是：

1. 一个通用 eval orchestration framework
2. 一个 retrieval-focused metric framework
3. 我们自己的 memory benchmark

具体建议：

1. `LangSmith` 或 `Braintrust`
   - 用于实验管理、数据集管理、回归对比、trace 观察
2. `DeepEval`
   - 用于本地和 CI 里的单测式评测
3. `Ragas` 或 `TruLens`
   - 用于 retrieval / RAG 子指标
4. `OpenAI Evals`
   - 适合做更开放的数据集驱动评测 harness

### 17.5 对我们当前阶段最实际的建议

当前阶段不需要一开始就接入很重的平台。

更现实的路线是：

1. 先在 repo 内维护一份小型 benchmark
   - 50 到 100 条高质量 case
2. 先覆盖最关键的五类问题：
   - current-state
   - historical-state
   - temporal-range
   - contradiction / supersede
   - abstention
3. 先写一个本地 runner
   - 直接比较：
     - fact log 输出
     - current view 输出
     - retrieved evidence
     - final answer
4. 等 backend 和 agent loop 稳定后
   - 再接 LangSmith / Braintrust 这类实验平台

一句话总结：

**我们的 memory eval 应该同时覆盖写入、检索、时间、变化和最终问答；不能只看最终答案对不对。**

## 18. 建议的落地顺序

### Phase 0

保持现有 transcript path 不动。

### Phase 1

先在 `SQLite + sqlite-vec` 上搭出最小 memory backend schema：

1. transcript refs
2. temporal fact/event log
3. current-state view
4. 面向部分 fact rows 的基础语义检索

### Phase 2

加入 per-turn fact extraction：

1. 每轮完成后做轻量 fact/event extraction
2. append-only 写入
3. 不使用 overwrite 语义

### Phase 3

接入 `Dreaming Mode`：

1. dedupe
2. conflict linking
3. validity repair
4. promotion into `L1/L2`

### Phase 4

如果未来真的需要，再考虑：

1. 切换到 PostgreSQL + pgvector 作为 memory backend
2. 如有需要，引入专用向量数据库
3. 把重型 semantic retrieval 迁移过去
4. 继续保留 PostgreSQL 作为 truth + temporal state store

## 19. 一句话总结

nanobot 需要的 memory backend 不是“在 Mem0 上小修小补”。

它应该是：

**以 transcript 为根、在 fact/event 层 append-only、原生支持时间语义、同时理解 current view 与 historical view，并通过 Dreaming Mode 向上晋升，而不是原地覆盖旧状态。**
