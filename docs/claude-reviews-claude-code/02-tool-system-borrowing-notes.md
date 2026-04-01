# Tool System 借鉴笔记

状态：草稿  
日期：2026-03-31  
来源：

- `/Users/wenjielei/Projects/claw/claude-reviews-claude/architecture/zh-CN/02-tool-system.md`

目的：

- 提炼 Claude Code 工具系统中最值得借鉴的架构点
- 对照 nanobot 当前工具系统现状
- 总结哪些方向值得继续加强，哪些暂时不应照搬

## 1. 结论先行

这篇工具系统文档最重要的结论不是：

- Claude Code 有很多工具

而是：

**工具系统在它那里是一层正式的“能力边界系统”，而不是一组可调用函数。**

更具体地说，Claude Code 的工具系统同时承担了：

1. 能力建模
2. 注册与装配
3. 权限过滤
4. 执行流水线
5. 结果治理
6. 某些共享状态协同

这对 nanobot 很有借鉴价值。

## 2. Claude Code 的工具系统在做什么

从这篇文档来看，工具系统可以拆成五层。

## 2.1 统一契约层

每个工具都实现同一个大接口，不只是一个 `call()`：

- identity
- schema
- permission hooks
- behavior flags
- rendering semantics
- concurrency/read-only/destructive 属性

这意味着：

**工具是 runtime 中的正式对象，而不是“名字 + 函数指针”。**

## 2.2 注册中心层

工具先统一注册，再动态过滤，而不是一上来就把当前能用的直接散拼出来。

注册后会再经过：

- feature gate
- mode filter
- deny rules
- MCP merge

这意味着：

**先统一建模能力全集，再在装配阶段决定暴露给模型什么。**

## 2.3 装配流水线层

工具不会直接从 registry 进入 prompt。  
它们先经过多级装配过滤：

1. deny rules
2. runtime `isEnabled()`
3. mode filtering
4. MCP merge
5. stable ordering

这里一个很关键的点是：

**排序不是展示细节，而是 Prompt Cache 稳定性和成本问题。**

## 2.4 执行流水线层

从模型产出 `tool_use` 到产生副作用，不是直接调函数，而是一条正式流水线：

1. 查找工具
2. schema 校验
3. tool-specific input 校验
4. hooks
5. permission
6. 核心执行
7. post-hooks
8. 结果映射
9. 大结果治理
10. context modification

这意味着：

**工具调用是一个 runtime protocol，不是普通函数调用。**

## 2.5 共享状态层

文档里最典型的例子是：

- `FileReadTool`
- `FileEditTool`
- `FileWriteTool`

它们通过共享 `FileStateCache` 协同工作，支持：

- 去重优化
- stale write guard
- 读取后编辑的一致性检查

这说明：

**有些工具的正确性来自共享 runtime state，而不只是单个工具的局部实现。**

## 3. 对 Nanobot 的主要启发

## 3.1 Tool registry 应该继续显式化

nanobot 当前已经有：

- `/Users/wenjielei/Projects/claw/nanobot/nanobot/agent/tools/registry.py`

这是一个好起点。

但从 Claude Code 的工具系统角度看，未来还可以继续加强：

- 当前激活哪些工具
- 哪些工具被 mode 限制
- 哪些工具被 deny
- 哪些工具来自内置 vs 外部来源
- 当前 runtime 最终暴露的 tool surface 是什么

也就是说，tool registry 不只是执行入口，还应该是：

- runtime surface 的正式描述层

## 3.2 工具行为元数据值得成为一级信息

Claude Code 非常强调工具的行为属性，例如：

- 是否只读
- 是否并发安全
- 是否危险
- 是否可修改上下文

这对 nanobot 很有价值，因为它会直接影响：

- scheduler
- permission policy
- background execution
- private/isolated mode
- future sandbox planning

当前 nanobot 可以继续演化出更显式的工具元信息，例如：

- `read_only`
- `concurrency_safe`
- `destructive`
- `requires_approval`
- `context_modifying`

## 3.3 装配阶段比执行阶段更值得重视

Claude Code 的一个重要思想是：

**不该让模型看见注定不能用的工具。**

这比“让模型先调用，再在执行时拒绝”更好，因为：

- 节省 token
- 减少模型错误尝试
- 降低 permission churn
- 提升行为可预期性

对 nanobot 的现实启发：

- tool allowlist / deny rules / mode filter 应该尽量前置到装配阶段
- 后面做 private mode / isolated mode / channel-specific tool policy 时尤其重要

## 3.4 稳定排序是 runtime 经济学的一部分

这篇文档反复强调工具排序对 Prompt Cache 的影响。

对 nanobot 来说，这一点虽然现在还没那么紧急，但方向上是正确的：

- 工具池排序应该是有意识设计
- 不是 incidental behavior

以后如果：

- tools 变多
- MCP/external tool packs 增多
- prompt cache/response cache 更重要

那么稳定排序会变得很值钱。

## 3.5 ToolSearch / 延迟加载值得保留为未来方向

现在的 nanobot 不需要立刻实现这个，但这篇文档里的思想值得记住：

- 当工具很多时，不要在初始 prompt 中发送全部 schema
- 可以先暴露可发现性，再按需展开

这对未来这些方向都有帮助：

- MCP
- external tool packs
- large skill/tool ecosystems

