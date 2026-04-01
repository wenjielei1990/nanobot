# Session Persistence 演进设计

状态：草稿  
日期：2026-04-01

## 背景

当前 nanobot 的默认 session 持久化由：

- `/Users/wenjielei/Projects/claw/nanobot/nanobot/session/jsonl_session_store.py`
- `/Users/wenjielei/Projects/claw/nanobot/nanobot/session/session.py`

负责。

目前的基础模型是：

1. `JsonlSessionStore.get_or_create(...)` 从单个 `.jsonl` 文件恢复整个 `Session`
2. `persist_turn_messages(...)` 把本轮新消息写入内存里的 `session.messages`
3. `save(session)` 每轮把整个 active session 文件重写
4. consolidation 推进 `last_consolidated`
5. 现在正在引入 transcript 分层，但职责边界还需要进一步明确

这套设计在早期有明显优点：

- 简单
- 可读
- 易调试
- 一份文件就能看清当前 session 快照

但随着系统开始支持：

- 长时间连续对话
- background consolidation
- future resume / replay
- per-turn memory ingest
- 更强的长期运行 assistant 场景

它的限制也越来越明显。

## 当前问题

### 1. 每轮整文件重写，写放大明显

当前 `save(session)` 的代价是 `O(session_size)`。

这意味着：

- session 越长，每轮写盘越重
- 长时间聊天会不断放大 I/O 成本
- 如果 session 真要长期运行，这个模型会越来越吃力

### 2. active state、完整历史、memory promotion 容易被混在一起

如果不显式分层，就很容易把三件事混成一个过程：

- 当前活跃 L1 state
- 完整原始历史保存
- 被 compact 内容的语义提炼

这会导致：

- session 文件语义不清
- compact 背了不该背的职责
- transcript 完整性依赖错误时机

### 3. transcript 如果只在 compact 时才写，会有 crash window

如果 transcript 只在 consolidation / compact 发生时才接住历史，
系统就会存在明显风险：

- 用户已经在 session 里聊了很多轮
- compact 还没发生
- 进程中断或 agent 崩溃
- 那么这些历史不会进入 transcript

这会直接伤到：

- replay
- resume
- inspect
- 审计

所以：

**完整历史是否保留下来，不应该依赖 compact 是否刚好发生。**

### 4. `SessionStore` 现在仍然承担了过多语义

当前 `JsonlSessionStore` 同时承担：

- active session state
- history access
- turn persistence
- consolidation cursor
- 一部分“完整历史快照”语义

这在架构上是过重的。

## 设计目标

1. 保证完整、精确的 session 历史不会因为 compact 时机而丢失
2. 让 active session 可以保持有界，不随完整历史无限增长
3. 明确区分 transcript、session、compact、memory 四层职责
4. 尽量保持 `AgentLoop` 主 contract 稳定
5. 继续采用渐进式演进，而不是一次性重写整套存储系统

## 非目标

这次设计 **不** 追求：

- 立刻替换掉 JSONL
- 现在就做复杂 transcript graph / parentUuid 链
- 一次性重写成 SQLite
- 把 loop、memory、session 全部重构一遍
- 现在就实现完整 replay UI

## 核心分层

### `Transcript`

职责：

- 完整记录 session 中的原始对话历史
- append-only
- 精确保留 raw conversation data
- 为 replay / resume / inspect / audit 提供数据源

不负责：

- prompt 裁剪
- active L1 维护
- 语义摘要
- retrieval optimization

一句话：

**Transcript 负责“如实记下”。**

### `SessionStore`

职责：

- 保存当前活跃 L1 working set
- 为当前推理提供 bounded active context
- 管理 turn persistence、history access、reset、active session lifecycle

不负责：

- 永久保存完整历史
- 长期语义提炼

一句话：

**SessionStore 负责“当前还在工作集里的精确上下文”。**

### `Compact`

职责：

- 减少 active session 中的消息数量
- 把较老的 active messages 从 L1 working set 中移走
- 控制 prompt 和 active session 的增长

