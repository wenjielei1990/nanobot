# Memstore Migration Plan

迁移目标：用 `MemstoreMemoryBackend` 替换 `FileMemoryBackend` + `JsonlSessionStore` + `JsonlTranscriptStore`，
统一由 memstore 管理 ChatTurnQueue（对话历史）、SourceItems（原始 turns，用于 crash recovery）、L2 MemoryItems（压缩语义记忆）。

迁移采用 **opt-in 策略**：`memstore.enabled = false` 时原有路径完全不变；启用后逐步替换。

---

## memstore API 确认（对照 protocol.py）

| 方法 | 用途 |
|---|---|
| `append_source_item(item)` | 写入 raw turn 作为 SourceItem |
| `add_memory_items(*, items)` | 写入压缩后的 L2 MemoryItem |
| `list_source_items(*, user_id, session_id, agent_id, limit, order)` | 按 session 列出 SourceItems（crash recovery） |
| `list_memory_items(*, user_id, session_id, memory_kind, limit)` | 列出最近 L2 items（压缩 context 用） |
| `search_memory(*, user_id, query, top_k, search_mode, ...)` | L2 语义检索 |
| `fetch_memory_items(*, user_id, source_item_id)` | 按 source 查关联 L2 items |
| `load_source_item(*, user_id, source_item_id)` | 按 ID 取单条 SourceItem |

所有需要的 API 已完整。

---

## 架构变化总览

**迁移前**（现状）：
```
session.messages          → in-memory 对话历史（JsonlSessionStore 管理）
JsonlTranscriptStore      → JSONL crash recovery 日志
FileMemoryBackend         → MEMORY.md 语义记忆
MemoryCoordinator         → 桥接 session_store 和 memory_backend
```

**迁移后**（目标）：
```
MemstoreMemoryBackend
  ├── ChatTurnQueue (in-memory deque)  → 替代 session.messages
  ├── SourceItems (SQLite)        → 替代 JsonlTranscriptStore
  └── L2 MemoryItems (SQLite)     → 替代 FileMemoryBackend / MEMORY.md
```

`MemoryCoordinator` 的压缩触发逻辑内化到 `MemstoreMemoryBackend`，coordinator 在 memstore 路径下变为空壳（后续删除）。

---

## ChatTurnQueue 设计

```python
@dataclass
class ChatTurnEntry:
    messages: list[dict]   # 一个 turn 的所有消息（user + assistant + tool calls/results）
    source_item_id: str    # 对应 SourceItem 的 id（lineage 用）
    compressed: bool = False
```

关键参数（来自 `MemstoreConfig`）：

| 参数 | 含义 |
|---|---|
| `compress_trigger_turns` | uncompressed turns 数量超过此值时触发压缩（异步，实际数量可 > 此值） |
| `compress_batch_size` | 每次压缩的 turns 数量（= compress zone） |
| `compress_context_turns` | 压缩时向前看的 turns 数，为 LLM 提供 previous context；压缩完成后只保留此数量的 compressed entries |
| `queue_hard_limit` | 强制驱逐阈值（hard limit，触发 ERROR log） |

---

## Phase 1：MemstoreMemoryBackend 核心

**目标**：新 backend 插入现有栈；session_store / transcript_store 暂时保留不动。

### Step 1.1 — 新增 MemstoreConfig

文件：`nanobot/config/schema.py`

```python
class MemstoreConfig(Base):
    enabled: bool = False
    db_path: str = "~/.nanobot/workspace/memory.db"
    user_id: str = "local"

    # ChatTurnQueue 压缩参数
    compress_trigger_turns: int = 8   # uncompressed turns 超过此值时触发异步压缩
    compress_batch_size: int = 2      # 每次压缩的 turns 数量；设为 1 时每轮对话都压缩
    compress_context_turns: int = 4   # 压缩时向前看的 turns 数，为 LLM 提供 previous context
    queue_hard_limit: int = 64           # ChatTurnQueue 强制驱逐阈值，触发 ERROR log（防止压缩卡住时无限增长）
    l2_context_in_compress: bool = True  # 压缩时是否注入最近的 L2 memory items 作为额外 context

    # 语义检索参数
    l2_top_k: int = 8                 # get_context_memory 返回的最大 L2 items 数
    search_mode: str = "hybrid"       # "hybrid"（vector + FTS5）或 "vector"

    # Embedding 配置
    embedding_model: str = "bge-m3"
    embedding_provider: str = "ollama"
    embedding_dim: int = 1024
    ollama_base_url: str = "http://localhost:11434"

    # 其他
    tool_result_max_chars: int = 500  # 存入 SourceItem 前 tool result 的截断长度

# Config 根配置加一个字段：
#   memstore: MemstoreConfig = Field(default_factory=MemstoreConfig)
```

