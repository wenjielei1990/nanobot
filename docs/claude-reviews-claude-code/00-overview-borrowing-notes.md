# Claude Code 总纲借鉴笔记

状态：草稿  
日期：2026-03-31  
来源：

- `/Users/wenjielei/Projects/claw/claude-reviews-claude/architecture/zh-CN/00-overview.md`

目的：

- 提炼 `Claude Code` 总纲中最值得借鉴的架构理念和工程模式
- 记录哪些点对 nanobot 当前阶段最有帮助
- 避免后续反复重读总纲时重复提炼

## 1. 结论先行

这篇总纲最值得借鉴的，不是某个具体功能，而是它对 **Agent runtime 的整体世界观**。

它给出的核心判断可以压缩成几句：

1. `LLM = 大脑，Harness = 身体`
2. 工具是能力边界
3. 上下文是最稀缺资源
4. 安全是地基，不是外挂
5. Agent 不是 request/response，而是循环执行系统
6. 可扩展性决定系统上限

这些理念和 nanobot 当前想做的 `agent brain backend/runtime` 是高度一致的。

## 2. 这篇总纲最值得学的是什么

## 2.1 它不是在讲“功能”，而是在讲“支柱”

总纲把 Claude Code 的能力压缩成六大支柱：

- 工具系统
- 查询循环
- 上下文管理
- 权限与安全
- 多 Agent
- Skill / Plugin

对 nanobot 当前阶段来说，最有现实价值的是前四项：

1. 查询循环
2. 工具系统
3. 上下文管理
4. 权限与安全

也就是说，后面 nanobot 的架构建设，不应该只是盯着 loop 本身，而应该继续把：

- context shaping
- tool registry / permission boundary
- memory / compaction
- runtime recovery

视为正式 runtime subsystem。

## 2.2 “Harness 是身体”这个框架非常值得保留

文档里这一点很重要：

- LLM 负责推理
- Harness 负责感知、行动、记忆、约束

这对 nanobot 的意义是：

- 我们的差异化不应只放在“换了哪个模型”
- 而应放在 runtime shell 本身：
  - memory
  - context assembly
  - permissions
  - execution modes
  - background orchestration

这和你之前一直强调“agent 的大脑才是核心”是同一条线。

## 2.3 工具系统不是插件堆积，而是能力边界

总纲里对工具系统的描述非常像一种“制度设计”：

- 工具定义能力边界
- 权限系统决定是否能用
- loop 只是在调用这些边界

对 nanobot 的启发：

- 后面继续做 tool registry 是值得的
- permission context 不应该只是散在配置里
- “模型能做什么”不应模糊地藏在 prompt 里，而要体现在显式 runtime surface 上

## 2.4 上下文管理被当成稀缺资源治理，而不是字符串拼接

这一点对 nanobot 很重要。

总纲把上下文管理讲成：

- 预算管理
- 多层压缩
- cache 稳定性
- context 退化路径

而不是“把 history 和 memory 拼起来就完了”。

这意味着：

- query 前的 preflight 以后应该被正式化
- context shaping 应该是 runtime 能力，不只是 assembler helper
- memory/compaction 不只是“功能”，而是资源治理问题

## 2.5 安全不是后加的一层，而是系统地基

总纲里有一句很好：

**权限与安全是地基，而不是天花板。**

这和 nanobot 现在的路线也很一致。

对 nanobot 的启发：

- trust/safety/budget 不该等功能都做好再补
- permission / safety policy 应该跟 tools/runtime 一起设计
- fail-closed / fail-open 的边界需要明确

## 3. 其中最值得借鉴的工程实践

总纲 §11 和 §13 提炼了很多工程模式，不是每个都适合现在的 nanobot。下面是我觉得最值得保留的几条。

## 3.1 AsyncGenerator 状态机

值得借鉴点：

- `yield` 作为统一通信协议
- 自带背压
- 自带可取消语义
- 自然适合流式输出

对 nanobot 的映射：

- 我们已经有 `runner + bus + outbound event`
- 这说明方向是对的
- 后面可以继续强化“统一消息通路”这个思想，而不是增加 side channel

## 3.2 多层压缩管道

值得借鉴点：

- 压缩不需要只有一种
- 便宜策略应该先执行
- 贵的 LLM 压缩应该后执行
- 各层最好独立可控

对 nanobot 的映射：

- 现在不要直接复制 4 层压缩
- 但可以保留这个设计原则：
  - 预算裁剪
  - session compaction
  - long-term consolidation
  - emergency degradation

## 3.3 Fail-Closed / Fail-Open 边界明确

值得借鉴点：

- 安全相关：默认拒绝
- 可用性相关：优雅降级

对 nanobot 的映射：

- tool permission、dangerous execution、privacy policy 倾向 fail-closed
- 外部服务、远程配置、非关键遥测可 fail-open

