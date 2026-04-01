# 10 Context Assembly 借鉴笔记

状态：草稿  
日期：2026-03-31  
来源：

- `/Users/wenjielei/Projects/claw/claude-reviews-claude/architecture/zh-CN/10-context-assembly.md`

目的：

- 提炼 Claude Code 上下文装配系统中最值得借鉴的设计
- 对照 nanobot 当前 `DefaultContextAssembler` 及相关模块
- 总结哪些方向值得继续演进，哪些暂时不适合直接照搬

## 1. 结论先行

这篇文档最重要的结论不是：

- Claude Code 的 prompt 很长

而是：

**Claude Code 的 context assembly 不是“拼 prompt 字符串”，而是一个按生命周期分层、按优先级注入、按预算治理的 runtime 子系统。**

它的核心思想可以概括为：

1. system prompt 是分层 section 集合，不是一大段自由文本
2. session-level context 和 per-turn attachments 不是一回事
3. 不同上下文来源有不同的缓存和失效策略
4. 上下文组装本身是一条正式流水线

这对 nanobot 的 prompt、memory、skills、runtime metadata 注入都很有借鉴价值。

## 2. Claude Code 的 context assembly 在做什么

从这篇文档来看，Claude Code 的上下文系统可以拆成三层。

## 2.1 第一层：系统提示词

系统提示词不是一个字符串，而是有序 section 数组，包含：

- 身份
- 规则
- 工具使用说明
- 风格
- 记忆
- 环境
- 语言偏好
- MCP 指令

关键点：

- section 有明确顺序
- 静态段和动态段分开
- 不同 section 的缓存策略不同

这意味着：

**系统提示词是一个结构化对象，而不是一段难维护的文本块。**

## 2.2 第二层：用户/系统上下文

这些上下文来源于：

- CLAUDE.md 体系
- Git 状态
- 环境信息

它们的特点是：

- 生命周期通常是“每会话”
- 通过 memoize 缓存
- 发生特定事件时再失效

这意味着：

**不是所有 context 都应该每轮重算。**

## 2.3 第三层：每轮附件

每轮附件包括：

- 文件引用
- IDE 选区
- 相关记忆
- 任务/计划提醒
- hook 响应
- 技能发现
- teammate mailbox
- token/budget 信息
- deferred tools delta

这些附件的特点是：

- 每轮重新计算
- 有超时机制
- 有统一注入路径

这意味着：

**动态上下文最好作为一类正式“attachment/provider”能力统一处理，而不是零散地在各处偷偷往 prompt 里塞。**

## 3. Claude Code 中最值得借鉴的点

## 3.1 生命周期分层非常清楚

文档里最重要的设计之一，是它明确区分了：

- 会话级系统提示词
- 会话级用户/系统上下文
- 每轮附件

对 nanobot 的启发：

- 以后不要把所有 context source 都统一按“每轮重新拼一次”来对待
- 应该按生命周期区分：
  - static
  - session-level
  - turn-level

## 3.2 system prompt 是 section 集合，而不是大字符串

Claude Code 的 system prompt 是一个有顺序的 section 列表。

对 nanobot 的启发：

- 你前面提到 prompt 应该和代码分离，这个方向是对的
- 后面更进一步的目标应该是：
  - prompt content files
  - loader
  - section assembly
  - 最后再拼接成 provider 需要的格式

这会比持续在代码里维护长字符串健康很多。

## 3.3 有明确的静态/动态边界

Claude Code 明确区分：

- 静态前缀
- 动态后缀

这样做的价值在于：

- 缓存稳定
- 成本更低
- 更容易推理哪些内容真正跟会话绑定

对 nanobot 的启发：

- 以后 prompt 系统继续演化时，可以保留这个概念：
  - static identity/rules
  - workspace/session-specific sections

现在不一定立刻实现完整边界机制，但这个设计思想值得保留。

## 3.4 CLAUDE.md 系统说明“记忆注入”本身是复杂问题

这篇文档里 CLAUDE.md 那部分很有启发。

它不是简单做：

- 读一个文件
- 原样塞进 prompt

而是处理了：

- 多来源优先级
- 目录遍历
- `@include`
- 条件规则（glob gate）
- frontmatter 与注释清洗
- 截断与内容规范化

对 nanobot 的启发：

- workspace memory / instructions / skill injection 以后不应只停留在“文件内容拼接”
- 应该逐步考虑：
  - 来源优先级
  - 作用域
  - 条件激活
  - 内容清洗
  - 大小预算

## 3.5 动态附件是一个统一入口，不是许多临时 if 分支

这是这篇文档非常值得学的一点。

Claude Code 没有把：

- 文件附件
- memory 提示
- todo 提醒
- skills
- hooks
- budget 信息

拆成很多互不相关的 prompt 注入逻辑，而是走一个统一的 attachment 系统。

对 nanobot 的启发：

- 以后如果要做：
  - skill discovery
  - task reminders
  - memory hints
  - private-mode notices
  - runtime diagnostics
- 最好有一层统一的 attachment/context provider

## 3.6 上下文缓存与失效是正式设计

Claude Code 明确设计了：

- memoize
- 手动失效
- attachment timeout
- contentDiffersFromDisk

这说明：

**上下文系统不是只关心“怎么拼”，还关心“何时重算、何时复用、何时超时”。**

这对 nanobot 以后做：

- prompt loader
- workspace metadata
- memory injection
- future Git/environment context

都会很重要。

## 4. Nanobot 当前的对应结构

当前 nanobot 主要依赖：