### Step 1.2 — 扩展 MemoryBackend contract

文件：`nanobot/core/contracts.py`，在 `MemoryBackend` Protocol 中加可选方法：

```python
def get_turn_history(
    self, *, session_key: str, max_messages: int
) -> list[dict[str, Any]] | None:
    """返回 ChatTurnQueue 中的历史消息，None 表示 fallback 到 session_store。"""
    return None
```

`FileMemoryBackend` 不实现此方法，自动 fallback（Protocol 的默认实现返回 None）。

### Step 1.3 — 新建 MemstoreMemoryBackend

文件：`nanobot/agent/memstore_memory_backend.py`

**ingest_turns() 逻辑**（每 turn 调用一次）：
```
1. 截断 tool result 内容到 tool_result_max_chars
2. 构造 SourceItem(source_type="chat_turn", user_id=..., session_id=session_key, content=turns)
3. store.append_source_item() → 得到 source_item_id（含 id 和 created_at）
4. ChatTurnQueue.append(ChatTurnEntry(messages=turns, source_item_id=..., compressed=False))
5. emergency check：
     if len(queue) > queue_hard_limit:
         强制 pop 最老的 uncompressed entry + 记 ERROR log + 重置压缩锁
6. compression trigger：
     if count(uncompressed in queue) > compress_batch_size and not compressing:
         asyncio.create_task(_compress_batch_async(session_key))
```

**get_turn_history() 逻辑**：
```
取 queue 中 compressed=False 的 entries
展平每个 entry 的 messages 为 list[dict]
取最新 max_messages 条返回
```

**get_context_memory() 逻辑**：
```
store.search_memory(user_id=..., query=user_text, top_k=l2_top_k, search_mode=...)
→ 转换为 contracts.MemoryItem 列表返回
```

**consolidate() 逻辑**：
```
no-op，返回 False（压缩由内部 ChatTurnQueue 触发，不走 MemoryCoordinator 路径）
```

### Step 1.4 — 更新 QueryPreflightPipeline

文件：`nanobot/agent/query_preflight.py`，`_run_session_snapshot_stage()`：

```python
def _run_session_snapshot_stage(self, preflight_input, state):
    # memstore backend 提供 get_turn_history() 时优先使用
    get_l1 = getattr(self.memory_backend, "get_turn_history", None)
    if get_l1 is not None:
        result = get_l1(
            session_key=preflight_input.request.session_key,
            max_messages=preflight_input.memory_window,
        )
        if result is not None:
            state.history = result
            state.metadata["history_count"] = len(state.history)
            return
    # fallback：原有 session_store 路径
    state.history = self.session_store.get_history(
        preflight_input.session,
        max_messages=preflight_input.memory_window,
    )
    state.metadata["history_count"] = len(state.history)
```

### Step 1.5 — 测试

文件：`tests/test_memstore_memory_backend.py`

- ChatTurnQueue append 后 `get_turn_history()` 正确返回 uncompressed turns
- tool result 超长时截断
- SourceItem 结构正确（session_id, user_id, content 为 list）
- emergency eviction 在超过 `queue_hard_limit` 时触发，记 ERROR

**Phase 1 完成后可以跑起来：** memstore backend 接管历史管理，session_store 仍然存在但不再被 preflight 使用（当 memstore 启用时）。

---

## Phase 2：异步压缩（L2 写入）

**目标**：ChatTurnQueue 超过 `compress_batch_size` 时，异步将最老一批 turns 压缩写入 L2。

### Step 2.1 — 压缩实现

文件：`nanobot/agent/memstore_memory_backend.py`，新增 `_compress_batch_async()`

