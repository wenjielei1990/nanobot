# Reference Search Policy V1 设计

状态：草稿  
日期：2026-04-07  
目的：为 nanobot 建立一套更清楚的 query-time evidence policy，让系统在需要精确依据时，不再只靠抽象记忆或模型印象回答。

## 1. 核心结论

query-time 不应该只分成“记忆”或“搜索引擎”两类。

更稳的抽象是三层：

1. `Abstract Memory`
   - 用来帮助理解问题
   - 可以有损
   - 不负责精确证明
2. `Internal Reference`
   - 用来回答内部精确事实
   - 例如过去发生过的事件、原话、参数、路径、对象、时间
   - 主要来自 `transcript / workspace`
3. `External Reference`
   - 用来回答外部精确事实
   - 例如最新状态、价格、版本、出处、公告
   - 未来可来自 `web / external docs`

V1 的重点不是做强检索，而是先建立一条清楚的纪律：

**抽象记忆负责理解；精确问题应尽量回到 reference。**

### 1.1 顶层设计意图

这份设计文档背后的顶层意图可以概括成一句话：

**preflight 保持轻量，负责语义拆解和基础 grounding；agent loop 保持灵活，负责更深入的语义理解和自适应检索。**

更具体地说：

1. `preflight`
   - 先做一个轻量的语义草图
   - 判断 query 落在哪个象限，或跨哪几个象限
   - 尽量识别少量高价值实体和明显 referent
   - 只做 cheap、保守、低延迟的 memory / reference retrieval
   - 给第一次 LLM call 提供一层基础背景和 grounding
2. `agent loop`
   - 在更完整的上下文里做更深入的语义理解
   - 决定是否继续搜索
   - 决定搜索 `memory`、`internal reference` 还是 `external reference`
   - 可以产生更细化、更丰富的搜索 query
   - 负责复杂 mixed case、长尾 case 和 iterative refinement

这条分工的核心收益是：

1. preflight 不会因为过重的语义解析或检索而引入太多 latency
2. 高频问题仍然能在第一次 LLM 调用前得到基础 grounding
3. 复杂问题不会被 preflight 的浅规则卡死
4. 检索能力既能被系统层使用，也能被模型在 loop 中进一步发挥

因此，后续所有实现都应尽量围绕这个原则展开：

**preflight = lightweight semantic sketching + cheap grounding**  
**loop = deep semantic understanding + adaptive retrieval**

如果借用快慢思维的类比，这里还可以再说得更精确一点：

1. `preflight`
   - 更像一个 ACC-style 的轻量监控器
   - 它不负责把问题答完
   - 它负责判断当前问题是否存在高复杂度、高冲突、高风险或高证据要求
2. `loop`
   - 更像真正被唤醒后的慢思维执行层
   - 负责 deeper retrieval、tool use、multi-step reasoning 和动态升级

因此，这里的核心不是“小模型先答，大模型兜底”，而是：

**先用便宜的监控器判断值不值得唤醒慢思维；必要时可以直接慢启动。**

---

## 2. 通用语义模型

### 2.1 两个核心维度

建议先用两个维度描述一个 query：

1. `scope`
   - `internal`
   - `external`
2. `evidence_mode`
   - `abstract`
   - `exact`

这样会形成四个基础象限：

1. `internal + abstract`
   - 用户偏好、长期习惯、项目背景、稳定约定
2. `internal + exact`
   - 过去发生过的具体事件、原话、命令、参数、时间、对象
3. `external + abstract`
   - 一般知识、概念解释、背景说明
4. `external + exact`
   - 需要核对的公共事实

`mixed` 不是第五个象限，而是一个跨象限执行计划。

例如：

1. “我上次提到的那家餐厅现在几点关门？”
   - 先做 `internal + exact`
   - 再做 `external + exact`
2. “结合我的口味推荐今晚吃什么？”
   - 可能同时用到 `internal + abstract` 和 `external + abstract`

### 2.2 `internal / external` 更像检索通道

`internal / external` 不应被理解成知识本体上的二元分类。

更准确地说：

1. `internal / external`
   - 更像“这次从哪里取”
   - 也就是 retrieval route
2. `private / workspace / world`
   - 更像“这个知识本来属于谁”
   - 也就是 knowledge provenance

因此，建议把下面两个维度分开：

1. `knowledge_provenance`
   - `private`
   - `workspace`
   - `world`
2. `storage_channel`
   - `memory`
   - `transcript`
   - `workspace`
   - `web`

### 2.3 `Cached World Knowledge`

有些知识原本属于外部世界，但如果之前已经被问过、查过、写进 transcript 或 memory，它在 query-time 也可能先从内部命中。

例如：

1. 用户之前问过“什么是瑞利散射”
2. 系统已经把这段解释写进 transcript 或 memory
3. 下次再问类似问题时，可以先从内部命中