不负责：

- 作为完整历史第一次落盘的时机
- 取代 transcript logging

一句话：

**Compact 负责“从工作集中移走”，不是“负责保存历史”。**

### `MemoryBackend`

职责：

- 对被 compact 掉的历史做语义提炼
- 产出长期 memory 结构
- 服务于 retrieval / memory recall

不负责：

- 保存精确原始 transcript

一句话：

**MemoryBackend 负责“提炼长期语义”，不是“保存原始历史”。**

## 正确的数据流

长期更合理的顺序应该是：

1. 新消息先进入 transcript
2. active session 维护最近、有限的 working set
3. compact 把旧的 active messages 从 session 中移走
4. memory backend 对被 compact 的内容做总结/提炼

这意味着：

**compact 和 transcript 必须解耦。**

transcript 是否完整，不应该依赖 compact 是否已经发生。

## Claude Code 对照：`session` 与 `transcript`

Claude Code 在这块的一个重要启发是：

**它没有把“当前运行态会话”与“持久化历史日志”视为同一个东西。**

### Claude Code 的 `session`

更偏：

- 当前会话身份
- 当前 runtime state
- 当前 query loop 持有的 mutable state

从高层上看，主要由：

- `QueryEngine`

这一层持有。

### Claude Code 的 `transcript`

更偏：

- append-only persisted log
- resume / replay 数据源
- 历史日志
- 元数据事件日志

从高层上看，主要由：

- `sessionStorage.ts`
- `types/logs.ts`

这一层定义和处理。

Claude Code 的重要启发不是某个具体 JSONL 技巧，而是：

**完整历史日志应该尽早、持续、append-only 地落盘，而不是等 compact 再顺手归档。**

### 对 nanobot 的直接影响

这不会推翻我们原来的大方向，但会调整优先级：

- 原先偏向“先 physical compaction，再 transcript 分层”
- 现在更合理的是：
  - **先 transcript-first**
  - 再做 physical compaction
  - 再继续强化 active session / transcript 分层

## 推荐演进路线

### Phase 1: Transcript-First Exact Logging

#### 目标

先确保：

- session 中的完整原始历史可以被精确、持续地保留下来
- transcript 的完整性不依赖 consolidation / compact 是否已经发生

#### 做法

引入或强化 transcript 层，使其成为：

- append-only exact history sink
- raw turn 的 primary durable log

推荐顺序：

1. 新的 turn messages 一旦持久化到 session，就同步 append 到 transcript
2. 长期再把 transcript 写入时机前移到“用户消息 accepted”这一刻

#### 优点

- 直接解决“完整历史可能丢失”的根问题
- 和 replay / resume / inspect 需求直接对齐
- 先把 transcript、compact、memory 三者边界立稳

#### 风险

- 如果 transcript 仍然只在 turn 结束时写，那么“用户消息已接受但 agent 尚未回复”这段 crash window 仍然存在
- 所以这一步做完后，后面仍然值得继续把 transcript write timing 前移

#### 结论

这是当前最值得优先做的一步。

### Phase 2: Physical Compaction After Consolidation

#### 目标

在 transcript 已经可靠保存完整历史的前提下，真正缩小 active session。

#### 做法

consolidation 成功后：

- 更新 `last_consolidated`
- 物理移除已 consolidation 的 active prefix
- 保存更小的 active session snapshot

#### 意义

- session 文件真正有界
- `Session` 更明确地代表 active state
- compact 的职责和 transcript logging 的职责彻底分开

#### 风险

- 需要确保 compact 前要保留的 raw history 已经可靠进入 transcript
- active session 恢复逻辑会从“完整快照”转向“working set 快照”

#### 结论

这是 transcript-first 之后最自然的第二步。

### Phase 3: 强化 Active Session / Transcript 分层

#### 目标

让这两个概念在文件布局和恢复语义上更清楚。

#### 做法

明确：