当前建议：

- 先记作未来设计方向
- 暂时不要因此把工具系统复杂度一下抬高

## 3.6 Context-modifying tools 必须和并发模型一起设计

文档里 `contextModifier` 的点很重要：

- 某些工具不只是返回结果
- 它们会改变后续执行环境
- 这类工具如果和并发执行混用，很容易产生竞态

对 nanobot 的启发：

- 以后如果支持类似：
  - `cd`
  - active workspace switch
  - runtime mode switch
  - private mode enter/exit
- 那么要明确：
  - 这是不是 context-modifying tool
  - 它是否必须串行
  - 它影响的作用域是什么

## 3.7 文件工具协同设计特别值得学

Claude Code 的文件工具不是“读/写/改 三个独立函数”，而是一套协同系统：

- read 记录状态
- edit 检查 stale write
- write 承担全覆写

对 nanobot 的启发：

- 如果以后要加强代码编辑能力
- 那么值得认真考虑：
  - shared file-state cache
  - stale write guard
  - read/edit/write 的职责分离

## 4. Nanobot 当前已经做对的地方

## 4.1 已经有 registry 方向

nanobot 没有停留在“散函数执行”阶段，而是已经有 tool registry 的雏形。

这意味着后面继续做：

- mode-specific filtering
- metadata enrichment
- runtime surface reporting

会比较自然。

## 4.2 工具执行已经和 loop 有一定分层

当前 `AgentLoop` 不是直接把所有工具逻辑写在内部，而是通过：

- `ToolRegistry`
- tool definitions
- execution path

去做调用。

这说明 nanobot 已经具备继续向“正式工具系统”演化的结构基础。

## 4.3 已经开始重视安全和权限边界

虽然 nanobot 的工具系统还没有 Claude Code 那么厚，但：

- trust/safety/budget
- permission boundary
- sandbox discussion

这些方向已经在设计文档里占据了核心位置，这和工具系统继续演化是兼容的。

## 5. 当前最值得加强的方向

## 方向 1：把工具行为元数据补齐

目标：

- 让 runtime 更清楚知道每个工具的行为属性

建议：

1. 在现有 registry 基础上增加更正式的工具元信息
2. 先从最有用的元信息开始：
   - read-only
   - concurrency-safe
   - destructive
   - requires approval
   - context-modifying

收益：

- 后面 permission/safety/mode orchestration 会更容易

## 方向 2：明确工具装配流水线

目标：

- 让“哪些工具会暴露给模型”成为一个可调试、可解释的正式阶段

建议：

1. 明确装配时的步骤：
   - base registry
   - deny rules
   - mode filtering
   - external tool merge
   - stable ordering
2. 提供一个 runtime-visible 的 active tool manifest

收益：

- 对调试、可观测性、cache stability 都有帮助

## 方向 3：把工具执行流水线和工具实现逻辑分开

目标：

- 进一步清楚地区分：
  - 工具是什么
  - 工具怎么执行
  - 执行前后有哪些统一 pipeline

建议：

1. 把通用阶段逐步显式化：
   - input validation
   - permission
   - execution
   - post-processing
2. 避免每个工具自己偷偷各写一套

收益：

- 更利于一致性
- 更利于 policy 和 hooks

## 方向 4：把文件类工具协同当成正式问题

目标：

- 让代码编辑的安全性和一致性更强

建议：

1. 未来强化文件工具时，引入 shared file-state 思路
2. 增加 stale write guard 的概念
3. 明确 Read / Edit / Write 的职责边界

收益：

- 对真实代码修改场景很重要

## 6. 暂时不建议直接照搬的点

## 6.1 不建议现在就复制 30+ 方法的大 Tool 接口

原因：

- 现在的 nanobot 还不需要把工具接口一次性做得那么重
- 过早做大契约会带来很多样板和维护成本

更好的方式：

- 从最关键的行为元信息开始加
- 随实际需求增长

## 6.2 不建议现在就做 ToolSearch / 延迟 schema 加载

原因：

- 当前工具规模还没到非做不可的程度
- 这会引入更多 prompt/tool negotiation 复杂度

更好的方式：

- 先把 registry、metadata、assembly 做对
- 以后工具数量真的上来再做

## 6.3 不建议把 UI rendering 也一起塞进工具契约

原因：

- Claude Code 的工具契约很重，一部分是因为它深度绑定了终端 UI
- nanobot 现在更偏 backend/runtime，不应该过早把 UI concern 混进核心工具接口

## 7. 推荐借鉴顺序

如果按现实落地顺序排：

1. 工具行为元数据清晰化
2. 工具装配流水线显式化
3. 工具执行通用 pipeline 整理
4. 文件工具协同设计
5. 更晚再考虑 ToolSearch / 延迟 schema 加载

## 8. 最终判断

这篇工具系统文档对 nanobot 最重要的启发是：

1. 工具系统应该是能力边界，而不是函数列表；
2. 工具暴露给模型前的装配阶段非常重要；
3. 工具行为元数据会决定并发、安全和权限模型；
4. 工具执行应该被视为正式流水线，而不是零散实现；
5. 真正强的工具系统来自“边界设计 + 装配治理 + 执行治理”的组合。

一句话总结：

**对 nanobot 来说，最值得借鉴的不是“更多工具”，而是“更正式的工具系统边界”。**
