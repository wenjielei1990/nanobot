# Transcript-Backed Recovery 设计

状态：v1 核心链路已实现，仍有后续优化  
日期：2026-04-02

## 当前进展

目前已经落地：

1. `SessionRecoveryLoader`
2. transcript 按 `session/day` 分片
3. `read_recent_entries(session_key, target_count=...)`
4. transcript-backed session list/load API
5. Web UI 历史 chat 恢复

当前仍值得继续完善的点：

1. 增加更贴近真实使用的 recovery 集成测试
2. 为大型 transcript 的 session detail API 增加更节制的读取策略
3. 重新确认 `JsonlSessionStore` 在长期架构中的定位

## 背景

当前 nanobot 已经完成了以下分层：

- `SessionStore`
  - `/Users/wenjielei/Projects/claw/nanobot/nanobot/session/jsonl_session_store.py`
  - 保存 active session checkpoint
- `TranscriptStore`
  - `/Users/wenjielei/Projects/claw/nanobot/nanobot/session/jsonl_transcript_store.py`
  - 保存 append-only exact transcript
- `Session`
  - `/Users/wenjielei/Projects/claw/nanobot/nanobot/session/session.py`
  - 表示当前 active working set

这意味着当前系统已经具备：

1. 精确历史持续落盘
2. active session 有界化
3. transcript 与 compact / memory 的职责分离

但还缺最后一环：

**当 active session checkpoint 丢失、过旧、或与 transcript 不一致时，系统还没有一个明确的恢复路径。**

这会直接影响：

- 本地 UI 的聊天恢复
- 进程崩溃后的恢复
- `resume` / replay 的可信度
- session / transcript 分层后的完整闭环

## 问题定义

当前恢复行为更偏向：

- 能读到 `sessions/<key>.jsonl` 就直接恢复 `Session`
- 没有 checkpoint 时，通常视为新会话

这会带来几个问题：

### 1. checkpoint 不是完整真相源

现在完整历史的 source of truth 已经是 transcript，而不是 session checkpoint。

所以：

- checkpoint 丢失，不代表完整历史丢失
- checkpoint 过旧，不代表无法恢复

### 2. 进程崩溃时会出现 transcript > checkpoint 的窗口

当前 transcript 写入已经前移到：

- accepted user message 进入 loop 时
- turn 其余消息在 turn 结束时写入

但 active session checkpoint 仍然主要在 turn 完成后保存。

因此会存在：

- transcript 已经有新历史
- session checkpoint 还没追平

这时如果直接信任 checkpoint，就会恢复成较旧状态。

### 3. UI 聊天恢复缺少统一恢复源

本地 UI 后续要支持：

- 列出历史 chat
- 打开某个 chat
- 继续在原会话上聊天

如果没有 transcript-backed recovery，恢复逻辑会不稳定：

- 有时看 checkpoint
- 有时看 transcript
- 语义会不一致

## 设计目标

1. 建立 **snapshot-first, transcript-backed** 的恢复模型
2. 让 checkpoint 丢失或过旧时仍可恢复会话
3. 恢复出的 active session 继续满足当前 `Session` 语义
4. 不要求现在就实现完整 replay UI
5. 不引入复杂 transcript graph / parent UUID 链

## 非目标

本设计 **不** 追求：

- 现在就做完整 timeline replay
- 现在就替换 JSONL 为 SQLite
- 现在就实现跨多分支 transcript graph
- 把 `AgentLoop` 改成直接感知恢复细节
- 现在就实现所有历史消息的逐条 UI 导航

## 核心原则

### 1. Transcript 是完整历史真相源

当 checkpoint 与 transcript 冲突时：

- transcript 更可信

### 2. Session checkpoint 是性能优化后的工作集快照

checkpoint 的意义是：

- 快速恢复 active working set
- 避免每次都从完整 transcript 重放

而不是：

- 替代 transcript 成为原始历史真相源

### 3. 恢复优先恢复“工作集”，不是重建整个宇宙