这类内容可以称为：

1. `cached world knowledge`
   - provenance 仍然是 `world`
   - 但当前 channel 可能是 `memory / transcript / workspace`

它的策略通常是：

1. 如果问题只是概念解释、背景说明、低 freshness 要求
   - 可以直接复用内部缓存知识
2. 如果问题要求最新、出处、精确值、正式引用
   - 内部命中更适合作为候选答案或查询提示
   - 仍应继续做 external verification

一句话：

**world knowledge 可以被 internal store 缓存，但 provenance 仍然是 `world`。**

### 2.4 `Retrieval Scope`

除了 provenance 和 channel，query-time 还需要一个独立的维度：

1. `retrieval_scope`
   - 决定这次检索“可以看见哪些记忆和 reference”
   - 它更像访问边界和过滤边界
   - 不等于 `knowledge_provenance`
   - 也不等于 `storage_channel`

这里很值得借鉴 Mem0 的思路：

1. `user_id`
   - 用户级、长期 scope
   - 适合长期 profile、跨 session 的 memory
2. `agent_id`
   - agent 级 scope
   - 适合多 agent 协作时区分不同 agent 的记忆、风格和工作上下文
3. `session_id`
   - session 级 scope
   - 适合限定某次会话、某次任务、某个 thread 的近期上下文

这三个维度是正交叠加的，而不是互斥选择。

也就是说，一次检索通常不是只带一个 scope，而是同时带一组 scope filters，例如：

1. `user_id = U`
2. `agent_id = A`
3. `session_id = S`

然后由具体 source 决定：

1. 哪些 source 强依赖 `session_id`
   - 例如 transcript、近期 episodic memory
2. 哪些 source 更适合只看 `user_id`
   - 例如长期 profile memory
3. 哪些 source 需要 `user_id + agent_id`
   - 例如 agent-specific memory lane

这个维度之所以重要，是因为下面这些问题其实都不完全是 provenance 问题，而是 scope 问题：

1. “这次检索应该只看当前会话，还是看整个用户历史？”
2. “多个 agent 共用一个用户时，哪些 memory 是共享的，哪些是 agent 私有的？”
3. “同样是 internal reference，应该回查当前 session transcript，还是跨 session 的 memory store？”

因此，文档里后续提到的 `memory retrieval` 和 `reference retrieval`，都建议共享同一套 scope 模型。

对 nanobot 来说，一个很自然的约定是：

1. 对外语义上统一叫：
   - `user_id`
   - `agent_id`
   - `session_id`
2. 在具体实现里：
   - 当前已有的 `session_key` 可以映射到 `session_id`
   - 如果某些后端更习惯 `run_id`，也可以在适配层做映射

一句话：

**`scope` 决定“在哪个边界内找”；`provenance` 决定“这条知识本来属于谁”；`channel` 决定“这次从哪里取”。**

---

## 3. Routing 模型

每次 query-time，runtime 至少要回答四个问题：

1. 这个问题主要在问 `internal`、`external`，还是 `mixed`？
2. 这个问题需要 `abstract` 还是 `exact` 依据？
3. 这次 requirement 是 `none`、`soft` 还是 `hard`？
4. 这次更适合走哪条 route？

### 3.1 requirement

V1 保留三档 requirement：

1. `none`
   - 不需要 reference
   - 主要依赖 recent history + abstract memory
2. `soft`
   - 有 reference 更好
   - 没查到也可以继续答，但要降低置信
3. `hard`
   - reference 是必须条件
   - 查不到时不能像知道一样直接答

### 3.2 route_kind

建议先把 routing 收成四类：

1. `internal-only`
   - 问题属于 `internal`
   - 先用 abstract memory 帮助理解，再查 `transcript / workspace`
2. `model-first`
   - 问题属于 `external + abstract`
   - 且是稳定、低风险、无需出处的一般知识
3. `external-first`
   - 问题属于 `external + exact`
   - 或带明显 freshness / citation / exactness requirement
4. `hybrid`
   - 问题同时依赖 `internal` 和 `external`
   - 通常先内部解指，再外部查证

### 3.3 `model-first` 的判断

这里不应问“模型到底知不知道”，而应问：

**这个 query 是否适合先让模型直接回答，而不是先查 reference。**

更适合 `model-first` 的典型特征：

1. `external`
2. `abstract`
3. `stable`
4. `low-proof-demand`
5. `low-risk`

例如：

1. “解释瑞利散射”
2. “TCP 和 UDP 的主要区别是什么？”
3. “什么是幂律分布？”

下面这些信号会取消 `model-first`：

1. 时间敏感
   - 今天、最新、当前、最近
2. 精确值
   - 日期、价格、版本号、路径、参数名、commit id
3. 出处要求
   - 原文、出处、链接、引用、哪篇论文
4. 内部上下文
   - 我们上次、这个项目里、你刚才说过