- `sessions/` 保存 active session state
- `transcripts/` 保存 append-only exact history

并允许后续补：

- transcript listing
- transcript reader
- archive index
- replay / inspect reader

#### 结论

这是值得做的第三阶段，但不一定是立刻下一步。

### Phase 4: Append-Only Active Log + Metadata Checkpoint

#### 目标

降低 active session 每轮持久化成本。

#### 做法

把当前：

- 每轮整文件重写

升级成：

- active log append-only
- metadata 单独 checkpoint

例如：

- `sessions/<key>.messages.jsonl`
- `sessions/<key>.meta.json`

#### 结论

这是很好的长期方向，但不是 transcript-first 之后最先该做的一步。

### Phase 5: Richer Resume / Replay Model

#### 目标

如果以后 nanobot 真要认真支持：

- resume
- replay
- timeline inspect
- archived session browsing

那需要把恢复模型正式化。

#### 可能方向

- transcript/index 分层
- session recovery loader
- active / transcript / metadata 三层读取路径

#### 结论

这一步应建立在前面 transcript-first 和 active/transcript 分层之后。

### Phase 6: SQLite-Backed SessionStore（可选长期方向）

#### 适用条件

只有在下面这些需求真正变强之后才值得考虑：

- 长时间常驻 assistant
- 大量 session
- 复杂 replay / eval / audit
- 需要更强索引和部分读取

#### 结论

SQLite 是强长期方案，但不是当前最该做的下一步。

## 推荐的边界划分

### `Session`

继续表示：

- 当前活跃 session state
- 当前内存中的 L1 transcript 视图

但不必强求它永远代表完整历史。

### `JsonlSessionStore`

短期继续作为默认 store。

但职责应该更明确：

- 负责 active session persistence
- 负责恢复 active state
- 负责配合 consolidation 做物理 compact

而不是继续承担“完整 transcript 永久容器”。

### `JsonlTranscriptStore`

短期如果继续走 JSONL，推荐单独作为默认 transcript 实现。

职责应该明确：

- append-only exact history
- transcript reader / replay source
- 不对内容做摘要或语义加工

而不是作为 compact 的附属副作用。

### `MemoryCoordinator`

继续负责：

- 后台 consolidation 调度

它不应该负责 transcript 的主落盘语义本身。

### `MemoryBackend`

继续负责：

- external memory
- consolidate
- ingest

不接管 session persistence，也不接管 transcript exact logging。

## 推荐先做什么

如果只选下一步最值得做的一件：

### 先做 **Phase 1: Transcript-First Exact Logging**

原因：

1. 完整历史绝不能依赖 compact 时机  
2. 这直接决定 replay / resume / inspect 的可信度  
3. 它能先把 transcript、compact、memory 三者边界立稳  
4. 在此之后，active session 才可以安心变小  

## 现在不建议做什么

1. 不建议现在就切 SQLite  
2. 不建议现在就引入复杂 transcript graph  
3. 不建议现在就把 session 拆成很多模块和事件总线  
4. 不建议让 `AgentLoop` 感知 transcript / replay 细节  

## 和已有文档的关系

这份文档和：

- `/Users/wenjielei/Projects/claw/nanobot/docs/session-persistence-optimization-design.md`

的区别是：

- `session-persistence-optimization-design.md`
  - 更偏方案对比
- 本文
  - 更偏边界定义与推荐演进顺序

## 最终结论

对 nanobot 来说，session persistence 的正确方向不是立刻“大换血”，而是：

1. 先把 transcript 变成完整、精确、append-only 的主历史落点
2. 再让 active session 安心变小
3. 再逐步把：
   - active session
   - transcript
   - metadata / recovery
   分成更清楚的层

一句话总结：

**session persistence 的下一阶段，不是重构 loop，而是把当前模型演进成“Transcript 负责完整原始历史，SessionStore 负责有界活跃状态，Compact 负责缩工作集，MemoryBackend 负责语义提炼”的体系。**