当前 `Session` 的语义已经是：

- active working set
- bounded L1 history

所以 transcript fallback 恢复时，目标不是重建完整历史对象，而是：

- 重建一个足够继续工作的 active session

## 术语

### `checkpoint`

指 `SessionStore` 当前保存的 active session snapshot。

### `transcript`

指 `TranscriptStore` 保存的 append-only exact history。

### `recovery`

指在读取某个 `session_key` 时，根据 checkpoint 与 transcript 生成一个可继续工作的 `Session`。

### `working set`

指当前会进入 prompt 的 L1 active context。

## 目标恢复模型

推荐采用：

### Snapshot-First

优先读取 `SessionStore` 的 checkpoint。

理由：

- 更快
- 已经是 active working set 形态
- 保留了 `last_consolidated` 等 active-state 语义

### Transcript-Backed

当出现以下情况时，回退到 transcript 恢复：

- checkpoint 不存在
- checkpoint 读取失败
- checkpoint 明显落后于 transcript
- checkpoint 被判定为不可信

## 需要解决的关键问题

### 1. 如何判断 checkpoint 是否“过旧”

最小版本不需要复杂一致性协议，先用一个简单规则：

- 比较 checkpoint 最后一条消息与 transcript 最后一条消息
- 如果：
  - checkpoint 为空而 transcript 非空
  - 或最后一条 `message_id` / `role` / `content` 明显不匹配
  - 或 transcript 条目数明显更多
- 就判定 checkpoint 未追平 transcript

### 2. transcript fallback 恢复多少历史

不应该把完整 transcript 全量塞回 `Session.messages`。

应恢复：

- 最近 bounded working set
- 并尽量与当前 `Session.get_history()` 语义兼容

最小版本建议：

- 从 transcript 尾部取最近 `N` 条
- 再向前对齐到最近一个 user turn 边界
- 生成新的 `Session.messages`

`N` 可以先复用当前 history window 思想，例如：

- 默认 200 或 500 条消息上限

### 3. `last_consolidated` 如何处理

从 transcript fallback 恢复时，默认不应尝试重建精确的 consolidation cursor。

最小版本建议：

- `last_consolidated = 0`

原因：

- transcript 恢复出来的 working set 已经是 active tail
- 先保证正确恢复上下文，比精确恢复 consolidation cursor 更重要

后续如果需要，再考虑从额外 metadata 中恢复更精确的 cursor。

### 4. transcript 文件过大时如何读取

当前 transcript 还是单 session 单文件的 append-only JSONL。

从 recovery 角度看，这会带来一个现实问题：

1. transcript 越长，恢复时全量读取越重
2. 即使只想恢复最近 working set，也需要先打开并扫描一个越来越大的文件

因此后续 transcript 很适合演进成：

- `transcripts/<safe_session_key>/<YYYY-MM-DD>.jsonl`

也就是：

1. 按 `session_key` 分目录
2. 每天一个 append-only transcript shard

推荐原因：

1. 单个 shard 文件不会无限增长
2. 恢复时可以从最新日期开始倒序读取
3. UI 后续按天浏览 transcript 更自然
4. 不需要立刻引入数据库也能显著改善读取体验

说明：

1. 如果已经按 `session_key` 分目录，文件名本身不必再重复 `session_key`
2. 目录层已经提供唯一性和隔离性
3. 文件第一行 metadata 仍然保留 `key=session_key`，足够支撑人工排查

因此推荐路径形态是：

```text
transcripts/
  cli_direct/
    2026-04-03.jsonl
    2026-04-04.jsonl
  ws_chat_123/
    2026-04-03.jsonl
```

而不是：

- 单 session 一个无限增长文件
- 或全局按天共享文件

## 推荐恢复流程

### 路径 A：Checkpoint 直接可用