5. 高风险
   - 医疗、法律、金融、危险操作、不可逆写入
6. 冷门或新对象
   - 很新的产品、近期论文、内部代号、专有系统

### 3.4 几类常见问题

1. `private internal fact`
   - 例如“我上个月和谁一起吃饭？”
   - 只查 internal channel
2. `cached world knowledge`
   - 例如“我们之前聊过的瑞利散射解释”
   - 可以先查 internal channel，再视需要外部验证
3. `live external fact`
   - 例如“现在几点关门？”“最新版本是多少？”
   - 通常需要 external channel
4. `hybrid`
   - 例如“我上次提到的那家餐厅现在几点关门？”
   - 先 `internal + exact`
   - 再 `external + exact`

---

## 4. V1 的边界

V1 只做最小闭环：

1. 在 query-time 判断当前问题需要哪类依据
2. 在 preflight 阶段做轻量的 semantic sketching
3. 在需要时回查少量 `Abstract Memory` 和 `Internal Reference`
4. 把 `Abstract Memory` 和 `Reference` 分层注入 prompt
5. 当 `hard` reference 缺失时，禁止模型高置信硬答

V1 先支持的 source：

1. `transcript`
2. `workspace`

V1 暂时不做：

1. `web reference` 的 preflight 深搜
2. `external docs corpus`
3. `vector retrieval`
4. `multi-source reranking`
5. `复杂 retrieval agent`

一句话：

**V1 先把 preflight 的轻量语义路由和 Internal Reference 立住；External Reference 先定义 routing 语义，真正的深搜主要留给 loop/tool path。**

---

## 5. Preflight 与 Agent Loop 的关系

### 5.1 不要二选一

这里有两种自然做法：

1. 在 preflight 里 hard-code 一部分 retrieval
2. 把 retrieval 做成 tools，让模型在 loop 中按需调用

这两种方向不应该被理解成互斥方案。

更稳的设计是：

**共享 retrieval 能力层，但分开控制层。**

并且这层分工应明确服从文档开头的顶层设计意图：

1. `preflight`
   - 负责轻量 semantic sketching 和 cheap grounding
2. `agent loop`
   - 负责 deep semantic understanding 和 adaptive retrieval

### 5.2 推荐分层

建议把系统分成两层：

1. `retrieval substrate`
   - 真正执行搜索的统一能力层
   - 包括：
     - `abstract memory retrieval`
     - `internal reference retrieval`
     - `external reference retrieval`
2. `control plane`
   - 决定何时调用这些能力
   - 至少包含：
     - `preflight controller`
     - `in-loop tool caller`

### 5.3 各自职责

`preflight` 更适合负责：

1. 轻量 semantic sketching
2. 系统级、保守、低成本的 retrieval
3. cheap grounding
4. hard requirement guard
5. 在第一次 LLM 调用前准备必要的内部证据
6. 轻量判断 query 落在哪个象限，以及是否需要先做 internal resolution

`agent loop` 更适合负责：

1. 更深的 internal search
2. 外部 web / docs 搜索
3. mixed query 的二次拆解
4. 基于中间结果继续 refine
5. 用户显式要求“再查一下”“找出处”“继续验证”时的 tool path

一句话：

1. `preflight` 是下限保障
2. `tool routing` 是上限扩展

也可以把这条线再压缩成一句更工程化的话：

**preflight 负责“先把方向定对”，loop 负责“把问题做深做完”。**

### 5.4 共享能力层的好处

这样设计的好处是：

1. 避免维护两套漂移的搜索系统
2. preflight 和 tool search 共享同一套结果结构
3. mixed query 可以先吃 preflight 的结果，再由模型继续 refine
4. 后续新增 source 时，不必在两边重复接入
5. trace / eval 更容易统一观察 retrieval 质量
6. preflight 可以保持很轻，不会过早吞掉太多 latency budget

### 5.5 需要避免的问题

如果 preflight 和 loop 共用同一套 retrieval substrate，需要特别注意：

1. 重复搜索
2. 策略绕过
3. 结果不一致
4. 上下文膨胀
5. 可观测性变差

建议至少加：

1. turn-level retrieval cache
2. origin tagging
   - `retrieval_origin = preflight | tool`
3. shared result schema
4. policy gate
5. budgeting and dedupe

### 5.6 为什么这和 Dual-Thinking Mode 是一套控制面

`Reference Search Policy` 和 [Dual-Thinking Mode Design](../dual-thinking-mode-design.md) 不是互相替代的方案，而是两个正交维度：

1. `Reference Search Policy`
   - 回答“这轮需要什么证据”
2. `Dual-Thinking Mode`
   - 回答“这轮该用多强的推理资源”

两者共享同一层 query-time control：

1. 风险高不高
2. 证据要求强不强
3. 是否需要最新信息
4. 当前依据够不够
5. 问题是否模糊
6. 任务跨度大不大

