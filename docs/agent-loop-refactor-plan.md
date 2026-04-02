# AgentLoop 进一步重构与优化计划 (AgentLoop Refactor Plan)

Status: Draft  
Purpose: 规划针对 `AgentLoop` 职责过重、代码耦合度高的问题，将其进一步剥离和精简，使其成为一个纯粹的“推演编排引擎（Orchestrator）”。
Target File: `nanobot/agent/loop.py`

## 1. 背景与现状

在初期的 `模块化核心架构 (Modular Core Architecture)` 重构中，`AgentLoop` 已经成功剥离了记忆引擎 (`MemoryBackend`)、上下文组装 (`ContextAssembler`) 以及 Session 状态管理 (`SessionStore`)。

然而，当前的 `AgentLoop` 仍然承担了过多非核心逻辑，包含了硬编码的指令拦截、特定工具的实例化、系统级并发控制等，导致自身行数膨胀，且职责不够单一。违背了控制反转（IoC）和单一职责原则。

## 2. 优化方向与子任务划分

为了让 `AgentLoop` 只专注于核心意图：**收集上下文 -> 访问LLM -> [执行Tool -> 访问LLM] -> 抛出响应**，我们需要从以下五个方向抽取职责：

### 2.1 指令路由与中间件拦截 (Command Router / Middleware)
**现状：** `_process_message` 中直接书写了 `if cmd == "/new": ...` 和 `if cmd == "/help": ...`。它甚至硬编码了 `msg.channel == "system"` 的绕过逻辑。  
**目标：**
* 引入一套 `CommandRouter` 或基于中间件的预处理机制。
* 所有的系统命令（斜杠命令）、特殊消息拦截应当在 `AgentLoop` 启动实际推演之前被处理。
* 抽离对应的 Handler，让外部能够随时添加如 `/clear`, `/status` 等命令，而无需修改 `AgentLoop`。

### 2.2 工具注册解耦 (Tool Registry / Provider Factory)
**现状：** `_register_default_tools()` 方法硬依赖了各种具体工具（如 `ReadFileTool`, `ExecTool`, `WebSearchTool`, `CronTool` 等），并在其内部进行实例化。  
**目标：**
* `AgentLoop` 只接收一个配置好或已注入好依赖的 `ToolRegistry`。
* 外部（如 App Initialization / Factory）负责根据环境准备工具并注册到 Registry 中再注入给 `AgentLoop`。
* 做到 `AgentLoop` 对具体工具有什么、如何构造（比如 `restrict_to_workspace` 的设置）一无所知。

### 2.3 MCP 生命周期管理下沉 (MCP Lifecycle Exporter)
**现状：** 对于 MCP 服务器的管理 (`_connect_mcp`, `close_mcp`, `AsyncExitStack`) 散落在 `AgentLoop` 的循环内外。  
**目标：**
* MCP 服务器本质上属于“工具提供方”(Tool Provider)。
* 应当将其生命周期管理封装在一个专用的 `McpToolProvider` / `ExtensionManager` 组件中。
* 外部组件负责在系统启动和关闭时管理资源，`AgentLoop` 完全无需包含 `mcp_servers` 的维护代码。

### 2.4 并发控制与任务调度 (Concurrency & Task Scheduler)
**现状：**
* 在 AgentLoop 内部手动管理了针对并发的属性：`_active_tasks`，`_consolidation_tasks`，`_consolidating` 集合，以及细粒度的锁 `_consolidation_locks`。
* **严重瓶颈：** 当前存在一个全局的 `self._processing_lock`，导致所有会话 (Session) 的大模型推理和工具执行被完全串行化（并发度受限于 1）。这最初是为了避免“因为 Tool 实例在 AgentLoop 中是全局单例，并发执行会导致内部状态（如发信目标 channel/chat_id）脏写”而引入的补丁措施。
* **生命周期漏洞：** `AgentLoop.stop()` 目前形同虚设，仅改变了循环状态位，并不会 `cancel` 真正正在运行的 `_active_tasks` 异步推理任务，也没有级联关闭 `SubagentManager` 进程池，导致程序关闭时极易引发“Task was destroyed but it is pending”等后台任务泄漏报错。
**目标：**
* **释放完全并发，将全局锁降级为“会话锁 (Session Lock)”：** 仅保证同一个会话（用户）的消息严格按顺序队列处理，不同会话之间的交互完全并行。
* **重构上下文注入模式 (Stateless Tools)：** 摒弃目前调用 `_set_tool_context()` 修改单一实例状态的做法，改为在调用工具（如 MessageTool 执行）前，将上下文参数动态传入，或者借助 `contextvars` 隔离不同执行协程的上下文。
* 将上述所有涉及协程调度、会话锁、中止管理 (`/stop`) 的代码从 AgentLoop 中抽离，委托给专门的 `TaskRunner` 系统进行管理。
* 完善 `AgentLoop` 的优雅退出机制：在 `stop()` 方法内加入针对 `self._active_tasks` 的严格生命周期拦截（`task.cancel()`）与级联清理。