1. 读取 `sessions/<key>.jsonl`
2. 成功解析 `Session`
3. transcript 存在时做轻量 freshness 检查
4. 如果 checkpoint 已追平 transcript 或可接受
5. 直接返回 checkpoint 对应的 `Session`

### 路径 B：Checkpoint 缺失或不可用

1. 读取 `transcripts/<key>.jsonl`
2. 如果 transcript 不存在
3. 返回新空 `Session`
4. 如果 transcript 存在
5. 从 transcript 尾部恢复 active working set
6. 构造新的 `Session`
7. `last_consolidated = 0`
8. 将该 session 视为当前内存中的恢复结果
9. 可选地立刻保存新 checkpoint

### 路径 C：Checkpoint 存在但明显落后

1. 同时读取 checkpoint 与 transcript
2. 检查 transcript 是否包含比 checkpoint 更新的 tail
3. 若差异很小，允许做 tail patch
4. 若差异不确定或较大，直接按 transcript fallback 重建 active working set

最小版本为了简化，建议：

- 暂不做复杂 tail patch
- 直接 transcript fallback 重建

## 推荐的 transcript 读取策略

如果 transcript 采用按 `session_key/day` 分片，恢复时推荐采用：

### `read_recent_entries(session_key, target_count)`

语义：

1. 从该 session 最新一天的 shard 开始读取
2. 如果条数不够，再继续读前一天
3. 一直读到满足目标 working set，或读完整个 session transcript

这个能力对 recovery 最有价值，因为：

1. 它不要求先拼出整个 transcript
2. 它天然适配 active working set 恢复
3. 它比“总是全量 read_entries”更适合长期运行

因此，transcript-backed recovery 后续最好同时具备两类读取接口：

1. `read_entries(session_key)`
   - 用于全量读取 / inspect / export
2. `read_recent_entries(session_key, target_count=...)`
   - 用于 recovery / warm resume / UI 快速打开最近 chat

## 最小恢复算法

### 输入

- `session_key`
- optional checkpoint session
- transcript entries
- `max_active_messages`

### 输出

- 一个新的 `Session`

### 步骤

1. 从 transcript 读取全部 entries
2. 过滤掉 metadata line
3. 截取尾部最近 `max_active_messages`
4. 向前扫描，找到第一个 `role == "user"` 的位置
5. 从该 user turn 开始作为恢复后的 `messages`
6. 构造：
   - `Session(key=...)`
   - `messages=recovered_entries`
   - `last_consolidated=0`
7. 更新 `updated_at`

### 为什么这样可行

因为当前 `Session.get_history()` 本来就会：

- 裁切消息
- 再对齐到 user 边界

所以恢复 working set 时遵循同样原则，语义是一致的。

## 接口建议

### `TranscriptStore`

当前已有：

- `read_entries(key)`

最小恢复版本可直接复用，不必立刻扩太多接口。

后续值得新增：

- `has_entries(key) -> bool`
- `list_sessions() -> list[...]`
- `get_last_entry(key) -> dict | None`

但这些不是恢复核心算法的前置条件。

### `SessionStore`

建议补一层更明确的恢复入口，例如：

```python
def recover(
    self,
    key: str,
    *,
    transcript_store: TranscriptStore | None = None,
    max_active_messages: int = 500,
) -> Session: ...
```

或更明确地做成独立 loader：

```python
class SessionRecoveryLoader:
    def recover(...)
```

当前阶段我更建议：

- 先加独立 `SessionRecoveryLoader`

原因：

- 不把更多恢复语义继续塞进 `JsonlSessionStore`
- 也不让 `AgentLoop` 关心恢复细节

## UI / API 影响

后续做聊天恢复时，后端最小需要两类能力：

### 1. 会话列表

建议来源优先看 transcript，而不是只看 checkpoint。

原因：

- transcript 是完整历史真相源
- checkpoint 可能缺失，但 transcript 仍然存在

建议最小接口：

- `GET /debug/sessions`

返回：

- `session_key`
- `updated_at`
- `preview`
- `has_checkpoint`

