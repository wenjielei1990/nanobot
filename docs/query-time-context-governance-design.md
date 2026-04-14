# Query-Time Context Governance 设计

状态：草稿  
日期：2026-04-04  
目的：把 nanobot 下一阶段最重要的能力工作，从“泛泛的 preflight 优化”收敛成一套明确的 query-time context governance 路线。

## 1. 背景

最近几轮基础设施工作已经把几条关键边界立住了：

1. `TranscriptStore` 是完整历史的 durable source of truth
2. `SessionStore` 是 active checkpoint / working set
3. trace 持久化、recent trace list、debug panel 已经足够支撑本地排障
4. Web UI 的历史恢复和 session 删除已经具备

这意味着当前最大的瓶颈不再是：

1. 数据能不能存住
2. 本地能不能 debug
3. UI 有没有最基本的调试入口

而是：

1. 长对话里上下文会不会越来越脏
2. tool result 会不会把 prompt 撑爆
3. memory retrieval 会不会把不相关内容带进来
4. query 进入模型前，runtime 有没有足够的治理能力

一句话：

**现在 nanobot 最值得优先做的，不是继续补基础设施，而是把“进入模型前的上下文治理”做成正式能力。**

### 当前对话与记忆机制的实际工作方式

为了避免后面讨论过于抽象，这里先把当前 query-time 的实际信息面明确写出来。

当前一轮 query 进入模型前，主要依赖两类信息：

1. **当前 query + session 里的 active history**
2. **`MemoryBackend.get_context_memory(...)` 返回的 external memory**

它们在当前默认实现里分别对应：

1. `SessionStore` / `Session.get_history(...)`
2. `FileMemoryBackend.get_context_memory(...)`

### 1. 当前 query + active history

当前默认 `memory_window` 配置是 `100`，定义在：

