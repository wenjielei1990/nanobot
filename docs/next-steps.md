# Next Steps

状态：持续更新
日期：2026-06-16
目的：记录当前已知的 feature 方向和优先级，防止讨论结论丢失。

---

## 当前架构基线（2026-06-16 后）

最近完成的清理：

- JSONL session / transcript 全部移除，session 只是 `Session(key=str)` 薄壳
- `MemoryCoordinator` 合并进 `TurnPersistencePipeline`
- `FileMemoryBackend` / `MemoryStore` 删除，memstore 成为唯一 memory backend
- `ConsolidationState` / `MemoryBackend.consolidate()` 删除（dead code）

核心链路现在是：**Runner → Loop → Preflight + ReAct + Persistence → Memstore**，无多余中间层。

---

## Feature Backlog（按优先级）

### P1 — MemoryBackend Trace + Web UI debug console

**为什么先做：** memstore 的 L1 queue 状态、压缩触发时机、L2 写入结果目前全在后台，完全不可见。在没有可见性的情况下开发 dreaming 或调试 MCP 基本是盲调。先把观测层做好，后续所有 memory 开发都更容易验证。

具体内容：
- Web UI 能看到每个 session 的 ChatTurnQueue 状态（哪些 compressed、哪些 uncompressed）
- 能看到压缩事件：触发时机、压缩了哪几轮、产出了哪些 L2 memory items
- Trace 里加入 memory 相关维度（L1 history count、L2 items retrieved、retrieval scores）

---

### P2 — Transcript and Memory as MCP

**为什么做：** 当前 agent 只能被动接受 preflight 注入的 memory，无法主动查找。把 transcript 和 memstore 封装成 MCP tool 后，agent 可以自己决定什么时候需要更多历史或检索特定记忆。

具体工具：
- `get_recent_turns(n)` — 拿最近 N 轮对话原文
- `search_turns(query, time_range?)` — 按内容或时间段搜索 transcript
- `search_memory(query)` — 语义检索 L2 memory items

---

### P3 — High-level memory / Dreaming mode

**为什么做：** 当前 L2 memory 是直接从 chat turns 压缩来的，内容局限于单次对话的局部细节。Dreaming 是离线跑一个更高层次的提炼过程，从已有的 L2 memory 里产出更抽象的长期记忆（用户偏好、规律、关键事实等）。

依赖：
- P1（需要能看到 dreaming 产出了什么）
- P2（dreaming 过程可以用 memory 检索工具作为输入）

实现思路参考：`docs/memory/dreaming-mode-design.md`

---

### P4 — Unit test restructure

**为什么做：** 当前测试全在顶层 `tests/` 目录，和源文件分离。目标是每个 `.py` 文件旁边有对应的 `test_<name>.py`，方便定位和维护。

优先级低，可以在其他开发间隙批量处理，不阻塞任何功能。

---

### P5 — Voice input

**为什么做：** 加入语音作为输入渠道，可以对话式使用 agent。

跟 memory 架构完全正交，不依赖也不影响其他方向。等核心 memory 体系稳定后再做。

实现思路参考：`docs/voice-native-design.md`
