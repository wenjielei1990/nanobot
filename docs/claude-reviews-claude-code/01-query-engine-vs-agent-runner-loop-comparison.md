# QueryEngine / query.ts 与 nanobot AgentRunner / AgentLoop 对比

## 目标

这份文档只回答一个问题：

- Claude Code 的 `QueryEngine.ts` 和 `query.ts`，与 nanobot 当前的 `AgentRunner` / `AgentLoop` 在架构上如何对应
- 双方各自的优势和短板是什么
- nanobot 接下来更适合怎么演进

不讨论 Claude Code 全局架构，只聚焦这两个核心运行时文件。

## 高层映射

### Claude Code

- `QueryEngine.ts`
  - 会话级 runtime shell
  - 持有 conversation state
  - 处理 turn 进入主循环前的预处理、持久化、状态追踪
  - 调用 `query(...)`

- `query.ts`
  - 单轮 query state machine
  - 管理模型调用、tool loop、streaming、recovery、compaction、turn-level transitions

### nanobot

- `AgentRunner`
  - 外层运行时入口
  - 管理 dispatch、session lock、direct path、completion signal、shutdown

- `AgentLoop`
  - 单轮消息处理主循环
  - 管理 context assembly、LLM/tool loop、session persistence、memory retrieval、consolidation trigger

- 配套 contracts
  - `SessionStore`
  - `MemoryBackend`
  - `MemoryQueryPlanner`
  - `ContextAssembler`
  - `MemoryCoordinator`

### 对应关系

| Claude Code | nanobot | 说明 |
| --- | --- | --- |
| `QueryEngine.ts` | `AgentRunner` + 一部分 conversation runtime shell | 都更偏会话级协调层 |
| `query.ts` | `AgentLoop` | 都更偏单轮状态机 |
| transcript/session persistence | `SessionStore` | nanobot 拆得更模块化 |
| memory/context shaping | `MemoryBackend` + `MemoryQueryPlanner` + `ContextAssembler` | nanobot 拆得更细 |
| compact/recovery pipeline | `MemoryCoordinator` + loop 内少量 retry/guard | nanobot 目前明显更轻 |

## Claude Code 这套设计的优势

### 1. 会话级与单轮级边界清楚

`QueryEngine.ts` 和 `query.ts` 的切分很自然：

- 会话级状态放在 `QueryEngine`
- 每轮迭代复杂度放在 `query.ts`

这个边界清楚以后：

- 长时状态不容易散落
- 单轮循环更像真正的 state machine
- 恢复、resume、usage tracking 这些外围能力有归属

### 2. query preflight 很成熟

`query.ts` 在真正 call model 前，有完整的治理流水线：

- tool result budget
- snip
- microcompact
- context collapse
- autocompact

这说明它不是“拿到 messages 直接发模型”，而是先做 token 和上下文治理。

### 3. transcript persistence 时机设计很好

用户消息在进入主 query loop 前就先写 transcript，这样即使模型还没回复、进程被杀掉，也能 resume。

这是一个很成熟的运行时设计点。

### 4. streaming 和 tool orchestration 集成度高

`query.ts` 不是“模型先跑完，再执行工具”，而是：

- streaming assistant output
- tool use detection
- tool execution
- fallback / tombstone / retry

全部在同一条受控链路里。

### 5. message normalization 是正式层

它明确区分：

- 内部 message representation
- 发给 API 的 normalized messages

这让缓存、一致性、stream repair 更可控。

## Claude Code 这套设计的短板

### 1. `QueryEngine.ts` 很厚

它虽然边界正确，但承载了很多职责：

- prompt parts
- session/transcript
- app state
- plugin/skills preload
- permission denial tracking
- usage tracking
- query orchestration

这会带来一个问题：

- 中心对象太强
- 可替换性下降
- 长期容易继续膨胀

### 2. `query.ts` 复杂度很高

它已经不仅是一个 loop，而是：

- compact runtime
- tool runtime
- fallback runtime
- overflow recovery runtime

这种设计功能很强，但维护门槛也高。

### 3. 很多能力是“大内核式”集成

优点是统一，缺点是：

- 很难局部替换
- 很难只接入其中一个 subsystem
- 更适合成熟产品，不太适合快速演化期

## nanobot 当前设计的优势

### 1. 模块化更强

nanobot 当前把关键职责拆成了 contracts：

- `SessionStore`
- `MemoryBackend`
- `MemoryQueryPlanner`
- `ContextAssembler`
- `MemoryCoordinator`

这比 Claude Code 的大对象更利于演化。

### 2. `AgentLoop` 已经明显瘦身

最近这轮重构后，`AgentLoop` 更像 orchestration shell，而不是“一切都在里面”。

这是很大的优点，应该保持。

