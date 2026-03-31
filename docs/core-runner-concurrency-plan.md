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

---

## 4. 并发安全分析：Tool 层的竞态风险与应对策略

### 4.1 两层隔离模型

从全局锁迁移到 per-session 锁后，并发安全由两层机制共同保证：

| 层级 | 机制 | 解决的问题 |
|------|------|-----------|
| **Session 层** | per-session `asyncio.Lock` | 同一 session 内的消息时序：先来的先处理完，后来的排队等锁 |
| **协程层** | `ContextVar` | 跨 session 的路由上下文隔离：不同 session 的 channel/chat_id 互不干扰 |

`ContextVar` 解决的是"消息发给谁"的值隔离问题，**但不解决共享资源（文件系统、数据库）的并发冲突**。

### 4.2 内置工具并发风险矩阵

| 工具 | Side Effect | 并发风险 | 风险说明 |
|------|------------|---------|---------|
| `read_file` | ❌ 只读 | ✅ 安全 | 读取幂等 |
| `list_dir` | ❌ 只读 | ✅ 安全 | 读取幂等 |
| `web_search` | ❌ 外部只读 | ✅ 安全 | 无本地副作用 |
| `web_fetch` | ❌ 外部只读 | ✅ 安全 | 无本地副作用 |
| `spawn` | ✅ 创建子 agent | ⚠️ 中等 | 子 agent 按 session 隔离，但可能共享 workspace |
| `message` | ✅ 发送消息 | ⚠️ 有问题 | `_sent_in_turn`、`_default_channel` 等实例变量在并发时互相覆盖（Phase 1 解决） |
| `cron` | ✅ 修改定时任务 | ⚠️ 有问题 | `_channel`/`_chat_id` 是实例变量，同 message 问题（Phase 1 解决） |
| `write_file` | ✅ 写文件 | ⚠️ 有风险 | 两个 session 写同一文件时，后者覆盖前者 |
| `edit_file` | ✅ 读改写 | ⚠️ **最危险** | read-modify-write 非原子操作，跨 session 可能丢失修改 |
| `exec` | ✅ 任意命令 | ⚠️ **不可控** | 副作用无法预知，无法在 Tool 层面加锁 |

### 4.3 竞态场景详解

#### 4.3.1 edit_file 的 Lost Update 问题

```
Session A                              Session B
─────────                              ─────────
① read_file("app.py")  → 看到 v1
② LLM 思考："需要改函数 foo"
                                       ① read_file("app.py") → 看到 v1
                                       ② edit_file("app.py", 改了 bar)  → 文件变成 v2
③ edit_file("app.py", 改 foo)
   基于 v1 的认知去改，但文件已经是 v2
   → 如果 old_text 仍能匹配：B 的修改被覆盖 💥
   → 如果 old_text 不匹配：报错，LLM 重新读取并重试
```

当前 `edit_file` 的 `old_text not in content` 检查提供了部分保护——如果 Session B 改动了与 `old_text` 重叠的区域，A 会失败并重试。但如果 B 改的是文件其他部分，A 的 `replace` 会成功，同时覆盖 B 的修改。

#### 4.3.2 exec 的不可预知副作用

```
Session A: exec("pip install pandas")    → 修改全局 site-packages
Session B: exec("pip install numpy")     → 可能触发依赖冲突
```

exec 的副作用范围无法在 Tool 层面自动识别，这是一个根本性的限制。

### 4.4 应对策略

#### 策略 1：乐观并发（Optimistic Concurrency）—— 适用于结构化 Tool

**原理**：不加锁，在写入时通过版本检测发现冲突，让 LLM 重试。

```python
class EditFileTool(Tool):
    _file_versions: dict[str, float] = {}  # path → mtime

    async def execute(self, path, old_text, new_text):
        file_path = _resolve_path(path)
        current_mtime = file_path.stat().st_mtime

        # 冲突检测
        last_known = self._file_versions.get(str(file_path))
        if last_known is not None and current_mtime != last_known:
            return "Error: file was modified since you last read it. Please read_file again."

        content = file_path.read_text()
        new_content = content.replace(old_text, new_text)
        file_path.write_text(new_content)
        self._file_versions[str(file_path)] = file_path.stat().st_mtime
        return "ok"
```

**优点**：不阻塞任何 session，利用 LLM 天然的重试能力自动恢复。
**缺点**：LLM 可能不总是正确处理冲突错误；消耗额外 token。

#### 策略 2：资源级锁（Resource Lock）—— 适用于结构化 Tool

**原理**：按资源路径加 `asyncio.Lock`，同一文件同时只有一个 session 能操作。

```python
_file_locks: dict[str, asyncio.Lock] = {}

def _get_file_lock(path: str) -> asyncio.Lock:
    if path not in _file_locks:
        _file_locks[path] = asyncio.Lock()
    return _file_locks[path]
```

**优点**：确保强一致性。
**缺点**：降低并发度；Agent 的 LLM 循环跨多次 tool call，如果锁住整个 turn 则退化为全局锁。

#### 策略 3：环境隔离（Workspace Isolation）—— 适用于 exec 等不可控 Tool

- **目录隔离**：每个 session 分配独立的 `working_dir`
- **容器隔离**：每个 session 在独立容器中执行（GitHub Codespaces 方式）
- **工具集隔离**：高并发场景不注册 exec/write_file 等危险工具

### 4.5 场景化决策

| 场景 | 并发特征 | 推荐策略 |
|------|---------|---------|
| **个人 agent** | 低并发（人的注意力串行），偶有 cron/spawn 引发少量并行 | 当前 per-session lock + edit_file 的 old_text 检测已足够 |
| **spawn 多子 agent** | 中等并发，共享 workspace | 乐观并发（版本检测）+ 考虑 per-path lock |
| **客服/高并发** | 大量并发 session | 工具集隔离（不暴露 exec/write_file），仅保留无副作用工具 |
| **云端 Agent 平台** | 多租户高并发 | 容器级隔离（每 session 独立环境） |

### 4.6 已知限制与风险声明

> **⚠️ 当前架构的已知限制**
>
> 1. **数据静默损坏风险**：如果两个 session 碰巧修改同一个文件的不同部分，`edit_file` 的 `old_text` 检查不会报错，后写入的 session 会覆盖先写入的修改，且没有任何日志或提示。
>
> 2. **LLM 重试不是可靠的容错机制**：乐观并发依赖调用方正确处理冲突。LLM 是概率性模型，可能无限重试错误的 `old_text`，或者直接放弃。
>
> 3. **spawn 放大并发风险**：用户的一条消息可能触发 `SpawnTool` 创建多个子 agent，它们共享 workspace，实际并发度远高于"一人一 session"的假设。
>
> 4. **单进程绑定**：当前所有锁（session lock 和未来的 resource lock）都是 `asyncio.Lock`，仅在单进程单事件循环内有效。水平扩展到多 worker/多机器时需要引入分布式锁（如 Redis）。
>
> **当前阶段的选择**：在 MVP 阶段接受上述风险，因为个人 agent 场景下跨 session 修改同一资源的概率很低。但不应将此作为长期结论，在 spawn 等并发场景发展起来后，应优先落地乐观并发（策略 1）作为第一道防线。