这比“统一都重试/统一都失败”更成熟。

## 3.4 错误恢复是一等公民

值得借鉴点：

- 不是哪里失败哪里补一段 if/except
- 而是有系统性的恢复矩阵

对 nanobot 的映射：

- 你们现在已经开始有：
  - provider retry
  - completion signal
  - shutdown hooks
  - memory coordinator lifecycle
- 下一步值得整理成更清楚的 runtime recovery philosophy

## 3.5 Schema 驱动注册

值得借鉴点：

- schema 不只是校验
- 还可以作为：
  - tool registration surface
  - permission binding
  - UI/transport surface

对 nanobot 的映射：

- 这支持继续做 tool registry / permission context / runtime surface report

## 3.6 Agent 分治，而不是一味压缩

值得借鉴点：

- 不是所有超大任务都靠压缩上下文解决
- 某些问题应该靠多 agent 分治

对 nanobot 的映射：

- 这是未来方向，不是当前优先级
- 但它支持你们之后做：
  - background specialists
  - coordinator/subagent
  - isolated workers

## 4. 对 Nanobot 最现实的借鉴方向

从总纲出发，我觉得对 nanobot 当前最值得落实的方向有 5 个。

## 方向 1：继续把 runtime concern 升级成正式模块

包括：

- prompt loading / assembly
- tool registry
- permission context / safety policy
- transcript/session persistence
- compaction/consolidation
- runtime modes

原则：

- 重要到会跨很多 turn 影响行为的 concern，不应该只是 utility/helper

## 方向 2：把 context 视为资源治理问题

这意味着：

- 不只是“怎样把 prompt 拼好”
- 更是“怎样在成本、token、长期记忆和检索之间分配资源”

对当前 nanobot 的含义：

- `MemoryQueryPlanner`
- `ContextAssembler`
- `SessionStore`
- `MemoryCoordinator`

后面应该更系统地朝 query preflight 方向收束

## 方向 3：继续强化 tool boundary + permission boundary

这意味着：

- runtime 里要更清楚地知道当前激活了哪些 tools
- 每种 mode 下有哪些限制
- permission policy 的边界在哪里

这和你们以后做：

- private mode
- isolated execution
- safer cron/background jobs

都直接相关。

## 方向 4：把 safety 视为架构内核，不是产品附加层

nanobot 现在已经开始朝这个方向走，这是对的。

总纲会强化这个判断：

- 安全不是“功能做完以后再补”
- 而是 runtime core 的组成部分

## 方向 5：别把所有未来能力都塞回主 loop

这是总纲给 nanobot 最实用的一条提醒。

Claude Code 看起来很强，但它真正的力量来自支柱协同，而不只是一个庞大的循环函数。

对 nanobot 的落地结论：

- `AgentLoop` 现在已经瘦下来了
- 后面不要再让它变回“所有逻辑最后都堆在里面”的地方

## 5. 暂时不建议直接照搬的点

## 5.1 不建议直接追求完整功能矩阵

总纲列出的能力很多：

- 多 agent
- plugin
- hook
- MCP
- UI
- compact
- bridge
- telemetry

这些说明架构成熟度，但不意味着 nanobot 当前就应该跟着铺满。

当前更适合：

- 先把 agent brain runtime 的骨架做对
- 再选择少数高价值方向验证

## 5.2 不建议因为总纲很完整就去做巨型核心类

总纲容易让人产生一种错觉：

- “是不是应该做一个超级中心类，把一切都收进去？”

对 nanobot 来说，这正好应该反过来理解：

- 要借鉴的是“支柱化思维”
- 不是“单点大对象”

## 5.3 不建议现在把多 Agent 排到最前

总纲里多 Agent 是很亮眼的一块，但对 nanobot 当前阶段来说：

- tool boundary
- context governance
- safety
- session/memory

这些优先级仍然更高。

## 6. 推荐借鉴顺序

如果按现实落地顺序排：

1. tool boundary / permission context 清晰化
2. prompt/context/runtime capability 模块化
3. usage / recovery / budgeting 进入 runtime 主线
4. transcript/session/memory 分离继续推进
5. 更晚一些再考虑 stronger mode separation 和 multi-agent expansion

## 7. 最终判断

这篇总纲对 nanobot 最有价值的地方，不是“告诉我们 Claude Code 有哪些功能”，而是：

1. 让我们确认 agent runtime 不是单个 loop，而是一组协同支柱；
2. 让我们确认 context、safety、tools、memory 都应该被视为一级 runtime concern；
3. 让我们确认 modular core 方向是对的，不要回退成胖核心；
4. 让我们确认后面的竞争力不在“功能数量”，而在“runtime 组织能力”。

一句话总结：

**对 nanobot 来说，这篇总纲最值得借鉴的是架构哲学和工程方法论，而不是功能清单。**