### 2.5 响应清洗层 / LLM 异常处理 (Response Sanitizer / Evaluator)
**现状：** `_strip_think` 这类去除特定 LLM 思考过程 `<think>` 标签的代码被直接嵌在 Loop 内；应对特定 Finish Reason 也是随意硬编码。  
**目标：**
* 将该部分抽取到 `LLMProvider` 端，或者作为一个 `ResponseSanitizer` 服务。模型自身的特殊结构应该在下层就被抹平。
* `AgentLoop` 收到的应该是已被解析、清洗完的标准化回复内容。

### 2.6 附加代码净化目标 (Additional Code Sanitization Targets)
在推进并发锁等核心重构之余，`AgentLoop` 仍然存在一些明显的过程性冗余代码，可以作为日常卫生的优化补充：
* **记忆合并逻辑调度 (Background Consolidation) 外迁：**
  * **现状：** 在 `_process_message` 的尾部，`AgentLoop` 亲自判断 `unconsolidated >= self.memory_window`，并自己维护了 `_consolidating` 状态集合与并发控制锁。
  * **目标：** 将合并时机的判断、以及管理后台异步合并协程池的脏活全数下放至 `SessionStore`（或专门的 `MemoryCoordinator`）中，让 AgentLoop 对“记忆是怎么默默被修剪的”一无所知。
* **“System Channel” 的硬编码特判降级 / 代码去重：**
  * **现状：** `_process_message` 顶端用近 30 行特判了 `msg.channel == "system"`，完全复制了一遍下方的推理核心流程，仅仅为了绕开打字进度条和特定回调。
  * **目标：** 统一主信道推演逻辑，合并这两坨重复的代码路径，仅提供像 `silent=True` 这样的参数跳过渲染上报即可。
* **UI 排版与展现逻辑下沉：**
  * **现状：** `AgentLoop` 内部拥有如 `_tool_hint` 这种纯粹拼凑 `web_search("query...")` 样式的 UI 字符串处理器。
  * **目标：** 将前端格式化任务剥离出推理内核，转移给 `MessageBus` 发送前的装饰器或是专门的 `utils.formatting` 处理。

### 2.7 当前阶段新增收尾任务 (Current Follow-up Tasks)
在主干重构基本完成后，当前更值得推进的是一批“小而关键”的生命周期与边界收尾任务：

* **MemoryCoordinator 生命周期补完：**
  * **现状：** `MemoryCoordinator` 已经托管后台 consolidation task，但缺少明确的 `shutdown/cancel` 入口；`AgentRunner.stop()` 只能取消前台消息任务，无法统一收口后台 consolidation 协程。
  * **目标：** 为 `MemoryCoordinator` 增加清晰的 `stop()/close()` 语义，并接入 CLI/serve 的退出路径，避免后台 task 泄漏。
* **`AgentRunner.process_direct()` 的使用边界收紧：**
  * **现状：** 外部仍可直接调用 `AgentLoop.process_direct()` 风格的旧入口，容易绕开 `AgentRunner` 的完整调度语义。
  * **目标：** 进一步强调并统一 `AgentRunner.process_direct()` 作为唯一的 direct entrypoint，必要时逐步将 loop 侧旧入口降级为内部/测试用途。
* **CLI completion signal 显式化：**
  * **现状：** 交互式 CLI 目前通过发布一个空 `OutboundMessage` 来表示“本轮已结束但没有正文输出”，这是 transport-specific 的隐式约定。
  * **目标：** 未来引入显式 completion/no-op 语义，避免继续依赖 `channel == "cli"` 的特殊分支。