- [schema.py](/Users/wenjielei/Projects/claw/nanobot/nanobot/config/schema.py#L35)

但这个 `100` 不是 100 轮对话，而是 **100 条 message 级别的 active history**。

`Session.get_history(...)` 当前逻辑是：

1. 只取 `last_consolidated` 之后、尚未被 consolidation 的消息
2. 只取最近 `max_messages`
3. 再尽量把切片起点对齐到一个 `user` message

相关逻辑在：

- [session.py](/Users/wenjielei/Projects/claw/nanobot/nanobot/session/session.py#L34)

这意味着：

1. 简单纯聊天时，100 条 message 可能约等于几十轮
2. tool-heavy 对话时，一轮里会包含 `assistant tool call / tool result / assistant final` 多条消息
3. 所以实际可用的“最近轮数”并不稳定，可能显著小于直觉里的 100 轮

此外，session 中的长 tool result 在持久化时还会被截断，所以即便是 active history，也不总是完整原文。

### 2. consolidation 后的长期记忆

当 unconsolidated messages 达到阈值后，会触发后台 consolidation。

当前默认 file-backed memory backend 会让大模型生成两份内容：

1. `history_entry`
   - 追加进 `HISTORY.md`
   - 是一段 2-5 句 summary
2. `memory_update`
   - 覆盖写回 `MEMORY.md`
   - 是“更新后的长期记忆摘要”

相关逻辑在：

- [memory.py](/Users/wenjielei/Projects/claw/nanobot/nanobot/agent/memory.py#L131)

这里有两个关键事实：

1. `HISTORY.md` 当前不是 exact archive，而是 summary log
2. `MEMORY.md` 也不是 exact archive，而是 distilled memory

也就是说，**这两者天然都是有损表示**。

### 3. `MEMORY.md` 当前是如何进入 prompt 的

当前默认 `FileMemoryBackend.get_context_memory(...)` 的行为非常直接：

1. 读取整份 `MEMORY.md`
2. 包成一个 `MemoryItem`
3. 返回给 `ContextAssembler`

而且它当前并不会真正利用：

1. `session_key`
2. `user_text`
3. `l1_history`
4. `MemoryQuery`

相关逻辑在：

- [memory.py](/Users/wenjielei/Projects/claw/nanobot/nanobot/agent/memory.py#L101)

然后 `DefaultContextAssembler` 也不会做 retrieval 或 reranking，它只是把 external memory 全部拼进 system prompt 的 `# Memory` 段：

- [context.py](/Users/wenjielei/Projects/claw/nanobot/nanobot/agent/context.py#L30)
- [context.py](/Users/wenjielei/Projects/claw/nanobot/nanobot/agent/context.py#L50)

这意味着在当前默认实现里：

1. `MEMORY.md` 是 **整份注入**
2. 不是 query-based retrieval
3. 不是 top-k memory injection
4. 也没有 section-level budget guard

### 4. `HISTORY.md` 和 transcript 的现实地位

当前有三种“较老信息”的承载物，但它们在 query-time 的地位并不一样：

1. `HISTORY.md`
   - 当前主要作为 log
   - 不直接进入 prompt
2. `MEMORY.md`
   - 当前会整份进入 prompt
   - 但它是有损摘要
3. `transcript`
   - 仍然保存 exact durable history
   - 但当前 query-time 并不利用它做 retrieval

这个点非常重要：

**当前并不是“老信息彻底丢了”，而是“精确老信息虽然还在 transcript 里，但 query-time 没有利用它”。**

### 当前最关键的结构性问题

基于上面的现状，当前 query-time 存在两个核心问题。

#### 问题 1：有损摘要成为主要长期记忆入口

当一部分旧对话被移出 active session 后，query-time 主要能依赖的是：

1. `MEMORY.md`
2. 极少量仍留在 L1 的 recent history

但：

1. `MEMORY.md` 是 consolidation 后的大模型摘要
2. `HISTORY.md` 也是摘要 log
3. exact transcript 虽然存在，但不参与 reference recall

所以系统当前存在一个明显风险：

1. 旧信息被“压缩表示”代理
2. 我们并不知道压缩是否遗漏了关键细节
3. 就算遗漏了，当前 query path 也没有另一条精确 reference 通路来兜底

#### 问题 2：`MEMORY.md` 会持续增长，并把大量无关信息注入 prompt

因为当前默认行为是整份注入 `MEMORY.md`，所以会带来两个结果：

1. `MEMORY.md` 会随着时间持续增长
2. 即使其中大多数信息与当前 query 无关，它们仍然会进入 prompt

这不仅增加 token 压力，也会带来 retrieval noise：

1. 相关信息被淹没
2. system prompt 里的 memory section 越来越重
3. 当前 query 真正需要的 signal density 下降

### 为什么这正好导向 Query-Time Context Governance

上面的两个问题说明：

1. 不能继续把“长期记忆问题”简单理解成 `MEMORY.md` 是否足够详细
2. 也不能继续把“上下文过大问题”完全推给后台 consolidation

真正缺的是：

1. query-time 的信息选择能力
2. query-time 的噪音削减能力
3. query-time 的 budget guard
4. query-time 的 retrieval planning

也正因为如此，当前最值得优先做的是：

1. Tool Result Budget
2. Section-Level Context Accounting
3. Assembled Context Budget Guard
4. Memory Retrieval Planning V2

## 2. 这份设计在说什么

这份文档讨论的不是：

1. 后台 memory consolidation
2. transcript 持久化
3. trace 落盘
4. UI 展示

这份文档讨论的是：

**每一轮 turn 在真正调用模型之前，runtime 应该如何决定“什么内容进 prompt，什么内容不进 prompt，什么内容该降权、该截断、该延后”。**

它和已有的 [Query Preflight Pipeline Design](/Users/wenjielei/Projects/claw/nanobot/docs/query-preflight-pipeline-design.md) 的关系是：

1. `QueryPreflightPipeline` 解决的是“pipeline shell 和分层”
2. 本文解决的是“这个 shell 里最重要的治理能力到底要放什么”

可以把两者理解成：

1. `QueryPreflightPipeline Design`
   - 管线长什么样
2. `Query-Time Context Governance Design`
   - 这条管线里最值得先做哪些治理能力

## 3. 核心判断

参考 Claude Code 的 QueryEngine / compact system 借鉴笔记，我对 nanobot 当前阶段的核心判断是：

### 3.1 Query-time governance 应该成为正式 subsystem

不要再把“history slicing、tool result budget、retrieval planning、overflow guard”继续散在 `AgentLoop` 里。

更合理的归属是：

1. `AgentRunner`
   - 入口、锁、任务控制、transport
2. `AgentLoop`
   - 单轮工具循环和模型协作
3. `QueryPreflightPipeline`
   - query-time context governance

### 3.2 Compact 和 long-term memory consolidation 是两类问题

这是最重要的一条。

有些内容：

1. 只是“大、旧、低价值、可重现”
2. 适合在 query-time 被截断、降权、剔除

另一些内容：

1. 是真正应该进入长期语义记忆的材料
2. 适合进入 `MemoryBackend.consolidate(...)`

这两类问题不应该继续混在一起。

### 3.3 先做便宜、可逆、可观察的治理

当前阶段最值得优先做的是：

1. 便宜
2. 不破坏现有主链路
3. 出错时容易看懂
4. 可以在 trace 中清楚解释

不值得一上来做的是：

1. 完整 Claude-Code-style autocompact
2. 重的 query-time summarization
3. 大规模的上下文 collapse store

### 3.4 Query-time governance 的目标是“提高信号密度”

这套系统的目标不是“让上下文变小”本身。

真正目标是：

1. 更高的信号密度
2. 更低的噪音注入
3. 更少的 prompt-too-long 风险
4. 更好的长对话稳定性

## 4. 设计目标

这次治理路线希望做到：

1. 明确 query-time context shaping 的能力边界
2. 先解决最常见的 context 膨胀来源
3. 让治理决策可观测、可调试、可评估
4. 不重写 `AgentLoop` 主结构
5. 不把所有问题都推给 background memory consolidation

## 5. 非目标

这份设计当前不追求：

1. 复制完整 Claude Code compact system
2. 让 nanobot 立刻拥有多层 autocompact
3. 把 `SessionStore`、`MemoryBackend`、`Preflight` 重写成一个大对象
4. 在第一阶段就做 provider-accurate token accounting
5. 在第一阶段就引入 prompt-too-long 的复杂恢复树

## 6. Query-Time Context Governance 的组成部分

推荐把它拆成 6 个明确部分，每一部分职责单纯，便于分阶段落地。

## 6.1 Session Snapshot And History Shaping

### 它要做什么

这部分负责：

1. 从 `SessionStore` 读取当前 L1 history
2. 明确 recent history 的截取策略
3. 尽量按 turn-aligned 或 message-role-aware 的方式保持上下文连贯性
4. 为后续 stage 提供一个“可治理的基础 history”

它不是花哨功能，但它是所有后续治理的基底。

### 为什么要显式化

现在 `session_store.get_history(...)` 已经在做历史读取，但还更像“拿一段历史”，而不是“history shaping”。

一旦后面要做：

1. tool result budget
2. unresolved reference 检查
3. retrieval overlap 判断
4. section accounting

history 就不再只是被动输入，而是治理对象本身。

### 推荐做法

1. 保持 exact L1 语义，不做语义摘要
2. 继续 bounded recent slice
3. 尽量保留 turn 局部完整性，不要把一轮里的 user / tool / assistant 轻易切裂
4. 给 metadata 写出：
   - `history_count`
   - `history_turn_estimate`
   - `history_char_estimate`

### Pros

1. 风险低，是现有行为的显式化
2. 后续所有治理能力都有统一输入
3. trace 和 eval 会更清楚

### Cons

1. 本身不会立刻带来巨大质量提升
2. 如果 turn 对齐策略处理不好，可能引入新的边界复杂度

### 结论

这是必须先做的底座，但不要把它误当成主要能力提升点。

## 6.2 Tool Result Budget Stage

### 它要做什么

这是第一优先级最高的治理能力。

它主要治理：

1. 旧的 tool result
2. 体积大的 tool result
3. 低价值、可重现、对当前 turn 直接帮助不大的 tool result

可能动作包括：

1. 截断较长 tool result
2. 只保留头部 + 尾部
3. 用 placeholder 替代原始长输出
4. 完全剔除一部分低价值旧结果

### 为什么现在最值得做

tool result 是当前上下文膨胀最常见、最确定的来源之一。

而且它和“真正的语义记忆”不同：

1. 很多 tool result 并不需要被总结成长期 memory
2. 它们只是临时大、噪音重、占 token

这是 Claude Code compact system 最值得借鉴的一点：

**先治理大而低价值的工具结果，而不是一上来就做贵的总结。**

### 推荐做法

第一阶段建议先做保守规则：

1. 只治理 older tool results，不碰最新一轮工具输出
2. 优先治理超过某个字符阈值的结果
3. 针对明显可重现内容优先下手：
   - 大文件读取结果
   - 大段 stdout / logs
   - 长列表 / 搜索结果
4. 在 trace 里明确记录：
   - 哪条结果被裁剪
   - 原始大小
   - 裁剪后大小
   - 裁剪原因

### Pros

1. 收益立刻、直接
2. 实现成本相对低
3. 可逆性强，不需要引入新 memory 语义
4. 能显著改善 tool-heavy chat 的 prompt 膨胀

### Cons

1. 有误伤风险，可能删掉用户实际上还需要的细节
2. 规则调参会比较烦
3. 不同 tool 的“低价值”定义并不一样

### 结论

如果只做一个 Query-Time Context Governance 子能力，我最建议先做这个。

## 6.3 Section-Level Context Accounting

### 它要做什么

这部分不直接改内容，而是把 assembled context 分段计量。

建议至少区分：

1. system section
2. history section
3. external memory section
4. current user section
5. tool result section（如果它仍保留在 history 或 runtime messages 中，也要能看出来）

记录内容可以先从粗粒度开始：

1. chars
2. message count
3. item count
4. truncation decisions

### 为什么值得做

如果不先把“哪一段在膨胀”量出来，后续治理会非常盲。

很多系统的问题不是“上下文太大”，而是：

1. 到底是 tool result 太大
2. 还是 memory 注入太多
3. 还是 history slice 太长
4. 还是 system prompt + static guidance 太重

没有 accounting，就只能靠感觉调。

### 推荐做法

1. 先做 char-estimate，不追求 provider 级精确 token
2. metadata 中写：
   - `section_sizes`
   - `section_item_counts`
   - `budget_actions`
3. trace UI 里后续再展示；第一阶段先写进 trace 即可

### Pros

1. 极大提升可观测性
2. 是后续 budgeting、routing、eval 的基础
3. 风险低

### Cons

1. 它本身不直接提升回答质量
2. 容易制造“假精确感”
3. 如果团队沉迷于计量，可能会延后真正的治理动作

### 结论

这部分非常值得和 Tool Result Budget 一起做。它不 flashy，但很关键。

## 6.4 Memory Retrieval Planning V2

### 它要做什么

这部分负责把当前较保守的 `MemoryQueryPlanner` 升级成更有表达力的 query-time planner。

当前 planner 主要还是：

1. 看 cue
2. 判断要不要走更深 recall

后续应该逐步演进成：

1. 判断是否需要 L2 / L3
2. 判断 retrieval scope
3. 判断 top-k
4. 可能生成更明确的 retrieval query / subquery
5. 根据 recent L1 overlap 做更精细的 recall 决策

### 为什么重要

memory system 的问题通常不是“没有 memory”，而是：

1. 该查的时候没查
2. 不该查的时候查太多
3. 查出来的东西不够相关

也就是说，真正影响能力的是 retrieval quality，不是 memory volume。

### 推荐做法

第一阶段不要急着上 LLM planner，先做 heuristic planner v2：

1. 时间跨度 cue
2. unresolved reference cue
3. L1 lexical overlap
4. session-local vs cross-session recall hints
5. query metadata 输出更详细的 trigger reason

第二阶段再考虑：

1. planner 产出多个 query candidates
2. 或增加轻量 judge / reranker

### Pros

1. 对长期记忆质量影响很大
2. 能减少无关 memory 注入
3. 为后面的 memory backend 演进打基础

### Cons

1. 比 tool-result budgeting 更复杂
2. 很容易把简单 planner 做成半吊子复杂系统
3. 如果 retrieval backend 本身还弱，planner 变强后的收益也有限

### 结论

这是第二优先级的核心能力，但建议排在 Tool Result Budget 和 Context Accounting 之后。

## 6.5 Lightweight Compact Hints

### 它要做什么

这部分不是立即做重 compact，而是让 preflight 开始具备“context pressure awareness”。

它负责输出：

1. 当前 turn 是否接近上下文压力线
2. 未来是否需要更积极的 compact / summarization
3. 哪个 section 是主要压力源

它先不一定真的触发 compact，只先提供 hint 和 metadata。

### 为什么值得做

这能把 query-time governance 和 future compact system 接上，但又不会一下把系统做得过重。

它能解决一个常见问题：

1. 现在大家知道“后面也许要做 compact”
2. 但如果 preflight 完全不感知 context pressure，后面很难自然演进

### 推荐做法

第一阶段只输出 hint：

1. `pressure_level = low|medium|high`
2. `pressure_source = history|tool_results|memory|mixed`
3. `recommended_action = none|trim_tool_results|reduce_memory|future_compact`

不要第一阶段就做：

1. full autocompact
2. query-time summary generation
3. 多次重组 prompt 的复杂恢复

### Pros

1. 便于后续路线演进
2. 风险低
3. 可以很自然地写进 trace 和 eval

### Cons

1. 对最终回答质量的收益比较间接
2. 如果只输出 hint 不落实治理，短期体感可能一般

### 结论

它适合作为第二阶段的连接层，不适合作为第一优先级唯一交付物。

## 6.6 Assembled Context Budget Guard

### 它要做什么

这部分是在 assembled context 出来之后，真正加一道 budget guard。

它的职责是：

1. 在 provider call 前做最后一次 size check
2. 如果超过软阈值，优先剔除低优先级内容
3. 必要时触发更保守的 fallback policy

优先剔除顺序建议是：

1. 旧的大 tool results
2. 低信号 external memory
3. 过长的 history tail

不要先动：

1. system prompt
2. current user message
3. 最新关键上下文

### 为什么重要

这是把“可观测”变成“可治理”的关键一步。

如果只有 accounting 没有 guard，系统依然可能在真正调用 provider 时溢出。

### 推荐做法

第一阶段先做软阈值：

1. 只在超过阈值时做一次 deterministic fallback
2. 不做递归式多轮重组
3. 将每次 fallback 决策写入 trace

### Pros

1. 能直接减少 prompt-too-long 类问题
2. 把 budgeting 变成真正的 runtime 行为
3. 能立刻提高稳定性

### Cons

1. 会引入新的分支和阈值调优
2. 如果 guard 过于激进，可能损伤回答质量
3. provider-specific token 差异会让阈值设计变复杂

### 结论

这部分应该和 Tool Result Budget / Context Accounting 一起进入第一阶段 MVP。

## 7. 推荐实施顺序

我建议按三个小阶段推进，而不是一口气做完整系统。

## Phase 1: 低风险高收益治理

先做：

1. `Session Snapshot And History Shaping`
2. `Tool Result Budget Stage`
3. `Section-Level Context Accounting`
4. `Assembled Context Budget Guard`

原因：

1. 收益直接
2. 风险相对低
3. 不依赖大规模 memory backend 改造
4. 结果容易通过 trace 看懂

## Phase 2: 提升 recall 质量

再做：

1. `Memory Retrieval Planning V2`
2. `Lightweight Compact Hints`

原因：

1. 前一阶段先把膨胀和可观测性问题收住
2. 再提高 retrieval quality，会更容易看出收益

## Phase 3: 更强的恢复和 compact

更后面再考虑：

1. prompt-too-long reactive fallback
2. session-level compact
3. 更重的 query-time summarization
4. compact breaker / cooldown

原因：

1. 这些更复杂
2. 需要前两阶段的计量和治理基础

## 8. 和 Claude Code 的关系：该借什么，不该借什么

### 值得借鉴

1. query 前处理应该是正式 subsystem
2. 低成本治理优先于高成本摘要
3. 工具结果治理和语义记忆治理是两类问题
4. compact / governance 要有可观察、可恢复、可限流思维

### 当前不建议照搬

1. 完整多层 autocompact 系统
2. 很重的 query-time summary 生成
3. 复杂 cache-edit / server-side prompt surgery
4. 把现有 modular core 收回成一个胖 runtime 类

## 9. 评估标准

如果这套治理真做对了，应该看到的是：

1. tool-heavy 对话里 prompt 膨胀速度下降
2. long chat 的回答稳定性上升
3. 不相关 memory 注入减少
4. trace 里能解释“为什么这一轮上下文这么大”
5. prompt-too-long / overflow 类问题下降

建议跟踪：

1. assembled context section sizes
2. tool-result trimming hit rate
3. external memory injected item count
4. retrieval trigger precision
5. overflow / fallback rate

## 10. 一句话总结

对当前 nanobot 来说，`Query-Time Context Governance` 最值得优先做的不是“完整 compact 系统”，而是：

**先把 tool result budget、section-level accounting、assembled context guard、retrieval planning 这几项低风险高收益能力做扎实，让 query preflight 真正成为上下文治理子系统。**
