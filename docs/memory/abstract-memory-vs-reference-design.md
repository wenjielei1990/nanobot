# 抽象记忆与 Reference（参考层）设计

状态：草稿  
日期：2026-04-04  
目的：记录 nanobot 当前关于“memory 应该偏抽象层，reference 应该偏精确参考层”的讨论结论，并把后续设计原则先收清楚。

## 1. 这份文档想回答什么

这份文档回答的不是：

1. `MEMORY.md` 具体要不要立刻废掉
2. `transcript` 的存储格式要不要重做
3. RAG / 向量数据库是不是下一步马上要上

这份文档回答的是：

1. nanobot 里的 `memory` 和 `reference` 应该分别承担什么职责
2. 为什么当前“一个 `MEMORY.md` 承担太多角色”的方向会越来越吃力
3. 为什么除了区分“抽象 / 参考”，还必须区分“作用域 / scope”
4. query-time 应该怎么在这两层之间做选择

一句话：

**真正可用的 agent，不应该把“我大概记得”和“我能拿出可引用参考”混成一回事。**

## 2. 当前系统的现实情况

### 2.1 当前 query-time 主要依赖什么

当前一轮 query 进入模型前，主要依赖：

1. `session` 里的 active history
2. `MemoryBackend.get_context_memory(...)` 返回的 external memory

这意味着当前 query-time 的主路径并不是：

1. exact transcript retrieval
2. file / workspace reference retrieval
3. structured reference selection

而更像是：

1. 近期 active history
2. 外加一份 workspace 级长期摘要记忆

### 2.2 当前 `MEMORY.md` / `HISTORY.md` 的定位

默认 file-backed memory backend 当前会维护两份文件：

1. `memory/MEMORY.md`
2. `memory/HISTORY.md`

其中：

1. `MEMORY.md`
   - 是 consolidation 后更新的长期记忆摘要
   - 当前会被整份注入 prompt
2. `HISTORY.md`
   - 是 consolidation 生成的历史摘要 log
   - 当前不直接进入 prompt

这两份文件都不是 exact archive。

它们的共同特点是：

1. 有损
2. 抽象
3. 由模型总结生成
4. 不保证保留全部细节

### 2.3 exact history 并没有真正消失

这里有一个非常重要的事实：

**旧对话的精确原文并没有真的消失，它仍然保留在 transcript 里。**

所以当前真正的问题不是：

1. 老信息在存储层彻底丢了

而是：

1. query-time 主要依赖的是摘要层
2. 精确历史虽然存在，但没有成为日常 reference recall 的正式输入

## 3. 当前设计的两个核心问题

### 3.1 抽象层被迫承担“精确事实入口”

当一部分旧对话被移出 active session 后，系统还能稳定拿来用的往往是：

1. `MEMORY.md`
2. 少量仍留在 L1 的 recent history

但 `MEMORY.md` 本质上是摘要。

这意味着：

1. 我们默认让一个有损表示承担“长期记忆入口”
2. 一旦摘要遗漏了关键细节，query-time 不一定会自动回到精确来源补查
3. 模型容易把“抽象理解”误当成“精确事实”

### 3.2 单一 `MEMORY.md` 会把不同 scope 的东西混在一起

当前默认实现是 workspace 级单一 `MEMORY.md`。

如果同一个 workspace 里混了：

1. 不同项目
2. 不同协作者
3. 不同人的偏好
4. 不同任务阶段

那么这些内容就会逐渐揉进同一份长期摘要里。

它容易带来三类污染：

1. 项目 A 的背景影响项目 B
2. 用户甲的偏好误伤用户乙
3. 只在局部成立的结论被误当成全局事实

所以问题不只是“`MEMORY.md` 会不会越来越大”，而是：

**它同时把“抽象层”和“作用域”都压扁成了一份全局文件。**

## 4. 核心判断：memory 与 reference 应该分层

### 4.1 memory 更适合承担抽象层职责

`memory` 更像：

1. 理解层
2. 抽象层
3. 高压缩层

它适合存放：

1. 用户偏好
2. 项目背景
3. 长期目标
4. 稳定约定
5. 多轮对话压缩出来的高层结论

它的特点应该是：

1. 可以有损
2. 允许一定模糊
3. 重点是帮助理解和推理
4. 不负责精确证明

一句话：

**memory 的职责是帮助 agent 知道“什么重要”。**

### 4.2 reference 更适合承担精确层职责

`reference` 更像：

1. 参考层
2. 精确层
3. 可引用层

它适合来自：

1. transcript 原文片段
2. 文件原文
3. tool 返回
4. web / 外部查询结果
5. 带时间、路径、版本、来源的记录

它的特点应该是：

1. 尽量无损
2. 可定位
3. 可核对
4. 可引用
5. 能体现来源与时间语义

一句话：

