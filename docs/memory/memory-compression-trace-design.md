# Compression Trace Design

## 背景

现有 trace 系统（`TurnTrace` + `JsonTraceStore`）是 turn-scoped 的，记录每次用户消息 → 回复的完整生命周期。

Memory compression 是异步后台任务，在 turn 结束后触发，不属于任何一个 turn。目前完全不可观测：
- 无法看到何时触发、原因是什么
- 无法看到哪些 messages 被压缩
- 无法看到发给 LLM 的 prompt 和 LLM 的原始输出
- 无法看到最终产生了哪些 memories

## 目标

为 compression 建立一套**风格与现有 trace 系统一致**的可观测性机制，支持：
1. 实时 debug（看日志）
2. 事后回溯（看存储的 trace 文件）
3. Web UI 展示

## 数据模型

### `CompressionTrace`

```python
@dataclass
class CompressionTrace:
    session_key: str
    trace_id: str                        # uuid
    triggered_at: str                    # ISO8601
    completed_at: str | None
    duration_ms: float | None

    # 触发上下文
    uncompressed_turns: int              # 触发时 queue 中未压缩的 turn 数
    batch_size: int                      # 本次压缩的 turn 数

    # 输入
    input_turns: list[dict]              # 被压缩的 turns：{source_item_id, preview}
    context_turns: list[dict]            # 作为上下文传入的已压缩 turns：{source_item_id, preview}
    recent_l2_items: list[dict]          # 传入的 L2 memory items（用于 prompt）
    # source_item_id 保留，web UI 可通过 memory backend 按需加载完整 messages

    # LLM 调用
    prompt: str                          # 发给 LLM 的 user prompt 完整文本
    llm_response_raw: str               # LLM 原始输出

    # 输出
    memories_produced: list[dict]        # 解析后的 memories：{text, citations}
    memories_written: int                # 实际写入 store 的数量（过滤后）

    success: bool
    error: str | None
```

### 存储位置

```
~/.nanobot/workspace/debug/compression/
  <session_key>/
    <trace_id>.json      # 完整 CompressionTrace
    index.jsonl          # 轻量 summary，每行一条（时间序）
```

与现有 `debug/traces/<session_key>/` 结构对齐。

## 组件设计

### `JsonCompressionTraceStore`

仿照 `JsonTraceStore`，提供：

```python
class JsonCompressionTraceStore:
    def save(self, trace: CompressionTrace) -> Path: ...
    def list_recent(self, *, session_key: str, limit: int) -> list[dict]: ...
    def get(self, session_key: str, trace_id: str) -> CompressionTrace | None: ...
    def delete_session(self, session_key: str) -> bool: ...
```

### `MemstoreCompressor` 改动

`MemstoreCompressor.__init__` 接收可选的 `compression_trace_store: JsonCompressionTraceStore | None`。

`_compress_batch` 改为收集 trace 数据，完成后调用 `store.save()`：

```
trigger → 记录 triggered_at、uncompressed_turns、batch_size
build prompt → 记录 input_turns preview、context_turns preview、recent_l2_items、完整 prompt
LLM call → 记录 llm_response_raw
parse + filter → 记录 memories_produced
write to store → 记录 memories_written
完成 → 记录 completed_at、duration_ms、success
```

### `MemstoreMemoryBackend` 改动

构造时接收可选的 `compression_trace_store`，透传给 `MemstoreCompressor`。

### `commands.py` 改动

memstore 分支中创建 `JsonCompressionTraceStore(config.workspace_path)` 并传入 `MemstoreMemoryBackend`。

## Web UI 展示

在现有 debug web UI 里新增 **Compression** tab，展示：

- 列表视图（index.jsonl）：时间、session、batch size、memories 数量、是否成功
- 详情视图（点击展开）：
  - 触发信息（uncompressed turns、batch size）
  - Input turns（preview + source_item_id；点击 ID 可从 memory backend 加载完整 messages）
  - LLM prompt（折叠）
  - LLM response raw（折叠）
  - Memories produced（展开，带 citations）

## 启用方式

独立环境变量控制，与 turn trace 互不干扰：

```bash
NANOBOT_COMPRESSION_TRACE=1 nanobot agent
```

不设置时不写入任何 compression trace 文件。

## 文件清单

| 文件 | 改动类型 | 说明 |
|------|---------|------|
| `nanobot/core/compression_trace.py` | 新建 | `CompressionTrace` dataclass |
| `nanobot/core/json_compression_trace_store.py` | 新建 | 文件存储 |
| `nanobot/agent/memstore_compressor.py` | 修改 | 收集并写入 trace |
| `nanobot/agent/memstore_memory_backend.py` | 修改 | 透传 store |
| `nanobot/cli/commands.py` | 修改 | 创建并注入 store |
| `webui/` | 修改 | 新增 Compression tab |

## Web UI 目标

用于人工审查 compression 质量：

- 列表视图：时间、session、触发原因、memories 数量、是否成功
- 详情视图：
  - 触发信息
  - Input turns（preview + source_item_id，可按需从 memory backend 加载完整内容）
  - LLM prompt（折叠）
  - LLM response raw（折叠）
  - Memories produced（展开，带 citations）

Web UI 在 trace 存储完成后单独实现。

## 不在本次范围内

- Memory 检索（`get_context_memory`）的 trace — 可以作为 turn trace 的一部分（preflight 阶段），单独设计
- L3 consolidation trace — 待 L3 实现后一并设计
