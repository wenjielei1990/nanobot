# Memstore Migration Plan — Phase 2

Phase 1（MemstoreMemoryBackend 核心 + 压缩 + Crash Recovery + CLI Wiring）已完成。
本文记录 Phase 2 的剩余工作。

---

## 现状

- `MemstoreMemoryBackend` 已接入主流程（`memstore.enabled = true` 时生效）
- `ingest_turn` → SourceItem 写入 + ChatTurnQueue 更新 + 异步 L1 压缩 ✅
- `recover()` → 重启后从 SQLite 重建 ChatTurnQueue ✅
- `get_context_memory()` → L1 memories 检索（FTS5 only，无 vector）⚠️
- `get_turn_history()` → QueryPreflightPipeline 使用，但主 LLM context 仍走 `session.messages` ⚠️
- JSONL stores（`JsonlSessionStore`, `JsonlTranscriptStore`）仍然并行运行 ⚠️

---

## Phase 2A：Embedding 接入（近期，影响功能可用性）

### 目标

让 `search_memory` 的 vector/hybrid 模式真正工作。

### 当前问题

`commands.py` 创建 `MemStore` 时没有传 `embedding_fn`，导致：
- `search_mode="hybrid"` 退化为 FTS5 only，语义召回质量差
- `search_mode="vector"` 会直接报错

### 实现

文件：`nanobot/cli/commands.py`，在 `memstore.enabled` 分支中：

```python
def _make_ollama_embedding_fn(base_url: str, model: str):
    """Return a callable(texts: list[str]) -> list[list[float]]."""
    import httpx

    def embed(texts: list[str]) -> list[list[float]]:
        results = []
        for text in texts:
            resp = httpx.post(
                f"{base_url}/api/embeddings",
                json={"model": model, "prompt": text},
                timeout=30,
            )
            resp.raise_for_status()
            results.append(resp.json()["embedding"])
        return results

    return embed

store = MemStore(
    db_path=Path(config.memstore.db_path).expanduser(),
    embedding_fn=_make_ollama_embedding_fn(
        config.memstore.ollama_base_url,
        config.memstore.embedding_model,
    ),
    embedding_model=config.memstore.embedding_model,
)
```

### 注意事项

- Ollama 需要本地运行且已拉取对应 model（默认 `bge-m3`）
- 如果 Ollama 不可用，应 fallback 到 `search_mode="fts"`，不应 crash
- 可考虑在 `get_context_memory()` 里捕获 embedding 异常后降级

---

## Phase 2B：替换 session.messages 为 ChatTurnQueue（中期）

### 目标

`MemstoreMemoryBackend` 成为 LLM context 的唯一历史来源，去掉对 `session.messages` 的依赖。

### 当前问题

主 LLM context 由 `DefaultContextAssembler` 组装，它从 `session.messages` 读历史。
`get_turn_history()` 目前只在 `QueryPreflightPipeline` 里用，两者并行导致历史可能重复注入。

### 实现

**Step 1** — `DefaultContextAssembler` 中加 `get_turn_history()` 分支：

文件：`nanobot/agent/context.py`

```python
# 组装历史时，优先从 memory_backend.get_turn_history() 取
turn_history = None
if hasattr(memory_backend, "get_turn_history"):
    turn_history = memory_backend.get_turn_history(
        session_key=session_key,
        max_messages=memory_window,
    )
if turn_history is None:
    turn_history = session.messages[-memory_window:]
```

**Step 2** — `TurnPersistencePipeline` 在 memstore active 时跳过 `session_store.persist_turn_messages()`：

文件：`nanobot/agent/turn_persistence.py`

memstore 启用时不再往 `session.messages` 写，`session.messages` 不再增长。

**Step 3** — `SessionRecoveryLoader.maybe_recover()` 在 memstore active 时跳过：

文件：`nanobot/agent/runner.py`

```python
if self._memstore_backend is not None:
    self._memstore_backend.recover(request.session_key)
else:
    self._session_recovery_loader.maybe_recover(session)
```

---

## Phase 2C：移除 JSONL 存储（中期，依赖 2B 完成）

### 目标

`memstore.enabled = true` 时彻底不写 JSONL，降低 I/O 开销，消除两套存储并行的复杂性。

### 依赖

- Phase 2B 完成后，`session.messages` 不再是 LLM context 来源
- `JsonlTranscriptStore` 不再需要用于 reference search（需确认 `DefaultReferenceSearcher` 已切换数据源，或暂时保留）

### 涉及文件

- `nanobot/agent/turn_persistence.py` — memstore active 时跳过 `transcript_store.append_*`
- `nanobot/agent/runner.py` — memstore active 时不初始化 `SessionRecoveryLoader`
- `nanobot/cli/commands.py` — memstore active 时 `transcript_store` / `session_store` 可传 `None`

### 保留原则

`JsonlSessionStore` 和 `JsonlTranscriptStore` 的代码保留，只是在 memstore 路径下不使用。
等 memstore 稳定后（Phase 2C 验证通过）再统一删除。

---

## Phase 2D：L3 跨 Session 记忆（远期）

### 目标

将多个 session 的 L1 memories 定期合并提炼为 L3 级别的长期用户画像记忆。

### 设计要点（待细化）

- 触发时机：session 结束时 / 定期 cron / L1 item 数量超阈值
- 输入：跨多个 session 的 L1 MemoryItems
- 输出：L3 MemoryItem（`memory_level=MemoryLevel.L3`），contributing_items 指向 L1 items
- 去重/合并：避免重复提取相同事实
- 检索：`get_context_memory()` 同时搜索 L1 + L3，按 score 排序后取 top_k

---

## 实施顺序

```
Phase 2A（Embedding）
  → 独立，可立即做
  → 完成后 hybrid/vector search 真正工作

Phase 2B（替换 session.messages）
  → 依赖对 DefaultContextAssembler 的理解
  → 完成后 ChatTurnQueue 成为唯一历史来源

Phase 2C（移除 JSONL）
  → 依赖 2B
  → 完成后架构简洁，单一存储

Phase 2D（L3）
  → 独立，可在 2A-2C 任意阶段后做
  → 需要单独设计文档
```
