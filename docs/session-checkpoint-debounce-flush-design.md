# Session Checkpoint Dirty + Debounce Flush 设计

状态：草稿  
日期：2026-04-04

## 背景

当前 nanobot 的 session / transcript 分层已经明确：

- `transcript` 是唯一 durable conversation source of truth
- `session` 是 active working set checkpoint

目前相关代码主要在：

- `/Users/wenjielei/Projects/claw/nanobot/nanobot/session/jsonl_session_store.py`
- `/Users/wenjielei/Projects/claw/nanobot/nanobot/session/jsonl_transcript_store.py`
- `/Users/wenjielei/Projects/claw/nanobot/nanobot/session/recovery_loader.py`
- `/Users/wenjielei/Projects/claw/nanobot/nanobot/agent/turn_persistence.py`
- `/Users/wenjielei/Projects/claw/nanobot/nanobot/agent/runner.py`

最近一轮调整之后：

1. `transcript` 会先于 session checkpoint 落盘
2. `session` 文件只保存 bounded tail checkpoint，而不是完整历史
3. `SessionRecoveryLoader` 会用 transcript 校正 session checkpoint

这已经把“正确性”和“checkpoint 性能”解耦开了。

但当前仍然存在一个明显问题：

- 每个 turn 结束时，`TurnPersistencePipeline.persist_completed_turn(...)`
  仍然会同步调用 `session_store.save(session)`
- 即使 session 文件已经被收成 bounded tail，仍然是“每轮整文件重写”

对长期运行 assistant 来说，这仍然是一个不必要的热路径写放大。

## 当前行为

当前正常 user turn 的写入顺序大致是：

1. `AgentRunner` 接收用户消息
2. 先做 `SessionRecoveryLoader.maybe_recover(session)`
3. 普通 user message 先 append 到 `transcript`
4. `AgentLoop` 完成本轮处理
5. `TurnPersistencePipeline` 把本轮新增 runtime messages append 到 `transcript`
6. `TurnPersistencePipeline` 把本轮新增内容归一化后 append 到内存里的 `session.messages`
7. `TurnPersistencePipeline` 立刻 `save(session)`，重写 `sessions/<key>.jsonl`

也就是说：

- `transcript` 已经先持久化
- `session` 实际上只是 warm resume checkpoint
- 但 checkpoint 仍然在每轮同步重写

## 问题定义

现在 session checkpoint 的主要痛点已经不再是“文件无界增长”，而是：

### 1. 热路径同步写入仍然偏重

即使 checkpoint 文件只有 500 条 tail：

- 每个 turn 仍要执行一次同步文件覆盖写
- turn 越频繁，写放大越明显
- 这部分写入不再承担 conversation correctness 的核心职责

### 2. `transcript` 已经足够承担 crash 后恢复真相

如果 turn 结束后、session checkpoint flush 前进程崩溃：

- 完整历史仍然在 transcript 中
- 下次恢复时仍可由 `SessionRecoveryLoader` 重建 bounded working set

所以现在丢失“最新几秒 checkpoint”不会伤到历史正确性，只会让下次 warm resume 稍慢一些。

### 3. 当前 session 保存语义过于保守

现在的保存策略相当于：

- 把 cache/checkpoint 当成了 primary durable state

但实际更合理的语义应该是：

- `transcript` 是 primary durable state
- `session checkpoint` 是 eventual durability 的性能优化层

## 设计目标

这次设计希望做到：

1. 把 session checkpoint 从“每 turn 必刷”降级成“dirty 后按需 flush”
2. 不改变 transcript-first 的正确性模型
3. 不改变 `JsonlSessionStore` 当前文件格式
4. 不引入 SQLite 或 append-only active log
5. 尽量少碰 `AgentLoop` 主逻辑
6. 在 shutdown / reset 等关键时刻仍能强制 flush

## 非目标

这次设计不追求：

1. 改造 `session` 文件格式
2. 改造成 `messages.jsonl + meta.json`
3. 把所有 session 写入都异步化
4. 让 transcript / session 共用一套统一日志
5. 现在就处理跨进程并发写 session

## 核心思路

引入：

- `dirty + debounce flush`

语义上改成：

1. turn 结束后，session 只标记为 dirty
2. 不立即 `save(session)`
3. 由一个 debounced flusher 在短延迟后统一 flush
4. 如果在延迟窗口内同一个 session 又有新 turn，则合并成一次写
5. 关键时刻仍允许 `flush_now`

一句话：

**session checkpoint 从同步热路径写，变成延迟合并写。**

## 为什么这是低风险的

原因很简单：

1. `transcript` 已经是唯一 durable truth
2. session checkpoint 现在只服务于 warm resume / active working set 加速
3. 丢失最近一次 checkpoint flush，不会丢 conversation history
4. 最坏情况只是下次恢复时多读一点 transcript

## V1 范围

V1 只优化最热的那条路径：

- `TurnPersistencePipeline.persist_completed_turn(...)` 里的每-turn `save(session)`

V1 先不动这些路径：

