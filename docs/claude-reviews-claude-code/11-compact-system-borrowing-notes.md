# 11 Compact System 借鉴笔记

状态：草稿  
日期：2026-03-31  
来源：

- `/Users/wenjielei/Projects/claw/claude-reviews-claude/architecture/zh-CN/11-compact-system.md`

目的：

- 提炼 Claude Code 压缩系统中最值得借鉴的设计
- 对照 nanobot 当前 `SessionStore + MemoryCoordinator + FileMemoryBackend` 体系
- 总结哪些方向值得逐步演进，哪些暂时不适合直接照搬

## 1. 结论先行

这篇文档最重要的结论不是：

- Claude Code 有一个 `/compact`

而是：

**Claude Code 的 compact system 是一个分层的上下文治理系统，而不是单一的“摘要功能”。**

它试图同时解决：

1. token 压力
2. 长会话持续运行
3. 工具结果膨胀
4. 压缩成本控制
5. 压缩失败的资源浪费
6. 压缩后运行态恢复

这和 nanobot 当前的 memory consolidation 路线相关，但不完全一样。

## 2. Claude Code 的 compact system 在做什么

从这篇文档看，它的压缩系统有三层。

## 2.1 第一层：微压缩

目标：

- 每轮精准清理旧工具结果
- 不改动太多对话结构
- 主要回收 token，而不是生成长期记忆

特征：

- 面向高频、可重现工具结果
- 有冷缓存路径和热缓存路径
- 可以做到“删除旧结果但尽量保留缓存优势”

核心思想：

**不是所有上下文都要被总结，有些上下文只需要被安全清掉。**

## 2.2 第二层：会话记忆压缩

目标：

- 不重新发起完整 LLM 摘要
- 直接利用已有的 session memory 替代旧消息

特征：

- 保留一定量最近消息
- 满足工具/思考块等 API 不变量
- 作为 full compact 之前的轻量捷径

核心思想：

**如果已有摘要/会话记忆足够，就不要每次都走最贵的压缩路径。**

## 2.3 第三层：完整压缩

目标：

- 通过 LLM 对会话做完整摘要
- 获得最高压缩率

特征：

- 有专用压缩提示词
- 有 `<analysis>` 草稿本再剥离的机制
- 压缩后会恢复重要运行态上下文
- 有 prompt-too-long 的恢复路径

核心思想：

**完整压缩是最后手段，不应成为所有 context 问题的第一反应。**

## 3. Claude Code 中最值得借鉴的点

## 3.1 多层压缩而不是单一压缩

这是最值得借鉴的第一点。

Claude Code 没有把“压缩”理解成单一机制，而是按成本和效果分层：

- 便宜、精准的清理
- 中等成本的替代
- 昂贵但高压缩率的完整摘要

对 nanobot 的启发：

- 后续 compact/memory 不该只有“consolidate 一种动作”
- 应该逐步形成：
  - token cleanup
  - session-level compact
  - long-term memory consolidation

## 3.2 工具结果治理和语义记忆治理是两类问题

Claude Code 把这两类事情分得很清楚：

- 某些内容只是大、旧、低价值、可重现
- 某些内容是真正需要进入长期语义记忆的

对 nanobot 的启发：

- 当前 `FileMemoryBackend.consolidate(...)` 还更偏“长期语义整理”
- 但以后还需要区分：
  - 哪些应该进 `MEMORY.md/HISTORY.md`
  - 哪些只是应该从活跃上下文里被清掉

这一步很关键。

## 3.3 压缩是 query preflight 的正式能力

Claude Code 的 compact system 不只是一个后台功能。  
它和 query 入口是深度耦合的：

- token warning
- auto-compact threshold
- reactive compaction
- per-turn microcompact

对 nanobot 的启发：

- 以后 compact 不应只停留在 `MemoryCoordinator` 后台归档
- 还需要考虑它在 query preflight 中的角色

## 3.4 昂贵压缩必须有熔断器

Claude Code 明确设置：

- `MAX_CONSECUTIVE_AUTOCOMPACT_FAILURES = 3`

这背后反映的是一个成熟设计原则：

**昂贵操作如果持续失败，必须停下来。**

对 nanobot 的启发：

- 当前 memory consolidation 以后也值得有类似 breaker
- 否则后台失败可能长期浪费 API 调用和资源

## 3.5 压缩后恢复语义非常重要

Claude Code 完整压缩后，不只是保留摘要，还会恢复：

- 最近读过的文件
- 活跃计划
- 已调用技能
- 延迟工具变化
- MCP 指令变化

这说明：

**压缩不是“压完就完了”，而是要保证压缩后 agent 还能继续工作。**

对 nanobot 的启发：

- 以后如果 compact 更强，必须考虑：
  - 压缩后哪些 runtime context 要被重新注入

## 3.6 Prompt-too-long 恢复是压缩系统的一部分

Claude Code 甚至把：

- 压缩请求本身过长
- API 返回 prompt-too-long

都纳入 compact system 的恢复策略。

这说明：

**压缩系统本身也要有错误恢复设计。**

## 4. 当前 Nanobot 的对应结构

当前 nanobot 主要相关模块：