**reference 的职责是帮助 agent 确认“到底是什么”。**

## 5. 仅仅区分抽象 / 参考还不够，还要区分 scope

后续设计不应该只有一条轴：

1. `abstract memory`
2. `reference`

还应该同时有第二条轴：

1. `global`
2. `project`
3. `person`
4. `session / task`

这意味着更合理的长期形态应该是：

1. `global abstract memory`
   - 通用偏好、稳定习惯、长期不变的个人约定
2. `project abstract memory`
   - 某个项目的架构背景、术语、规则、决策
3. `person memory`
   - 某位用户或协作者的偏好、表达习惯、局部上下文
4. `session / task memory`
   - 一个短期任务里临时但重要的工作状态
5. `reference`
   - 继续来自 transcript / 文件 / tool / web，不揉成一个大杂烩摘要

所以后续 memory 设计真正要避免的是：

1. 把所有抽象记忆揉成一份全局文件
2. 让一个 scope 的结论污染另一个 scope

## 6. query-time 应该怎么配合这两层

### 6.1 基本原则

在 query-time，runtime 不应该默认只做一件事。

更合理的顺序是：

1. 先用 abstract memory 帮助理解问题
2. 再判断当前问题是否需要 reference recall
3. 如果需要，就去 transcript / 文件 / tool / web 拉精确参考
4. 最后把“抽象层”和“参考层”分开注入 context

也就是说：

1. abstract memory 帮助形成问题框架
2. reference 帮助支撑具体事实

### 6.2 什么时候必须回查 reference

以下场景不应该只靠抽象记忆回答：

1. 时间敏感信息
   - 新闻、价格、汇率、天气、版本、法规、比赛结果、日程
2. 要求精确值
   - 日期、数字、金额、版本号、路径、参数名、commit id
3. 要求原话或出处
   - “我上次怎么说的？”
   - “那段原文是什么？”
   - “这个结论从哪来的？”
4. 在追问过去某次具体事件
   - “前天我们定的 API 名字是什么？”
   - “上次你给我的命令是哪条？”
5. 高风险动作前
   - 删除、写入、发送、付款、危险工具调用前的状态确认
6. 系统自己不确定
   - 当前摘要和问题 overlap 很低
   - 多条记忆互相冲突
   - 当前 L1 里没有明确依据

一句话：

**需要“可证明、可引用、可核对”的时候，就应该默认从 reference 层回查。**

## 7. 回答策略也要跟着变

把 reference recall 接进来之后，模型的回答策略也应该同步改变。

不能再是：

1. reference 查不到
2. 但模型仍然凭印象把答案补全出来

更合理的策略是：

1. 如果问题只需要抽象理解
   - 可以主要依赖 memory
2. 如果问题要求精确参考
   - 应该优先依赖 reference
3. 如果问题被标成“必须回查”，但 reference 没找到
   - 不应该自信回答
   - 应该明确说缺少依据，或继续请求检索 / 验证

这一步本质上是在建立 agent 的认识论纪律：

1. 什么是理解
2. 什么是证明
3. 什么时候可以凭理解回答
4. 什么时候必须凭 reference 回答

## 8. 对当前 nanobot 的直接结论

基于上面的讨论，当前比较稳的方向不是：

1. 立刻废掉 `MEMORY.md`
2. 立刻做一个很重的全量 RAG 系统
3. 继续默认把整份长期摘要直接塞进 prompt

而是：

1. 保留 `MEMORY.md`，但明确把它降级为抽象记忆层
2. 不再假设它能覆盖全部精确细节
3. 把 transcript / 文件 / tool / web 正式提升为 reference source
4. 在 query-time 引入“什么时候必须回查 reference”的判断层
5. 后续再逐步把 abstract memory 做成分 scope 的结构，而不是单一全局文件

## 9. 推荐的实现顺序

### Phase 1：先立规则，不先重做存储

先做：

1. query-time reference search policy
2. transcript / workspace reference recall
3. context assembler 中的 `Abstract Memory` 与 `Reference` 分层

暂时不先做：

1. 完整 RAG 基础设施
2. 大规模向量检索
3. 多层 memory store 重构

### Phase 2：收清 scope

当 reference recall 路径基本稳定后，再做：

1. global / project / person / session 的 abstract memory scope 划分
2. scope-aware memory retrieval
3. scope-aware memory writeback

### Phase 3：再考虑更重的 memory architecture

等前两层稳定后，再决定是否需要：

1. SQLite / structured memory store
2. embedding retrieval
3. hybrid memory graph / fact store

## 10. 一句话总结

这次讨论最终沉淀下来的核心判断是：

**memory 应该更偏“抽象理解层”，reference 应该更偏“精确参考层”；后续架构不只要分抽象 / 参考，还要分 global / project / person / session 这些作用域。**
