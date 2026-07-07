# Knowledge Store vs Memstore：分工与 Memory 重新定位

状态：草案
日期：2026-07-06
主题：有了 knowledge store 之后,memstore 定位模糊、显得鸡肋。厘清两者分工,并把 memory
从"抽事实"重新瞄准到"记经历/决定/线头"。

---

## 1. 问题

nanobot 现在有两套长期状态:

- **KnowledgeStore**(新):typed 实体 + property/edge fact,精确、可更新、按人隔离。
- **Memstore**(旧):从 transcript LLM 压缩出的自然语言 memory item,语义检索,注入
  `system.memory.l2`。

自从 knowledge store 上线,**memstore 定位模糊了**:它现在抽的多是"抽象事实/偏好"
("用户喜欢 X""用户在做 Y"),而这**恰好是 knowledge 更该干、也干得更好的**。于是 memory
剩下的要么和 knowledge 重复(模糊版事实、低信号),要么是语义检索捞出的"沾边但不
actionable"的叙事(噪音)。**一套重的异步 LLM 压缩,产出边际内容 → 鸡肋。**

---

## 2. 本质区分:语义记忆 vs 情景记忆

对应认知科学里 semantic memory vs episodic memory:

| | **KnowledgeStore** | **Memstore(memory)** |
|---|---|---|
| 脑科学对应 | **语义记忆**——事实 | **情景记忆**——经历 |
| 存什么 | 稳定、结构化的**事实**:谁/什么/在哪、家庭、联系人、偏好值、关系 | **发生过什么**:聊了啥、**决定**了啥、交代了啥、软性演变的上下文 |
| 一句话 | "**世界现在是什么样**"(用户 + 世界模型) | "**我们一起做过/聊过什么**"(助理的工作日志) |
| 检索 | 精确(按 predicate/entity)、可更新(supersede) | 模糊语义检索、带时间、叙事 |
| 注入 | `system.knowledge`(精确)+ `search_knowledge`(主动查) | `system.memory.l2`(语义召回) |

**一句话:Knowledge = 用户和世界的档案(事实);Memory = 助理和你共事的日志(经历、决定、
线头)。**

---

## 3. 什么进哪:判断规则

**核心判据:能不能落成一个干净的 typed predicate,并且这个值是否应该作为"当前权威状态"读取?**

1. **transient**(现在天气/时间/交通/临时位置)→ **都不存**。
2. 耐久 + **能落成 typed fact**(谁/什么/在哪、偏好值、关系)→ **knowledge**。
3. 耐久 + **落不成干净 typed fact**(决定、经历、线头、nuanced 软偏好、"为什么")→ **memory**。
4. **待办/提醒** → **既不是 knowledge 也不是 memory,是 cron/reminders**(第三个系统,别塞进
   memory)。
5. **项目设计 / spec / 长期方案** → **docs/artifacts/code** 是 source of truth;memory 只记
   "我们曾经讨论并决定过这个方向"。

换句话说:

```text
Knowledge  = 当前权威事实和值
Memory     = 发生过什么、为什么这样定、还有什么线头
Docs/Code  = 项目设计和实现状态
Tasks      = 未来要做的提醒/待办
```

### 例子

| 用户说的 | 去哪 |
|---|---|
| "我家在 Example City" / "以后用摄氏" / "Example Friend 是同事" | **knowledge**(typed fact) |
| "我们先做 daily briefing 的 weather+calendar" / "刚才决定 X 因为 Y" | **memory**(决定 + why) |
| "上周聊过换工作的事…"(回忆) | **memory**(情景,knowledge 答不了) |
| "用户压力大时爱要短答案"(nuanced) | **memory**(软上下文) |
| "今天几度" | **都不存**(transient) |
| "记着下周报税" | **cron/reminders**(不是 memory) |

### 决策表

| 信息类型 | 去哪 | 说明 |
|---|---|---|
| 稳定事实 / 可结构化 / 当前权威值 | **Knowledge** | 家庭成员、住址、生日、偏好值、工作地点 |
| 敏感结构化事实 | **Knowledge private/secret** | 不把具体 value 写进 memory |
| 历史事件 / 曾经聊过 / 为什么这么定 | **Memory** | "上次讨论过 X"、"当时选择 A 因为 B" |
| 软性上下文 / 尚未稳定的倾向 | **Memory** | nuanced、临时、带原因的交互偏好 |
| 稳定且可执行的偏好 | **Knowledge** | 例如温度单位、默认地点、回答风格偏好 |
| 任务 / 提醒 / 待办 | **Reminders/Cron** | 有未来动作或时间触发 |
| 项目设计 / spec / 实现状态 | **Docs/Artifacts/Code** | memory 只存"我们讨论过/为什么" |
| 瞬时信息 | **不存** | 当前天气、当前时间、实时交通 |

### 软偏好的边界

"偏好"不自动等于 memory。判断方式:

- 稳定、可执行、可更新的偏好 → **knowledge**  
  例如:"以后天气用摄氏"、"语音回答尽量短"。
- 带场景、原因、还在演变的倾向 → **memory**  
  例如:"用户最近在调试 voice latency,所以更关心短反馈和可观测性"。