因此更高层的原则是：

**先判定证据需求，再判定推理模式。**

### 5.7 ACC 式监控器与预测误差升级

如果借用认知科学里的快慢思维类比，`preflight + loop` 更适合被理解成：

1. `ACC-style monitor`
   - 负责监控冲突、复杂度、证据缺口和风险
2. `System 1`
   - 负责低成本、低延迟、无需深检索的直达路径
3. `System 2`
   - 负责需要 retrieval、tool use、历史重建和多步推理的慢路径

这里最重要的一点是：

**快思维 / 慢思维 不应被等同成“小模型 / 大模型”。**

它们更像两种运行模式：

1. `fast path`
   - 低 retrieval、低 tool use、低 reasoning budget
2. `slow path`
   - 高 retrieval、允许 external verification、允许多步推理

V1 更推荐：

1. 先做轻量 routing
2. 再决定：
   - `direct-fast`
   - `fast-then-escalate`
   - `direct-slow`

而不是：

1. 永远先跑一个快模型
2. 再视情况补一个慢模型

更稳的做法是让 `preflight` 先输出一层轻量控制信号，例如：

1. `FAST_OK`
2. `FAST_THEN_ESCALATE`
3. `SLOW_REQUIRED`

其中：

1. `FAST_OK`
   - 适合稳定、低风险、低证据要求的问题
2. `FAST_THEN_ESCALATE`
   - 适合可能简单、但仍存在一点不确定的问题
3. `SLOW_REQUIRED`
   - 适合 mixed query、明确 exact requirement、历史重建、外部查证、高风险问题

这个监控器不应只依赖模型自信度，而应综合多类信号：

1. 规则信号
   - `latest / today / source / exact / regulation`
   - 显式 `time_scope`
   - 明显 `mixed`
2. 结构信号
   - unresolved referent
   - 低 parseability
   - 多意图或实体过多
3. 检索信号
   - cheap grounding 未命中
   - 内部依据互相冲突
4. 风险信号
   - 医疗、法律、金融、危险操作
5. 模型信号
   - 低置信
   - 答案不稳定
   - 当前上下文不足以支撑最终回答

一句话：

**真正该先做的不是“小模型先答”，而是“轻量监控器先判断是否该唤醒慢思维”。**

---

## 6. V1 的浅层语义草图

### 6.1 为什么需要 sketch

preflight 不需要先做一个很强的语义理解器。

它只需要先做一个：

**足够驱动 routing 和 internal retrieval 的浅层语义草图。**

例如：

“我上次提到的那家餐厅现在几点关门？”

preflight 不必一开始就解析出具体餐厅名。  
它只需要先识别出：

1. 这是 `mixed`
2. 需要先做 `internal resolution`
3. referent 的 `entity_kind` 是 `restaurant`
4. `selector_kind` 是 `last_mentioned`
5. 后续还需要 `external_fact_kind = closing_time`

这一步的目标不是把问题彻底理解完，而是：

1. 先把问题放到正确的 evidence 象限
2. 先决定最低限度该补哪些基础上下文
3. 给后续 loop 留出继续 refine 的空间

### 6.2 V1 只做一个小集合

V1 的 sketch 更适合保持为一个小而封闭的集合。

推荐先覆盖这些槽位：

1. `knowledge_scope`
   - `internal | external | mixed`
2. `entity_kind`
   - `restaurant`
   - `framework`
   - `file`
   - `api`
   - `command`
   - `config`
   - `paper`
3. `selector_kind`
   - `last_mentioned`
   - `previous_discussed`
   - `explicit_name`
4. `external_fact_kind`
   - `closing_time`
   - `latest_version`
   - `price`
   - `source`
   - `link`

这已经足够覆盖很多高频问题，例如：

1. “我上次提到的那家餐厅现在几点关门？”
2. “我们之前讨论的那个框架，现在最新稳定版是多少？”
3. “你刚才提到的那个文件路径是什么？”

### 6.3 为什么故意保持小集合

V1 保持小集合有几个好处：

1. 更容易实现和 debug
2. 更容易做规则评估
3. 不会为了少数复杂 case 把 preflight 做得过重
4. 更适合和 loop 里的 tool routing 配合

换句话说：

1. `preflight` 负责抓大头
2. `loop` 负责处理长尾复杂性

### 6.4 长度只是弱信号，真正重要的是 parseability

一个常见直觉是：

1. 短 query 适合 preflight parser
2. 长 query 不适合 preflight parser

但更稳的判断其实不是“长短”，而是：

**这个 query 能不能被轻量 parser 可靠地压成一个 shallow sketch。**

也就是说，真正更重要的不是 `query_length`，而是 `parseability`。

例如：

1. “今天天气怎样？”
   - 很短
   - 也很容易 parse
2. “昨天吃的餐馆？”
   - 很短
   - 也能大致 parse 成 `internal + exact`