### 3. conversation/runtime shell 没有过度膨胀

`AgentRunner` 现在主要还是：

- dispatch
- session lock
- completion signal
- shutdown

它没有吞下太多业务逻辑。

### 4. memory 体系的扩展性更好

虽然当前能力还没 Claude Code 那么成熟，但架构上已经预留了更好的演进路径：

- `MemoryBackend`
- `MemoryQueryPlanner`
- `MemoryCoordinator`

这让 nanobot 更容易接：

- per-turn ingest
- alternative memory backends
- private mode memory policy

## nanobot 当前设计的短板

### 1. query-time preflight 还不够正式

现在 nanobot 已经有：

- memory planning
- context assembly
- consolidation

但还没有像 Claude Code 那样，把“query 前治理”做成明确的统一流水线。

### 2. transcript / session persistence 还比较早期

当前 session store 还是：

- JSONL
- 每轮整文件重写
- 以对象快照为中心

这和 Claude Code 的 append-only event-log 模型相比，长期扩展性弱一些。

### 3. message normalization 还不够显式

我们已经有：

- transport event mapping
- context assembly
- persistence sanitization

但还没有一个像 `normalizeMessagesForAPI()` 那么明确的“API 线格式转换层”。

### 4. compact / context governance 还偏轻

当前 nanobot 的 consolidation 更像：

- 长期记忆整理

而不是：

- query-time token reclaim
- multi-layer compact pipeline

## 谁更适合当前阶段

如果目标是“成熟产品 runtime”：

- Claude Code 这套更完整

如果目标是“继续演化一个 agent brain runtime skeleton”：

- nanobot 当前这套更灵活

也就是说：

- Claude Code 更像成熟的大内核
- nanobot 更像干净的模块化底座

## nanobot 不该怎么改

### 1. 不要为了对齐 Claude Code，做一个更胖的 `QueryEngine` 等价物

不要把现在已经拆开的：

- runner
- loop
- session store
- memory backend
- context assembler

重新收回一个巨型 conversation engine。

### 2. 不要一下子复制完整 compact pipeline

Claude Code 的 compact 系统很强，但过重。

nanobot 更适合渐进式地补：

- lightweight preflight
- tool result cleanup
- compact breaker

### 3. 不要让 `AgentLoop` 再次变胖

这是最重要的一条。

Claude Code 值得借鉴的是边界，不是它的体量。

## nanobot 更适合怎么改

### 建议 1：补一个正式的 query preflight pipeline

不是重写 `AgentLoop`，而是在它前面或内部显式分阶段：

1. history load
2. memory plan
3. memory fetch
4. context shaping
5. lightweight context cleanup
6. model/tool loop

先从轻量版本开始，不要一次做成复杂 compact 系统。

### 建议 2：把 message normalization 再明确一层

建议增加一个正式层，专门负责：

- internal runtime messages
- API request messages
- persisted session entries
- transport outbound messages

这样以后：

- multimodal
- tool_use/tool_result
- cache-friendly formatting
- structured output

都会更稳。

### 建议 3：把 session persistence 往 append-only 或 compacted append 演进

Claude Code 在这方面明显更成熟。

nanobot 不必照搬 parent-UUID 链，但可以逐步演进：

1. physical compaction
2. append-only JSONL
3. listing/restore 分离

### 建议 4：让 conversation runtime 的“会话级职责”更明确

这不意味着新增大类，而是建议在现有边界上明确：

- 哪些是 `AgentRunner` 的职责
- 哪些是 `SessionStore` 的职责
- 哪些是 `MemoryCoordinator` 的职责
- 哪些是 `AgentLoop` 的职责

目标不是集中，而是避免漂移。

### 建议 5：保留 nanobot 的模块化优势

最重要的是：

- 不要追求 1:1 模仿
- 要借鉴 Claude Code 已验证过的 runtime 观念
- 但继续用 nanobot 现在的 contract-based 方式去实现

## 建议优先级

### 第一优先级

- query preflight pipeline
- message normalization layer

### 第二优先级

- session persistence 演进
- compact / cleanup 的更清晰分层

### 第三优先级

- 再看是否需要更强的 conversation runtime shell

## 最终判断

Claude Code 这两个文件最值得借鉴的，是以下三件事：

- 会话级 shell 和单轮 loop 的边界
- query 前上下文治理的严肃程度
- transcript / normalization / recovery 作为正式 runtime subsystem 的意识

nanobot 当前的优势是：

- 模块化更强
- 主干更干净
- 更适合继续演化

所以最合理的方向不是“向 Claude Code 收敛成大内核”，而是：

**在保持 nanobot 当前模块化结构的前提下，吸收 Claude Code 在 query preflight、message normalization、session persistence 和 runtime recovery 上更成熟的工程实践。**