如果一个 memory 里的软偏好反复出现、变得稳定,后续可以由整理流程提升成 knowledge fact。

### 项目状态的边界

对于代码/设计类项目,source of truth 应该是 docs/code/issues,不是 memory。

例子:

```text
daily briefing V1 先做 weather + calendar
```

如果已经写进设计文档,那么文档是权威来源。memory 可以保存:

```text
用户和 assistant 曾讨论 daily briefing V1 范围,倾向先做 weather + calendar,因为新闻和邮件依赖更大。
```

这样 agent 后续可以通过 memory 找回"为什么",但最终实现细节仍回到文档或代码。

---

## 4. 为什么 memory 现在鸡肋 —— 它在抢 knowledge 的活

memstore 的压缩器现在会抽"抽象事实/偏好"这类,而这些应当归 knowledge。结果:

- **和 knowledge 重复的模糊版事实**——还不如 knowledge 准/可更新;
- 语义检索泛泛召回一堆"相关但不 actionable"的叙事 → 噪音、稀释 prompt。

之前定过 source-of-truth 硬规则(typed 字段唯一权威是 knowledge),但**压缩器并没有真的
"跳过 knowledge 拥有的 predicate"**,所以重复照旧发生。

### 冲突优先级

必须写死一条规则:

```text
如果 memory 和 knowledge 冲突,永远以 knowledge 为准。
```

原因:

- knowledge 表示当前 active fact,支持 supersede/delete/confirmation。
- memory 表示历史经历,可能是旧状态、讨论过程或错误中间结论。
- memory 可以作为证据线索,但不能覆盖 typed fact。

例子:

```text
Memory: "用户曾说家在 Previous Example City"
Knowledge: place:home address.city = Example City
```

回答当前事实时用 Example City。如果用户问"以前是不是住过 Previous Example City",再把 memory 当历史线索查。

---

## 5. 怎么救:把 memory 重新瞄准到"经历/决定/线头"

不是砍掉 memory,是**重新对焦**:

1. **压缩器跳过 typed fact**:凡是能落成 knowledge predicate 的(地址/偏好/关系/生日…),
   压缩器**不再抽进 memory**,交给 knowledge。落实之前定的 source-of-truth 规则。
2. **memory 专注 knowledge 装不下的三类**:
   - **决定 + 为什么**:关于**工作/项目**的结论与理由(不是关于用户的事实);
   - **情景回忆**:"上周聊过 X"——knowledge 永远答不了"上周二聊了啥",这是 memory 独有价值;
   - **软性演变上下文**:太 nuanced、塞不进干净 predicate 的倾向/氛围。
3. **检索对症**:memory 在"需要连续性/回忆"时被用(继续昨天的事、我们之前怎么说的),
   而不是每轮泛泛注入一段"相关记忆"。

这样两者不再重叠:**能精确 typed → knowledge;是经历/决定/软上下文 → memory;都不是 → 不存。**

### Memory 的新输出形态

memory item 应该更像"工作日志/事件卡片",而不是"事实条目"。

推荐格式:

```text
[Decision] Daily briefing V1 will start with weather + calendar; news/email are later because dependencies are larger.
[Thread] User is exploring Knowledge Store boundaries and wants typed facts kept out of memstore.
[Context] User currently prefers simple V1 privacy controls before current-turn redaction.
```

不推荐:

```text
The user's home is Example City.
Baby Example's birthday is 2026-09-18.
The user asked for the weather.
```

第一条应进 knowledge;第二条是 private knowledge value;第三条低信号,通常不存。

---

## 6. 落地步骤(建议)

1. **压缩器加 predicate 过滤**:抽取时,命中 knowledge curated/learned predicate 的候选
   直接丢(或降级成"背景",不作为可读事实)。这是最直接的去重。
2. **压缩 prompt 重写**:明确指示"抽**决定/事件/线头/软上下文**,不抽可结构化的事实",
   给正反例(正:'决定先做 daily briefing';反:'用户家在 Example City' ← 这归 knowledge)。
3. **retrieval 策略**:memory 注入更克制——按 intent(回忆/连续性)触发,而非默认每轮。
4. **观测**:trace 里对比 memory 抽了什么 vs knowledge 抽了什么,确认不再重复。

---

## 7. Open question:这套压缩对新定位是否过重?

现在 memstore 是"多轮 L2 合并 + 异步压缩 + 向量检索"的重系统。**对"情景日志"这个新定位,
可能过重。** 值得单独评估更轻的方案:

- 按轮存一条 **salient 摘要**(决定/事件),语义检索,**不搞多轮 L2 合并**;
- 甚至先只保留"最近 N 条 salient 事件 + 语义检索",复杂度砍一半,看够不够用。

先不定,但重新瞄准之后,这个简化值得认真考虑。

---

## 8. 一句话总结

**Knowledge = 事实档案(能 typed 的都归它);Memory = 经历日志(决定/回忆/软上下文,
knowledge 装不下的);任务 → cron;transient → 不存。** memory 之所以鸡肋,是因为它还在抽
本该归 knowledge 的事实;让压缩器**跳过 knowledge 拥有的 predicate**、专注情景与决定,它才
重新有独立价值。