3. “那个呢？”
   - 很短
   - 但几乎不可解析
4. 一段很长的背景后面接一句：
   - “所以我们上次定的 API 名字是什么？”
   - 虽然整体很长，但核心问题仍然可能很好 parse

因此，preflight 不应简单按 query 长度做二元分流。

更推荐的做法是：

1. 所有 query 都先过一个很轻的 sketcher
2. 再评估 sketch 的质量和稳定性
3. 根据可解析度决定 preflight 做多深

V1 可以先用这些弱信号帮助判断 `parseability`：

1. `query_length`
   - 只是弱信号
2. `intent_count`
   - 是否像多个问题拼在一起
3. `entity_count`
   - 候选实体是否过多
4. `referential_density`
   - “那个 / 上次 / 之前说的”这类指代密度是否过高
5. `temporal_density`
   - 时间锚点是否过多
6. `parser_confidence`
   - 当前 shallow sketch 是否稳定
7. `routing_confidence`
   - 至少能不能可靠判断四象限或 mixed

这条原则对应的运行时策略可以很简单：

1. 高可解析
   - preflight 正常做 cheap grounding
2. 中等可解析
   - preflight 只做粗 routing 和少量 retrieval
3. 低可解析
   - preflight 只保留最粗的 evidence routing
   - 深入理解交给 loop

一句话：

**需要区分，但区分的不是“短 vs 长”，而是“高可解析 vs 低可解析”。**

### 6.5 失败时的兜底策略

如果 preflight 没能可靠抽出 sketch，不应强行生成错误结构。

更稳的做法是：

1. 只输出较弱的 routing 信号
   - 例如：
     - `knowledge_scope = mixed`
     - `internal_resolution_required = true`
2. 不输出低置信的 `resolved_entity`
3. 让 agent loop 再决定：
   - 是否继续 internal search
   - 是否做 external tool search
   - 是否先向用户澄清

一句话：

**preflight 用小集合覆盖高频 case；抓不住的，不硬解，交给 loop 兜底。**

---

## 7. Pipeline 落点

当前 preflight 主链路在：

- [query_preflight.py](/Users/wenjielei/Projects/claw/nanobot/nanobot/agent/query_preflight.py)

建议把流程整理成：

1. `session_snapshot`
2. `memory_retrieval_planning`
3. `reference_search_planning`
4. `external_memory_fetch`
5. `reference_plan_enrichment`
6. `reference_search`
7. `context_assembly`

这里有一个总原则：

**preflight 只做 lightweight semantic sketching + cheap grounding。**

也就是说，这条 pipeline 的目标不是在 preflight 阶段“把问题查完”，而是：

1. 快速判断 evidence shape
2. 提前补少量高价值上下文
3. 把更重、更深、更迭代的检索留给 loop

如果从快慢思维的角度重述，这里的分工可以写成：

1. `preflight`
   - 负责第一次 routing
   - 更像轻量的冲突监控器和复杂度监控器
2. `loop`
   - 负责真正展开慢思维
   - 并在执行过程中继续监控 prediction error，必要时进一步升级

职责分工：

1. `reference_search_planning`
   - 判断 `scope / evidence_mode / requirement / source_types / route_kind`
   - 只依赖 query 和 L1 history
   - 不直接依赖 memory backend 的输出类型
2. `external_memory_fetch`
   - 负责 `Abstract Memory`
3. `reference_plan_enrichment`
   - 把 memory retrieval 的结果转成通用 hints
   - 再写回 `ReferenceSearchPlan.metadata`
4. `reference_search`
   - V1 先做 cheap `Internal Reference`
   - 不在 preflight 阶段做重型 `External Reference`
5. `context_assembly`
   - 分层注入，不把 abstract memory 和 exact reference 混在一起

这里还建议把 scope 当成一等输入贯穿整条 pipeline。

也就是说，无论是 memory retrieval 还是 reference retrieval，都应共享同一套 retrieval scope，例如：

1. `user_id`
2. `agent_id`
3. `session_id`

这样 preflight 在做 cheap grounding 时，才不会把“当前 session 的 exact reference”和“跨 session 的长期 memory”混成一层。

### 7.1 未来方向：Streaming Preflight

后续如果用户输入支持 streaming，无论是文字还是语音，preflight 也可以演进成一种流式模式。

这里更推荐的形态不是：

1. 在用户还没说完时就完整跑完 preflight

而是：

1. 先做 `streaming semantic sketching`
2. 在输入 finalize 后再做最终的 cheap grounding 和 plan 确认

也就是说，适合流式前移的部分主要是：

1. cue 提取
2. 浅层 semantic sketch
3. 四象限初判
4. referent 候选识别
5. routing / parser confidence 估计
6. 便宜的 cache warmup

不适合在用户尚未输入完成时就提前执行的部分主要是：