1. `SessionRecoveryLoader.maybe_recover(...)` 之后的保存
2. consolidation 成功后的保存
3. `reset(session)` / `/new`
4. 明确要求立即 durable 的管理路径

也就是说：

- 热路径 turn-end checkpoint 改成 debounce
- 冷路径或语义更敏感的保存仍然 immediate

这样可以最大化收益，同时把改动面压小。

## 推荐实现位置

推荐新增一个显式组件，例如：

- `/Users/wenjielei/Projects/claw/nanobot/nanobot/session/checkpoint_flush_coordinator.py`

命名可调整，但职责建议固定：

- 管理 dirty session 集合
- 管理每个 session 的 pending flush task
- 提供 `mark_dirty(...)`
- 提供 `flush_now(...)`
- 提供 `flush_all(...)`
- 提供 `close(...)`

## 为什么推荐“runner-owned coordinator”

不建议把 debounce 调度偷偷塞进 `JsonlSessionStore.save()` 本身。

更推荐：

- flusher 是一个显式 coordinator
- 由 `AgentRunner` 持有并管理生命周期

原因：

1. `AgentRunner` 已经拥有 session lock
2. `AgentRunner` 已经负责 shutdown / close 生命周期
3. “checkpoint 是延迟刷”应当是上层 runtime 策略，而不是 store 的隐藏副作用
4. `save()` 仍应保留“立即 durable 写入”的语义

## 推荐 API

V1 可以先定义成下面这样：

```python
class SessionCheckpointFlushCoordinator:
    def mark_dirty(self, *, session_key: str, session: Any) -> None: ...
    async def flush_now(self, session_key: str) -> None: ...
    async def flush_all(self) -> None: ...
    async def close(self) -> None: ...
```

内部大致维护：

- `dirty_sessions: dict[str, Any]`
- `pending_tasks: dict[str, asyncio.Task]`
- `dirty_since: dict[str, float]`

## Debounce 语义

推荐默认值：

- `flush_delay_ms = 5000`

行为：

1. 第一次 `mark_dirty(session_key, session)` 时启动一个延迟 flush task
2. 如果 5 秒内同一个 session 再次被 `mark_dirty`
   - 不新增第二个 flush task
   - 只更新时间戳 / generation
   - 等当前延迟窗口结束后检查是否需要继续推迟
3. 当一个 session 在延迟窗口内稳定下来后，执行一次真实 `save(session)`

等价理解：

- 高频 turn 会被合并写
- 停下来几秒后 checkpoint 会自动落盘

## 并发和锁

推荐做法：

1. flusher 在真正执行 `save(session)` 前，获取与 turn 处理相同的 per-session lock
2. 这样可以保证：
   - 不会和同 session 的 turn persistence 并发写
   - 不会在 session 正被修改时 snapshot 出半更新状态

也就是说，coordinator 需要从 `AgentRunner` 获得一个 lock getter，例如：

```python
get_session_lock(session_key: str) -> asyncio.Lock
```

这是 runner-owned 方案的关键收益之一。

## 写入触发点

### 1. 正常 turn 结束

在 `TurnPersistencePipeline.persist_completed_turn(...)` 中：

- 保留 transcript append
- 保留 `persist_turn_messages(...)`
- 把 `session_store.save(session)` 替换成 `checkpoint_flush_coordinator.mark_dirty(...)`

这是本次优化的主入口。

### 2. Recovery 修正 checkpoint

V1 建议：

- 仍然 immediate save

原因：

- recovery 每个 session 每个进程最多发生一次
- 不在热路径
- 立刻把 transcript-corrected checkpoint 写回磁盘更直观

### 3. Consolidation 成功后

V1 建议：

- 仍然 immediate save

原因：

- consolidation 频率远低于 normal turn
- 这里涉及 physical compaction 和 `last_consolidated` 变化
- 先维持简单语义，后续再考虑统一进 flusher

### 4. `/new` / reset / shutdown

这些路径都应提供强制 flush 语义：

- reset 前后需要显式 durable checkpoint
- shutdown 需要冲刷所有 pending dirty sessions

## Shutdown 顺序

推荐在 `AgentRunner.close()` 中使用下面顺序：

1. 停止接收新工作
2. 取消/收敛 active turn tasks
3. 关闭 MCP
4. 等 `MemoryCoordinator.close()` 完成
5. 最后 `await checkpoint_flush_coordinator.close()`

原因：

- memory consolidation 可能仍会更新 session
- 把最终 flush 放在 memory coordinator 之后更稳妥

## 失败语义

checkpoint flush 失败时：

1. 记录 warning / exception
2. 保留 dirty 状态
3. 使用较短 retry delay 重试
4. 不向用户暴露成 turn 失败

推荐重试策略：

- 初始 retry：1 秒
- 上限：30 秒
- 简单指数退避即可

原因：

- transcript 已经保证了 conversation history correctness
- checkpoint flush failure 主要影响 warm resume 性能，不应伤到主对话路径

## Crash 语义

引入 debounce 后，crash 语义会从：

- “每轮 turn 结束都尽量把最新 checkpoint 写盘”