**LLM 输入构建**：
```
prev_turns  = queue 中最老的 compress_context_turns 条 compressed=True entries 的 messages
target_turns   = queue 中最老的 compress_batch_size 条 compressed=False entries
recent_l2      = store.list_memory_items(user_id=..., session_id=session_key, limit=8)
                 [仅当 l2_context_in_compress=True]

LLM prompt 结构：
  [System] 你的任务是从以下对话中提取值得长期记住的信息...
  [Context - recent L2 memory] ...（可选）
  [Context - prev turns] ...（不要提取这部分，仅作 context）
  [Target turns to compress] ...（从这部分提取 memory items）
  [Output format] JSON list of memory item texts
```

**压缩流程**：
```
1. 取 prev_turns 和 target_turns（加 lock，防并发）
2. 调用 LLM → 得到 list[str]（memory item 文本）
3. 构造 MemoryItem(
       user_id=..., session_id=session_key, memory_level="L2",
       memory_kind="conversation",
       source_item_id=target_turns[0].source_item_id,
       contributing_source_ids=[e.source_item_id for e in target_turns],
       text=each_text
   )
4. store.add_memory_items(items=[...])
5. 将 target_turns 标记 compressed=True
6. 裁剪 compressed entries：
     # 只保留最近 compress_context_turns 条 compressed entries，其余删除
     compressed = [e for e in queue if e.compressed]
     to_remove = len(compressed) - compress_context_turns
     removed = 0
     for entry in list(queue):
         if removed >= to_remove:
             break
         if entry.compressed:
             queue.remove(entry)
             removed += 1
```

### Step 2.2 — 生命周期管理

```python
def stop(self) -> None:
    self._stopping = True
    for task in self._compression_tasks:
        task.cancel()

async def close(self) -> None:
    self.stop()
    await asyncio.gather(*self._compression_tasks, return_exceptions=True)
```

### Step 2.3 — 测试

- 达到 `compress_batch_size` 后自动触发压缩
- L2 MemoryItem 写入 + lineage edge 正确
- 压缩后 compressed entries 恰好保留 `compress_context_turns` 条，多余的最老 compressed entries 被删除
- 压缩进行中新 turn 进来：新 turn 进 prompt（不丢失），压缩完成后再标记

---

## Phase 3：Crash Recovery

**目标**：进程重启后，从 SourceItems 重建 ChatTurnQueue。

### Step 3.1 — 新增 recover()

文件：`nanobot/agent/memstore_memory_backend.py`

```python
def recover(self, *, session_key: str) -> bool:
    queue = self._get_queue(session_key)
    if queue:
        return False  # 进程未重启，queue 已有内容
    items = self.store.list_source_items(
        user_id=self.config.user_id,
        session_id=session_key,
        limit=self.config.compress_context_turns,
        order="asc",
    )
    for item in items:
        messages = item.content if isinstance(item.content, list) else []
        queue.append(ChatTurnEntry(
            messages=messages,
            source_item_id=item.id,
            compressed=False,
        ))
    return len(items) > 0
```

### Step 3.2 — 更新 AgentRunner

文件：`nanobot/agent/runner.py`，`_invoke_loop_under_session_lock()`：

```python
session = self.session_store.get_or_create(request.session_key)

# memstore 路径：从 SourceItems 重建 ChatTurnQueue
memory_backend = self._loop.memory_coordinator.memory_backend
if hasattr(memory_backend, "recover"):
    memory_backend.recover(session_key=request.session_key)
else:
    self._session_recovery_loader.maybe_recover(session)
```

### Step 3.3 — 测试

- 写入若干 SourceItems → 创建新 backend 实例（模拟重启）→ `recover()` → 验证 ChatTurnQueue
- 已有 queue 时 `recover()` 是 no-op，queue 不被覆盖
- content 非 list 时（容错）不 crash

---

## Phase 4：简化 TurnPersistencePipeline 和 Wiring

**目标**：memstore 启用时，`persist_completed_turn()` 简化为单一调用；更新 CLI wiring。

### Step 4.1 — TurnPersistencePipeline 分支

文件：`nanobot/agent/turn_persistence.py`