1. 最终的 `ReferenceSearchPlan`
2. 真正的 memory / reference retrieval
3. `hard` requirement guard
4. 最终的 context assembly

比较稳的演进形态是三段：

1. `incremental preflight`
   - 基于流式输入持续更新一个 `QuerySketchDraft`
2. `utterance finalize`
   - 在用户说完或文本输入稳定后收敛成最终 sketch
3. `final preflight`
   - 再做 cheap grounding、reference plan 确认和少量 retrieval

这样做的收益是：

1. 简单 query 可以进一步降低端到端 latency
2. preflight 的开销可以被前移和摊薄
3. 复杂 query 仍然保留最终确认，不会因为中途猜测而把方向带偏

但需要明确几个约束：

1. streaming 阶段的 sketch 应视为 `speculative`
2. 不应因为中途 partial transcript 就触发重型 retrieval
3. finalize 后应尽量复用前面已算出的轻量结果，避免重复工作

### 7.2 Loop 内的动态升级

`preflight` 的 routing 并不是最终判决。

更稳的设计是：

1. `preflight`
   - 负责第一次快速分档
2. `loop`
   - 在执行过程中继续监控 prediction error
   - 并在必要时从 fast path 升级到 slow path

这意味着 loop 内需要一个很轻的 escalation policy。

它不应是“无限自由发挥”，而应遵循：

**先尝试最低成本路径；一旦发现依据不足，再按最小必要代价逐层升级。**

一个实用的升级顺序可以是：

1. `answer_now`
   - 现有 prompt + current view + preflight grounding 已足够
2. `search_recent_memory`
   - 补 recent episodic / abstract memory / recent deltas
3. `search_internal_reference`
   - transcript / workspace / fact log / exact internal evidence
4. `search_external_reference`
   - web / docs / external facts
5. `ask_clarification`
   - 当 referent 无法稳定解出，或继续搜索的边际收益已经很低

常见升级触发条件包括：

1. referent unresolved
2. 当前依据互相冲突
3. 需要 exact evidence，但当前只有 abstract memory
4. 需要最新信息、出处或精确值
5. cheap grounding 没命中
6. 生成中的答案暴露出明显证据缺口
7. 问题是多跳的，需要二次 query refinement

因此，V1 可以把 loop 的控制面收成一个很简单的状态机：

1. `FAST_OK`
   - 直接答，必要时只做最小验证
2. `FAST_THEN_ESCALATE`
   - 先走便宜路径
   - 只有出现 prediction error 再升级
3. `SLOW_REQUIRED`
   - 直接进入 internal / external retrieval
   - 不必先浪费一跳 fast answer

这里还要明确一个边界：

**动态升级不只是 preflight 的补丁，而是 loop 本身持续存在的一层监控能力。**

也就是说：

1. routing 可以在 preflight 第一次发生
2. 也可以在 loop 中被新的证据重新触发

这和人脑里的模式更接近：

1. 平时先走低成本自动路径
2. 一旦检测到冲突或预测误差
3. 才唤醒更贵的检索与推理系统

### 7.3 Preflight Hint 与 Loop 新证据的优先级

还有一个很重要的实现边界：

**preflight 的输出不应被当作这一轮内的最终判决。**

在当前运行时模型下，preflight 会先组装一份初始 runtime context，然后这份 context 会作为 loop 的起点，在后续多轮 model call 中持续存在。  
这意味着：

1. preflight 的 hint 不会“自然消失”
2. 后续 tool result 或 loop 中新检到的 evidence 虽然会追加进上下文
3. 但如果系统没有显式定义优先级，前面的 hint 仍可能继续对模型施加错误锚定

因此，V1 应明确采用下面这组优先级规则：

1. `later > earlier`
   - 同一轮内，后出现的新证据默认优先于更早的 preflight hint
2. `grounded > abstract`
   - 有 provenance 的 reference snippet、tool result、外部查证结果，优先于抽象 memory 背景
3. `specific > generic`
   - 具体对象、具体时间、具体来源的证据，优先于泛化总结
4. `verified > guessed`
   - 经过 loop 检索或 tool 验证的新信息，优先于 preflight 的低置信解析结果

这意味着 preflight 在写入 runtime context 时应保持克制：

1. 可以注入 `Abstract Memory`
   - 但应把它明确视为背景，而不是精确事实证明
2. 可以注入 `Reference`
   - 因为它本身带有更强的 grounding 属性
3. 不应把低置信的 referent 猜测、结构化推断、或 speculative sketch 直接写成高权重事实

loop 侧则需要保留显式纠偏能力：

1. 如果新的 tool result 或 reference 与 preflight hint 冲突
   - 应以新证据为准
2. 必要时可以在 runtime transcript 中追加一条很短的 `evidence update`
   - 明确声明“后续证据覆盖了前面的初始 hint”