* **CLI / serve runtime wiring 去重：**
  * **现状：** `nanobot agent` 与 `nanobot serve` 中存在大段重复的 runtime 组装代码（provider、tools、subagents、mcp_manager、runner）。
  * **目标：** 抽取统一的 runtime builder / factory，减少初始化路径漂移。

### 2.8 下一阶段能力化任务 (Next-Phase Runtime Tasks)
在当前这轮 runner / loop / session / transcript 重构基本收口后，后续更值得投入的将不再是“继续拆主干”，而是补齐框架闭环与可观测性：

* **Transcript-backed recovery：**
  * **现状：** 目前 `TranscriptStore` 已经成为完整原始历史的精确日志，`SessionStore` 则收敛成 active checkpoint；但在 checkpoint 丢失、过旧、或中途崩溃时，系统还缺少一个从 transcript 重建 active session 的明确恢复路径。
  * **目标：** 设计并实现 “snapshot-first, transcript-backed recovery”：
    * 优先从 session checkpoint 恢复 active state；
    * 在必要时回退到 transcript 重建最近 working set；
    * 为未来的 `resume` / crash recovery 打下完整闭环。

* **Preflight observability / tracing：**
  * **现状：** `QueryPreflightPipeline` 已经被显式化，但目前它的运行结果主要停留在内部对象中，缺少统一的 trace / log / timing 观测面。
  * **目标：** 为 preflight 各 stage 提供更清楚的观测能力，包括但不限于：
    * stage timing
    * history count
    * memory query mode
    * external memory count
    * runtime message count
    这样未来接入 compact hint、budget guard、retrieval fallback 时不会变成黑盒。

* **Prompt 内容外置：**
  * **现状：** `DefaultContextAssembler` 的职责边界已经比较清楚，但 prompt 的大段静态文本仍然嵌在代码中，不利于高频 prompt 调试和版本化。
  * **目标：** 将 prompt 内容从 assembler 代码中分离出去，保留 `ContextAssembler` 只负责：
    * section orchestration
    * variable injection
    * runtime context assembly
    以便后续更容易迭代系统提示词和风格策略。

* **Dispatcher 内部语义统一：**
  * **现状：** 主干输入/输出目前已经统一到 `RuntimeRequest` / `RuntimeEvent`，但 `CommandDispatcher` 仍然直接返回 `OutboundMessage`，导致内部层和外层协议层在 command path 上仍有一处未完全对齐。
  * **目标：** 视需要逐步让 dispatcher 也返回内部事件语义，再由 runner 统一转换到 `OutboundMessage`，从而让整条内部主路径彻底与 transport envelope 解耦。

## 3. 预期收益与验收

**完成后预期的架构表现：**
1. `nanobot/agent/loop.py` 代码行数将大幅下降（预计可缩减至目前的 50% 以内）。
2. 在测试环境（Mock 模式下）可以通过简单注入直接启动纯粹的推演循环，无需刻意绕开真实的文件系统和子进程工具。
3. `AgentLoop` 将稳定收敛，日后无论是引入新的平台适配还是引入新的核心能力，几乎不需要再改动该文件。

## 4. 推荐的实施顺序 (Execution Sequence)

这是一个遵循“由外及内，先解耦后改机制”的最佳排期方案：

**第一阶段：工具与外部依赖剥离 (最容易，效果最明显)**
* **Step 1: [2.2] 工具注册解耦 (Tool Registry Factory)**
  * **原因：** AgentLoop 目前是工具实例化的“万恶之源”。把这部分改成外部依赖注入（DI），不仅瞬间清理了大量 `import` 和初始化代码，更是为后续重构（尤其是无状态工具）铺平了前提。
* **Step 2: [2.3] MCP 生命周期管理下沉 (MCP Lifecycle Exporter)**
  * **原因：** MCP 说到底只是动态拉取的外部工具。既然基础工具已经被抽离出去了，管理 MCP 的开启/关闭逻辑自然也应该顺势移走。做完这一步，AgentLoop 就再也不用关心外部进程死活了。

**第二阶段：主循环逻辑流清理 (中等难度)**
* **Step 3: [2.1] 指令路由与中间件拦截 (Command Router)**
  * **原因：** 工具清干净后，`_process_message` 中最碍眼的只剩下对 `/new`、`/help` 和 `system` 系统消息的特判。把它们向上提取一层到专门的 Router 中，让传入 AgentLoop 的消息纯粹就是需要交给 LLM 思考的消息。