- `/Users/wenjielei/Projects/claw/nanobot/nanobot/agent/memory_coordinator.py`
- `/Users/wenjielei/Projects/claw/nanobot/nanobot/agent/memory.py`
- `/Users/wenjielei/Projects/claw/nanobot/nanobot/session/jsonl_session_store.py`
- `/Users/wenjielei/Projects/claw/nanobot/nanobot/agent/loop.py`

当前主要行为是：

1. 每轮由 `SessionStore` 保存原始 L1 消息
2. `MemoryCoordinator.maybe_trigger_consolidation(...)` 根据 unconsolidated count 后台触发 consolidation
3. `FileMemoryBackend.consolidate(...)` 通过 LLM 调用 `save_memory`
4. `SessionStore.apply_consolidation_result(...)` 更新 `last_consolidated`
5. 后续 prompt 只取未 consolidation 的 session history

这意味着当前 nanobot 更像：

**长期记忆归档系统**

而 Claude Code 的 compact system 更像：

**多层上下文治理系统**

## 5. 和 Claude Code 相比，Nanobot 还缺什么

## 5.1 缺“微压缩”这一层

当前 nanobot 没有专门治理：

- 大量旧工具输出
- 低价值但高 token 占用内容

也就是说，当前系统还没有：

- 轻量 token 回收层

## 5.2 缺“session memory compact”这一层

当前 nanobot 也还没有：

- 利用已有 summary/memory 快速替代旧消息
- 作为 full consolidation 之前的轻量捷径

## 5.3 compact 和 query preflight 还没有真正打通

现在 `MemoryCoordinator` 主要是后台做 archival。  
相对 Claude Code 来说，还缺：

- query 前 compact governance
- token pressure 驱动的即时降载策略

## 5.4 缺压缩后的恢复语义

当前 consolidation 后，nanobot 主要是：

- `MEMORY.md/HISTORY.md` 更新
- `last_consolidated` 更新

还没有专门恢复：

- recent important files
- active task state
- invoked skill/runtime hints

## 5.5 缺压缩失败的 breaker

当前 memory consolidation 失败会记录日志，但还没有更正式的：

- 连续失败计数
- breaker
- 暂停重试

## 6. 对 Nanobot 最现实的借鉴方向

## 方向 1：把 compact 和 memory consolidation 区分开

这是最重要的一条。

建议：

1. 不要把所有“上下文减负”都理解成长期记忆 consolidation
2. 至少在设计上区分：
   - token cleanup / compact
   - long-term memory promotion

收益：

- 后面设计会更清楚
- memory backend 不会被迫承担所有上下文治理责任

## 方向 2：逐步形成多层 compact 观

不用一次做满三层，但可以形成路线：

1. 轻量工具结果治理
2. session-level compact
3. full memory consolidation

收益：

- 不会一遇到 context 变大就只能走最昂贵路径

## 方向 3：把 compact 纳入 query preflight 设计语言

建议：

- 以后在 `AgentLoop` 之外，逐步形成更正式的 query preflight 阶段
- compact 可以成为其中一个 runtime capability

收益：

- 更贴近真正长期运行的 agent runtime

## 方向 4：给昂贵压缩操作加 breaker

建议：

- 后续为 `MemoryCoordinator` 或 future compaction manager 增加：
  - 连续失败计数
  - breaker
  - 冷却期

收益：

- 避免后台长期无效地浪费模型调用

## 方向 5：提前思考“压缩后保留什么”

建议：

- 以后 compact 变强时，提前定义：
  - recent file context
  - active task state
  - skill/runtime notes
  - temporary execution context

哪些是压缩后还必须继续带着走的。

## 7. 暂时不建议直接照搬的点

## 7.1 不建议现在就复制完整三层 compact 系统

原因：

- scope 太大
- 当前 nanobot 的上下文治理还没复杂到需要完整照搬

## 7.2 不建议现在就做 API-side cache-edit 微压缩

原因：

- 这是非常成熟后期的优化
- 当前 nanobot 更需要先把架构层次想清楚

## 7.3 不建议现在就重写现有 memory consolidation

原因：

- 当前 consolidation 方向本身是有价值的
- 更好的做法是在它上面补“compact”层，而不是推倒重来

## 8. 推荐借鉴顺序

如果按现实落地顺序排：

1. 在设计上先明确 compact 与 memory consolidation 的区别
2. 先引入轻量 token cleanup 的概念
3. 逐步把 compact 纳入 query preflight 语义
4. 再考虑更完整的 session-level compact
5. 更晚才考虑更接近 Claude Code 的完整多层系统

## 9. 最终判断

这篇 compact system 文档对 nanobot 最重要的启发是：

1. 压缩不是单一功能，而是分层上下文治理；
2. 工具结果治理和长期语义记忆是不同问题；
3. 昂贵压缩需要阈值、恢复和 breaker；
4. compact 应该逐步靠近 query preflight，而不是只做后台归档；
5. 压缩后的运行态恢复必须提前设计。

一句话总结：

**对 nanobot 来说，最值得借鉴的不是 Claude Code 压缩系统的复杂度，而是它把“上下文减负”设计成了一套分层、成本敏感、恢复友好的 runtime 机制。**