```python
def persist_completed_turn(self, *, session_key, session, request,
                            history_count, all_runtime_messages, is_system):
    if self._memstore_active and not is_system:
        # 新路径：transcript + session_store 均跳过
        turn_entries = self._build_turn_memory_ingest_entries(
            request=request,
            all_message_dicts=MessageNormalizer.to_message_dicts(all_runtime_messages),
            turn_skip=1 + history_count,
        )
        self.memory_coordinator.ingest_turns(session_key=session_key, turns=turn_entries)
        return

    # 原有路径（FileMemoryBackend fallback，完全不变）
    self.transcript_store.append_runtime_messages(...)
    self.session_store.persist_turn_messages(...)
    self._batched_checkpoint_save(session_key, session)
    if not is_system:
        self.memory_coordinator.ingest_turns(...)
        self.memory_coordinator.maybe_trigger_consolidation(session)
```

`_memstore_active` 在构造时根据 `isinstance(memory_backend, MemstoreMemoryBackend)` 设置。

### Step 4.2 — AgentRunner 生命周期更新

文件：`nanobot/agent/runner.py`

```python
def stop(self):
    ...
    memory_backend = self._loop.memory_coordinator.memory_backend
    if hasattr(memory_backend, "stop"):
        memory_backend.stop()
    else:
        self._loop.memory_coordinator.stop()

async def close(self):
    self.stop()
    await self._close_mcp_if_needed()
    memory_backend = self._loop.memory_coordinator.memory_backend
    if hasattr(memory_backend, "close"):
        await memory_backend.close()
    else:
        await self._loop.memory_coordinator.close()
    self._loop.turn_persistence_pipeline.flush_pending_checkpoints()
```

### Step 4.3 — 更新 CLI wiring

文件：`nanobot/cli/commands.py`

```python
if config.memstore.enabled:
    from memstore.store import MemStore
    from nanobot.agent.memstore_memory_backend import MemstoreMemoryBackend

    def _make_ollama_embedding_fn(base_url: str, model: str):
        # 调用 Ollama /api/embeddings，返回 list[float]
        ...

    store = MemStore(
        db_path=Path(config.memstore.db_path).expanduser(),
        embedding_fn=_make_ollama_embedding_fn(
            config.memstore.ollama_base_url,
            config.memstore.embedding_model,
        ),
        embedding_model=config.memstore.embedding_model,
    )
    memory_backend = MemstoreMemoryBackend(
        store=store,
        config=config.memstore,
        provider=provider,
        model=config.agents.defaults.model,
    )
else:
    memory_backend = FileMemoryBackend(config.workspace_path)
```

---

## 文件变动汇总

| 文件 | 变动类型 | 说明 |
|---|---|---|
| `nanobot/config/schema.py` | 修改 | 新增 `MemstoreConfig`，加到 `Config` |
| `nanobot/core/contracts.py` | 修改 | `MemoryBackend` 加 `get_turn_history()` 默认返回 `None` |
| `nanobot/agent/memstore_memory_backend.py` | **新建** | 核心实现，ChatTurnQueue + 压缩 + recovery |
| `nanobot/agent/query_preflight.py` | 修改 | `_run_session_snapshot_stage` 加 `get_turn_history()` 分支 |
| `nanobot/agent/runner.py` | 修改 | recovery 分支 + 生命周期对接 |
| `nanobot/agent/turn_persistence.py` | 修改 | memstore active 时走简化路径 |
| `nanobot/cli/commands.py` | 修改 | 新增 memstore wiring 分支 |
| `tests/test_memstore_memory_backend.py` | **新建** | Phase 1-3 测试覆盖 |

**保持不变（memstore.enabled=False 时）**：
- `JsonlSessionStore`
- `JsonlTranscriptStore`
- `FileMemoryBackend`
- `MemoryCoordinator`
- `SessionRecoveryLoader`

这些在 memstore 稳定后统一删除。

---

## 实施顺序建议

```
Phase 1 (Step 1.1-1.5)
  → 可跑：ChatTurnQueue 接管历史，preflight 从 memstore 读历史
  → 测试：ChatTurnQueue 行为 + SourceItem 写入

Phase 2 (Step 2.1-2.3)
  → 可跑：ChatTurnQueue 超限时自动压缩写 L2，search_memory 可返回结果
  → 测试：压缩触发 + L2 写入 + 软裁剪

Phase 3 (Step 3.1-3.3)
  → 可跑：进程重启后 ChatTurnQueue 从 SourceItems 重建
  → 测试：recovery 场景

Phase 4 (Step 4.1-4.3)
  → 可跑：TurnPersistencePipeline 简化，不再写 JSONL
  → 测试：端到端 integration test（完整 turn 流程）
```