变成：

- “checkpoint 可能落后 transcript 几秒”

但这在当前架构下是可接受的。

最坏情况：

1. 最近若干秒 session checkpoint 没来得及 flush
2. 进程崩溃
3. 下次启动时 session checkpoint 比 transcript 更旧
4. `SessionRecoveryLoader` 用 transcript recent tail 重建 session

损失：

- warm resume 慢一点

不会损失：

- durable conversation history
- replay correctness
- transcript truth

## Contract 影响

V1 尽量不扩大 `SessionStore` 核心 contract。

建议做法：

1. 保持 `SessionStore.save(session)` 作为立即 durable primitive
2. debounce flush 作为 runner/runtime 层的额外能力

这样 `SessionStore` contract 不必马上新增异步方法。

如果后续需要统一抽象，再考虑新增可选 contract，例如：

- `flush_now`
- `flush_all`
- `close`

但 V1 不强求。

## 最小实现草案

### 新增组件

新增：

- `SessionCheckpointFlushCoordinator`

字段建议：

```python
session_store
get_session_lock
flush_delay_ms = 5000
retry_delay_ms = 1000
pending_tasks: dict[str, asyncio.Task]
latest_sessions: dict[str, Any]
dirty_generation: dict[str, int]
```

### 关键方法

`mark_dirty(session_key, session)`：

1. 记录最新 session 引用
2. 递增 generation
3. 若无 pending task，则创建一个 debounced flush task

`_run_debounced_flush(session_key, generation)`：

1. sleep `flush_delay_ms`
2. 检查 generation 是否仍是最新
3. 若不是，说明期间又被标脏，继续等待
4. 若是，获取 per-session lock
5. 调用 `session_store.save(session)`
6. flush 成功后清理 pending/dirty 状态
7. flush 失败则保留 dirty 并安排 retry

`flush_now(session_key)`：

1. 取消该 key 的 pending debounce task
2. 获取 session lock
3. 立即 `save(session)`

`close()`：

1. 停止接受新的 `mark_dirty`
2. 取消 pending debounce task
3. 对所有 dirty session 执行一次 `flush_now`

## 推荐改动点

### 1. `AgentRunner`

在：

- `/Users/wenjielei/Projects/claw/nanobot/nanobot/agent/runner.py`

里新增：

1. 创建 coordinator
2. 在 `close()` 里调用 `await coordinator.close()`
3. 把 coordinator 注入 `TurnPersistencePipeline`

### 2. `TurnPersistencePipeline`

在：

- `/Users/wenjielei/Projects/claw/nanobot/nanobot/agent/turn_persistence.py`

里：

1. 增加可选 `checkpoint_flush_coordinator`
2. 如果存在 coordinator：
   - `mark_dirty(...)`
3. 否则 fallback：
   - 继续 `session_store.save(session)`

这样可以：

- 保留非 runner 场景的兼容运行
- 把 debounce 先做成 opt-in runtime optimization

### 3. `SessionRecoveryLoader`

V1 可以不改，继续 immediate save。

如果希望接口统一，也可以后续加一个可选 `save_strategy` 或 coordinator 注入，但不建议作为第一步。

## 可观测性

建议最少加这些日志：

1. `mark_dirty(session_key=..., reason=turn_complete)`
2. `flush_scheduled(session_key=..., delay_ms=...)`
3. `flush_skipped_rescheduled(session_key=..., generation=...)`
4. `flush_success(session_key=..., message_count=...)`
5. `flush_retry(session_key=..., retry_delay_ms=..., error=...)`
6. `flush_close_draining(count=...)`

这样后面如果觉得“为什么 checkpoint 没刷”会很好排查。

## 测试建议

### 单元测试

1. 多次 `mark_dirty` 在 debounce 窗口内只触发一次 `save`
2. 不同 session key 可以并行 debounce
3. `flush_now` 会取消 pending debounce 并立即写盘
4. flush 失败会保留 dirty 并重试
5. `close()` 会冲刷所有 dirty session

### 集成测试

1. 正常 turn 结束后，不再同步 `save(session)`，而是延迟 flush
2. 连续多轮 turn 会被合并成更少的 checkpoint 写入
3. 进程在 checkpoint flush 前退出后，仍能用 transcript 恢复
4. recovery 路径仍保持 immediate save

## 风险和后续

### 风险

1. checkpoint 文件会比 transcript 滞后几秒
2. shutdown/close 如果漏掉 final flush，会让 warm resume 退化
3. 需要仔细处理 pending task 清理，避免泄漏

### 后续最自然的下一步

如果这一步跑稳了，下一步最自然的是：

- 把 consolidation 后的 session 保存也逐步纳入统一 flush coordinator

再下一步才是：

- append-only active log + metadata checkpoint

## 一句话总结

推荐把当前 session checkpoint 持久化升级成：

**“turn 结束只标 dirty，checkpoint 由 runner 按 session 做 debounce flush；transcript 继续作为唯一 durable truth。”**

这一步可以显著减少热路径 session 文件重写次数，同时几乎不改变当前的正确性边界。