- `/Users/wenjielei/Projects/claw/nanobot/nanobot/agent/context.py`
- `/Users/wenjielei/Projects/claw/nanobot/nanobot/agent/memory.py`
- `/Users/wenjielei/Projects/claw/nanobot/nanobot/agent/memory_planner.py`
- `/Users/wenjielei/Projects/claw/nanobot/nanobot/session/jsonl_session_store.py`

其中：

- `DefaultContextAssembler` 负责：
  - system prompt
  - bootstrap files
  - memory 注入
  - media/user content 组装
- `MemoryQueryPlanner` 决定是否扩大外部 memory 检索范围
- `FileMemoryBackend` 提供 external memory
- `SessionStore` 提供 L1 history

这说明 nanobot 已经有了一个可演化的基础，但和 Claude Code 相比，仍然偏“单个 assembler 负责大部分事情”。

## 5. 和 Claude Code 相比，Nanobot 还缺什么

## 5.1 缺生命周期意识更强的 context 分层

当前 `DefaultContextAssembler` 里：

- system prompt
- bootstrap files
- memory
- runtime metadata

都在一个模块里完成

这不是错，但还没有形成非常清晰的：

- static
- session-level
- turn-level

三级分层语义。

## 5.2 缺更正式的 prompt section 模型

当前 nanobot 的 system prompt 仍然比较接近：

- 若干段字符串拼接

而不是：

- section list
- source-aware prompt parts
- later-stage join/render

这会让 prompt 调试、缓存和后续 override 相对没那么清晰。

## 5.3 缺统一的 per-turn attachment/provider 层

当前 nanobot 的“每轮动态上下文”主要来自：

- `history`
- `current_message`
- `media`
- `external_memory`
- runtime context text block

这还没有形成一个通用 attachment provider 概念。

如果以后加入：

- skills
- reminders
- private mode markers
- budget warnings
- tool surface delta

最好不要继续塞进 `build_messages()` 的参数里。

## 5.4 缺更明确的上下文缓存与失效策略

当前 nanobot 还没有特别正式地处理：

- 哪些上下文可以跨轮缓存
- 哪些上下文必须每轮刷新
- 什么事件触发失效
- 哪些慢来源应该设置 timeout

这在当前阶段还不致命，但后面 prompt/context 复杂度一高，很容易变成维护成本。

## 6. 对 Nanobot 最现实的借鉴方向

## 方向 1：把 prompt 内容和 prompt 组装逻辑彻底分开

这和你前面已经开始做的设计方向完全一致。

建议：

1. prompt 内容外置
2. section loader 单独存在
3. assembler 只负责 orchestration
4. 使用轻量模板替换，不一开始上重模板引擎

收益：

- prompt 更好调试
- 代码更清楚
- 后面更容易支持 override

## 方向 2：正式引入 “prompt sections” 概念

建议：

1. 把 system prompt 先从“大字符串”演进成 section 集合
2. 每个 section 有：
   - 来源
   - 内容
   - maybe scope/priority
3. 最终再统一 render

收益：

- 以后做静态/动态边界更自然
- 更利于 prompt diff 和测试

## 方向 3：引入 per-turn attachment/provider 设计语言

建议：

1. 暂时不必立刻写大系统
2. 但在设计上明确：
   - 这类每轮动态注入内容不属于 `SessionStore`
   - 也不完全属于 `MemoryBackend`
   - 它们更像 attachment/context provider

收益：

- future skill/task/private mode 注入会更自然

## 方向 4：继续把 context assembly 视为资源治理问题

这意味着：

- 不是只关心 prompt 正不正确
- 还关心：
  - token
  - latency
  - cache stability
  - stale data
  - dynamic injection budget

收益：

- 这会让 nanobot 的 context layer 更接近真正可长期运行的 runtime subsystem

## 方向 5：为未来的 context caching 留清晰接口

当前不需要一次做满，但值得在设计上留出口：

- static prompt cache
- workspace metadata cache
- environment cache
- per-turn timeout-aware providers

## 7. 暂时不建议直接照搬的点

## 7.1 不建议现在就做一个 4000 行附件系统

原因：

- scope 会立刻失控
- nanobot 当前阶段更需要清晰边界，而不是巨量功能覆盖

## 7.2 不建议现在就复制 CLAUDE.md 的全部复杂加载逻辑

原因：

- 当前 nanobot 还没到多来源/多层级都必须完善的阶段
- 先把 prompt separation 和 basic scope/priority 走对更重要

## 7.3 不建议现在就做完整 prompt cache boundary 机制

原因：

- 这个思想值得保留
- 但实现优先级暂时还不如 prompt 外置和 attachment/provider 抽象

## 8. 推荐借鉴顺序

如果按现实落地顺序排：

1. prompt content / loader / assembler 分离
2. prompt sections 概念引入
3. per-turn attachment/provider 设计语言建立
4. context caching / invalidation 策略逐步补齐
5. 更晚再考虑复杂 CLAUDE.md 风格层级记忆系统

## 9. 最终判断

这篇 context assembly 文档对 nanobot 最重要的启发是：

1. 上下文装配应该被视为 runtime 核心子系统；
2. system prompt、session context、turn attachments 的生命周期必须分开；
3. prompt 内容和 prompt 组装规则应该分离；
4. 每轮动态注入最好有统一 provider/attachment 模型；
5. 上下文系统要同时关心正确性、预算、缓存和失效。

一句话总结：

**对 nanobot 来说，最值得借鉴的不是 Claude Code 具体有哪些上下文来源，而是它把“上下文装配”提升成了一套有生命周期、有预算意识、有统一注入路径的正式架构能力。**
