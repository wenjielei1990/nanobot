# 核心剥离与并发重生 (Core Runner & Concurrency Rebirth)

**Status:** Draft / Proposed
**Target Files:** `nanobot/agent/loop.py`, `nanobot/agent/runner.py`, `nanobot/agent/context_vars.py`, `nanobot/cli/commands.py`

## 1. 痛点回顾
当前 `AgentLoop` (位于 `nanobot/agent/loop.py`) 承担了过多非推理职责，导致内部存在一个巨大的全局串行锁 `_processing_lock`，且函数嵌套过深 (`run` -> `_dispatch` -> `_process_message` -> `_run_agent_loop`)。这导致：
1. **多会话并发受阻**：所有用户的请求因为 `_processing_lock` 被排成单线程。
2. **生命周期脆弱**：`/stop` 和程序退出时，后台的大模型请求和挂载的 Subagent 任务得不到及时的 `cancel()`。
3. **工具存在脏写隐患**：Tools（如 `MessageTool`）作为全局单例，其发送信道（channel/chat_id）在执行前被粗暴修改，阻碍了真正的并发。

## 2. 架构重构蓝图

我们将 `AgentLoop` 作为“核心大脑”完全剥离出来，并将外部的 I/O、并发锁、命令调度等职责向上提拔给全新的 `AgentRunner`。

### Phase 1: ContextVars 状态隔离 (Stateless Tools)
**目标文件**: `nanobot/agent/context_vars.py`, `nanobot/agent/tools/message.py`
为了能在多并发下安全执行全局单例的 Tool，我们采用 Python 的 `contextvars`。
*   **动作 1**：创建 `context_vars.py`，定义独立于协程上下文的变量：
    ```python
    from contextvars import ContextVar
    ctx_channel: ContextVar[str] = ContextVar("ctx_channel", default="cli")
    ctx_chat_id: ContextVar[str] = ContextVar("ctx_chat_id", default="direct")
    ctx_msg_sent_in_turn: ContextVar[bool] = ContextVar("ctx_msg_sent_in_turn", default=False)
    ```
*   **动作 2**：改造 `MessageTool`、`SpawnTool` 等：删除原先的 `set_context` 和私有状态 `self._channel`，在发送时直接实时读取 `ctx_channel.get()`。使得所有的 Tool 彻底变成无状态 (Stateless) 单例。

### Phase 2: 分裂 AgentRunner (The Gateway)
**目标文件**: `nanobot/agent/runner.py` (New)
*   **动作 1**：提取 `run()`、`stop()`、`_dispatch()` 以及 `CommandDispatcher` 生命周期逻辑到独立的 `AgentRunner` 类中。
*   **动作 2**：`AgentRunner` 是真正的并发总控室。内部废弃掉全局 `_processing_lock`，改用一个字典动态管理**基于会话的锁池 (Session Lock)**，如 `{"feishu:test": asyncio.Lock()}`。
*   **动作 3**：在获取信道对应的新 Session 锁后，主动 `ctx_channel.set(channel)`。
*   **动作 4**：修补生命周期。在 `stop()` 中不仅停止循环，并迭代取消其所持有的全部 `self._active_tasks`。

### Phase 3: 拍扁 AgentLoop (The Cognitive Engine)
**目标文件**: `nanobot/agent/loop.py`
将原有极其复杂的层级（`_process_message` 与 `_run_agent_loop`）合并为一个极简的心智循环入口：`async def chat(self, session_key: str, message: str, is_system: bool = False)`。

*   **动作 1**：移除原先乱七八糟的 `_active_tasks`（移交 Runner）。
*   **动作 2**：移除内部的 `self._processing_lock`。
*   **动作 3**：`chat` 统揽构建 Prompt -> 循环调用 LLM -> Tool 回调 -> 返回 Final Content。由于外面（`AgentRunner`）已经加好了该 Session 的锁，所以这里可以全速狂奔，无需在乎堵塞。

### Phase 4: 外围调用点替换 (Wiring Updates)
**目标文件**: `nanobot/cli/commands.py`
将原先组装 `AgentLoop` 并且 `await agent.run()` 的地方，改为实例化 `AgentLoop` 并将其注入给 `AgentRunner`，最终启动 `runner.run()`。

## 3. 测试与验证路径
所有的重构必须确保通过目前的 `152` 项单元测试。因为我们的外置拆分（把锁按 Session 粗细粒度重构）仅仅改变了调度的物理位置，原有的 ReAct 推理时序严格保持不变。针对多用户并发防串信的正确性，将添加专用的 并发重入测试 (`test_concurrency.py`)。