* **Step 4: [2.5] 响应清洗层 / LLM 异常处理 (Response Sanitizer)**
  * **原因：** 整理大模型的返回物。把清除 `<think>` 标签和模型特有异常的代码向底层推给 `LLMProvider`。到这一步，AgentLoop 内部已经是一块“净土”了。

**第三阶段：深水区并发机制重构 (难度最高，收益最大)**
* **Step 5: [2.4] 并发控制与任务调度 (Concurrency / Session Locks)**
  * **原因：** 把最难的并发控制留到最后。因为只有当你完成了 Step 1 (解决工具注入) 和 Step 3 (剥离了系统特殊消息) 时，你才能轻松且放心地将 Tool 改为“无状态传参 (Stateless)”，从而大胆地把全局互斥锁 `_processing_lock` 拆分为多会话级的 `Session_Lock`，并彻底外置任务管理池。如果在代码一团乱麻的时候改并发，非常容易引起难以复现的时序 Bug。

**第四阶段：运行时生命周期收尾 (低风险，高稳定性收益)**
* **Step 6: [2.7] MemoryCoordinator 生命周期补完**
  * **原因：** 这是当前最直接影响稳定退出和后台 task 管理的问题，收益高、改动面相对可控。
* **Step 7: [2.7] CLI completion signal 显式化**
  * **原因：** 在 runner/loop 边界基本稳定后，再清理 transport-specific completion 约定更安全。
* **Step 8: [2.7] Runtime wiring 去重**
  * **原因：** 当主要组件边界稳定后，再抽统一 builder/factory 更容易避免反复返工。

---

## 5. 详细实现方案：Step 2.4 (并发控制与 Stateless Tools)

为了彻底消灭 `AgentLoop` 中的全局堵塞锁，并解决核心组件的“跨会话数据泄漏（窜信）”痛点，我们采取以下三大维度的重构：

### 5.1 引入协程上下文隔离 (Context Variables)
利用 Python 原生的线程/协程安全对象 `ContextVar`，替代过去贯穿各组件的不良状态。

*   **新增 `nanobot/agent/context_vars.py`**:
    存储当前执行线程/协程的环境变量。
    ```python
    from contextvars import ContextVar

    ctx_channel: ContextVar[str] = ContextVar("ctx_channel", default="cli")
    ctx_chat_id: ContextVar[str] = ContextVar("ctx_chat_id", default="direct")
    ctx_msg_sent_in_turn: ContextVar[bool] = ContextVar("ctx_msg_sent_in_turn", default=False)
    ```

### 5.2 工具类的无状态化改造 (Stateless Tools)
过去 `AgentLoop._process_message` 会在开始前暴力修改 `MessageTool`、`SpawnTool` 等单例的内部变量，这种做法在多用户并发时会导致毁灭性的交叉覆写。

*   **删除全局修改：** `AgentLoop` 中彻底删去 `self._set_tool_context(channel, chat_id)`。
*   **工具逻辑改造：** 在 `nanobot/agent/tools/message.py`、`spawn.py` 和 `cron.py` 内部：
    * 删去 `set_context` 方法与类实例（`self.xxx`）属性绑定。
    * 在它们需要往总线（Bus）发消息或触发子代理时，动态通过 `ctx_channel.get()` 和 `ctx_chat_id.get()` 读取目标目的地。
  
### 5.3 并发保护与全局锁拆散 (Session-Level Concurrency Locks)
在工具变成无安全隐患的无状态服务后，我们终于可以打破全局排队的魔咒。

*   **废除全局锁：** 删除 `AgentLoop._processing_lock`。
*   **分配精准会话锁：** 在 `Dispatch` 或 `Process Message` 阶段，按用户或会话引入安全的细粒度互斥锁（例如依靠 `SessionStore` 维护一个按需生成的 `weakref.WeakValueDictionary` 锁池，或者通过哈希表管理每个 `session_key` 的锁）。
*   **锁内下发 Context：**
    ```python
    session_lock = self._get_session_lock(msg.session_key)
    async with session_lock:
        # 在这把只防本用户的安全锁内，把当前执行协程打上属于他的印记
        ctx_channel.set(msg.channel)
        ctx_chat_id.set(msg.chat_id)
        ctx_msg_sent_in_turn.set(False)

        # 全速并发执行！
        response = await self._process_message(...)
    ```