### 2. 会话加载

建议接口：

- `GET /debug/sessions/{session_key}`

最小返回：

- `session_key`
- `transcript_entries`
- `active_session_preview`
- `recovery_source`
  - `checkpoint`
  - `transcript`
  - `new`

### 3. 继续聊天时的恢复策略

当 UI 打开某个历史 chat 并继续发送消息时：

- 后端应先通过 recovery loader 恢复 active session
- 再继续正常 turn 处理

## 大 transcript 下的 session detail API

当前 v1 为了简单，session detail API 仍然会读取该 session 的完整 transcript。

这对本地 debug 和中小规模 chat 已经足够，但不是长期最优。

后续更合理的方向是：

1. 默认 recent-first
   - 先返回最近若干 turn / entries
2. 支持按天加载
   - 直接利用 `session/day` shard 布局
3. 支持显式分页或 cursor
   - 避免一次把很长 transcript 全部塞给前端
4. 保留全量读取作为 inspect / export 路径
   - 而不是默认 chat recovery 路径

这部分当前先记录为后续优化，不作为本轮实现目标。

## `JsonlSessionStore` 的长期定位

当前 `JsonlSessionStore` 仍然承担：

1. active checkpoint
2. warm resume 加速
3. `last_consolidated` 等 active-state 元数据

在 transcript-backed recovery 已经存在的前提下，它的长期定位值得重新评估。

几个现实方向：

1. 继续保留为小型 durable checkpoint
   - 作为 transcript recovery 的性能优化层
2. 逐步弱化为 metadata + cache
   - 让 transcript 成为唯一 durable conversation source
3. 演进成 snapshot + delta
   - 降低整文件重写压力
4. 未来再评估是否迁到 SQLite

当前建议不是立刻移除 `JsonlSessionStore` 持久化，而是：

1. 先把 transcript-backed recovery 在真实使用路径里验证稳
2. 再决定是否继续弱化 session 文件写入

## 推荐实施顺序

### Step 1

实现最小 `SessionRecoveryLoader`：

- 先支持：
  - checkpoint 缺失 -> transcript fallback
  - checkpoint 解析失败 -> transcript fallback

### Step 2

加入轻量 freshness 检查：

- checkpoint 明显落后于 transcript 时 -> transcript fallback

### Step 3

补最小 debug API：

- transcript-backed session list
- transcript-backed session load

### Step 4

接本地 UI 的聊天恢复

### Step 5

后续再评估：

- tail patch
- richer replay
- archived transcript browsing

## 测试建议

至少覆盖：

1. checkpoint 存在且正常时，优先用 checkpoint
2. checkpoint 缺失但 transcript 存在时，能恢复 active session
3. checkpoint 损坏时，能 fallback 到 transcript
4. 恢复结果会从 user turn 边界开始
5. `last_consolidated` 在 transcript fallback 后为 `0`
6. transcript 为空时，恢复为空 session

## 风险与取舍

### 1. transcript fallback 恢复出来的 working set 不一定和崩溃前内存完全一致

这是接受的取舍。

目标是：

- 恢复出一个正确、可继续工作的 active context

而不是：

- 完全复原崩溃前所有瞬时状态

### 2. 最小版本不恢复精确 consolidation cursor

这会导致：

- 某些恢复后的 active tail 可能再次经历 consolidation

但这是可以接受的，优先级低于恢复可用性。

### 3. 如果 transcript 很长，fallback 成本会上升

最小版本先接受：

- 从尾部读取并裁切

后续如果需要，再做：

- transcript index
- tail reader
- metadata checkpoint

## 结论

现在 nanobot 已经完成了：

- transcript-first exact logging
- active session checkpoint
- compact / transcript / memory 职责分离

下一步最值得补上的，就是：

**snapshot-first, transcript-backed recovery。**

它的核心不是“重放整个历史”，而是：

**当 checkpoint 不可信时，利用 transcript 可靠地重建一个可继续工作的 active session。**