3. 如果冲突较大，后续还可以演进到局部刷新 working context
   - 而不是无限叠加相互冲突的片段

因此，比较稳的 V1 proposal 是：

1. preflight 只负责注入低权重背景和初始 grounding
2. loop 中的新 evidence 默认拥有更高优先级
3. 冲突时优先追加 `evidence update`，而不是依赖“错误会自然淡化”
4. preflight 的 speculative 结果不得直接写入长期 memory

一句话总结：

**preflight 给方向，loop 给最终依据。**  
**同一轮里，覆盖 preflight 错误的机制不应依赖时间流逝，而应依赖显式的 evidence priority 和 override 规则。**

---

## 8. V1 的最小实现

### 8.1 planner 的作用

`reference_search_planning` 的输入：

1. 用户当前 query
2. recent history

输出：

1. `ReferenceSearchPlan`

这里有一个关键的解耦原则：

**`ReferenceSearchPlanner` 应只负责生成基础的 `ReferenceSearchPlan`，不应直接依赖 memory 系统的内部类型。**

也就是说，planner 的 contract 不应强行要求：

1. `MemoryRetrievalPlan`
2. `MemoryItem`
3. 或任何 memory backend 专属结构

更稳的做法是：

1. reference planner 先基于 query + L1 history 产出一个基础 `ReferenceSearchPlan`
2. 如果 memory retrieval 已经跑过，并且确实能帮助 reference
3. 就通过一个单独的 enrichment 步骤，把 memory 结果转成通用 hints，再补进 plan

这里的核心思想是：

**reference 模块只认 `ReferenceSearchPlan`；memory 只通过 plan-level hints 影响它。**

这里还有一个重要原则：

**先用 Abstract Memory 帮助理解问题，再决定如何做 exact reference search。**

也就是说，memory retrieval 的作用不是直接充当精确事实来源，而是帮助：

1. 判断这次是不是需要 reference
2. 判断优先查 `transcript` 还是 `workspace`
3. 生成更合适的 reference query cues

但在 V1 里，这个过程仍然应保持轻量。

如果问题需要更深的语义理解、更复杂的 referent resolution、更细化的查询改写，应该让后续 loop 中的模型结合 tools 继续完成。

### 8.2 `reference_plan_enrichment`

如果 memory retrieval 的结果确实对 reference 有帮助，建议不要把原始 memory 结构直接传给 searcher。

更稳的做法是增加一个很薄的转换步骤，例如：

```python
def enrich_reference_plan_from_memory(
    plan: ReferenceSearchPlan,
    memory_items: list[MemoryItem],
    memory_plan: MemoryRetrievalPlan | None = None,
) -> ReferenceSearchPlan:
    ...
```

这个函数的职责不是让 reference 直接“依赖 memory”，而是把 memory 的结果转成更中性的 hints，例如：

1. `resolved_entity_hint`
2. `resolved_time_hint`
3. `query_cues`
4. `knowledge_provenance_hint`
5. `verification_need`
6. `internal_resolution_required`

这样做的好处是：

1. `ReferenceSearchPlanner` 的 contract 更干净
2. reference 模块不依赖 memory backend 的内部类型
3. 后续 agent loop 里也更容易复用同一个 `ReferenceSearchPlan`
4. memory 和 reference 的演进节奏可以分开

### 8.3 从自然语言到结构化 retrieval intent

对于一些 query，尤其是在 loop 中由 LLM 主导 deeper retrieval 的场景，更理想的做法不是让模型直接生成一串自由文本搜索词，而是先把自然语言翻译成结构化的 retrieval intent。

例如：

1. “我们上个月去过的餐厅”

比起让模型直接产出一个模糊文本 query，更理想的是产出类似这样的结构：

```python
search_internal_reference(
    entity_kind="restaurant",
    event_kind="visit",
    participants="we",
    time_scope="last_month",
)
```

或者更通用一点：

```python
InternalReferenceQuery(
    entity_kind="restaurant",
    event_kind="visit",
    participants="we",
    time_scope="last_month",
    confidence=0.82,
)
```

这背后的原则是：

**LLM 负责把自然语言翻译成 typed retrieval request；后端负责真正执行检索。**

这样做有几个好处：

1. 后端更容易做确定性的过滤、排序和时间约束
2. 可以限制字段和枚举值，减少 prompt 漂移
3. 更容易调试和评估
4. preflight 和 loop 更容易共享同一套 retrieval substrate

在 V1 里，不需要一上来支持很多字段。

先支持少量高价值字段就够了，例如：

1. `entity_kind`
2. `event_kind`
3. `time_scope`
4. `participants`
5. `selector_kind`
6. `confidence`

同时还要保留一个边界：

**LLM 可以生成结构化检索意图，但不应该直接决定检索结果。**

也就是说，模型负责“翻译 query”，不负责“脑补命中的事实”。

### 8.4 transcript reference 的最小版本

V1 不需要一上来做复杂 retrieval。

最小实现可以是：

1. 读最近 `N` 条 transcript entries
2. 从用户 query 和 planner metadata 里提取 lexical cues
3. 选出匹配的若干条 entry
4. 取最相关的 `K` 条转成 `ReferenceSnippet`

这样已经足够支撑很多高价值场景：

1. “上次那条命令是什么？”
2. “前天我们定的 API 名字是什么？”
3. “我上个月和谁一起吃饭？”

### 8.5 workspace reference 的最小版本

V1 的 workspace reference 可以先做得很薄：

1. 只支持 file/tool-grounded 场景
2. 只查路径、配置名、函数名、接口定义、文档原文
3. 不做全盘索引

### 8.6 loop 侧的 deeper retrieval

为了和文档开头的顶层设计意图保持一致，V1 还应明确：

1. preflight 不负责把所有 retrieval 问题一次做完
2. 在第一次 LLM call 之后，模型仍然应能继续调用：
   - `memory` 检索能力
   - `internal reference` 检索能力
   - 后续的 `external reference` 检索能力
3. loop 中的模型可以基于更完整的上下文：
   - 继续做 referent resolution
   - 产生更细化的 query
   - 决定是否继续验证或外查

这也是为什么文档一直强调：

1. preflight 只负责基础 grounding
2. loop 才负责更深入的 adaptive retrieval

### 8.7 回答层约束

如果只做 retrieval，不改回答纪律，系统还是会把“查证”退化成软建议。

所以 V1 至少要加一条约束：

1. 若 `reference_search_plan.level == "hard"`
2. 且 reference search 结果为空
3. 则模型必须承认依据不足
4. 不能把不确定信息当成确定事实直接回答

---

## 9. 数据结构建议

### 9.1 `ReferenceSearchPlan`

建议再补一个共享的数据结构，用来表达 query-time 的检索边界：

```python
@dataclass
class RetrievalScope:
    user_id: str | None = None
    agent_id: str | None = None
    session_id: str | None = None
```

这个结构建议被：

1. `memory retrieval`
2. `internal reference retrieval`
3. 后续的 `external reference retrieval`

共同复用。

`ReferenceSearchPlan` 本身则继续描述“这次该怎么搜”，而不是“这次在谁的边界里搜”。

```python
@dataclass
class ReferenceSearchPlan:
    level: Literal["none", "soft", "hard"] = "none"
    knowledge_scope: Literal["internal", "external", "mixed"] = "internal"
    source_types: list[str] = field(default_factory=list)
    query_text: str | None = None
    query_mode: str = "fact"
    reason: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
```

V1 的 `metadata` 建议先承载这些 routing hints：

1. `route_kind = internal-only | model-first | external-first | hybrid`
2. `internal_resolution_required`
3. `resolved_entity_hint`
4. `resolved_time_hint`
5. `knowledge_provenance_hint`
6. `verification_need`
7. `scope_hint`

其中 `scope_hint` 最好也尽量保持轻量，例如只记录：

1. 是否只限当前 `session`
2. 是否需要扩大到 `user` 级历史
3. 是否需要 agent-specific lane

这里建议把 memory 对 reference 的影响也限制在 `metadata` 层，而不是让 `ReferenceSearchPlan` 直接持有 raw memory payload。

### 9.2 `ReferenceSnippet`

```python
@dataclass
class ReferenceSnippet:
    text: str
    source_type: str
    source_ref: str
    title: str | None = None
    timestamp: str | None = None
    exact: bool = True
    metadata: dict[str, Any] = field(default_factory=dict)
```

后续如果需要表达 provenance / channel / verification，更通用的演进方向是：

1. `knowledge_provenance`
2. `storage_channel`
3. `verification_status`

---

## 10. 推荐落地顺序

1. 在 contracts 和 preflight state 中补 `ReferenceSearchPlan`、`ReferenceSnippet`
2. 把 `ReferenceSearchPlanner` 的输入收敛为 query + L1 history
3. 在 `QueryPreflightPipeline` 中增加 `reference_plan_enrichment`
4. 先实现 transcript reference V1
5. 修改 `ContextAssembler`，把 `Abstract Memory` 和 `Reference` 分层
6. 把 memory / internal reference 检索能力以 tool 形式暴露给 loop
7. 加回答约束：`hard` 且无 reference 时禁止高置信直接回答
8. 后续再把 external search 作为 tool 接入 loop

---

## 11. 一句话总结

`Reference Search Policy V1` 的目的不是立刻把 nanobot 做成完整检索代理，而是先建立一条清楚的 query-time 纪律：

**Abstract Memory 负责理解；Internal Reference 负责内部精确事实；External Reference 负责外部精确事实；preflight 负责轻量语义拆解和基础 grounding，loop 负责深入理解和自适应检索。**
