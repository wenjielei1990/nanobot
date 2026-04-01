# 09 Session Persistence 借鉴笔记

状态：草稿  
日期：2026-03-31  
来源：

- `/Users/wenjielei/Projects/claw/claude-reviews-claude/architecture/zh-CN/09-session-persistence.md`

目的：

- 提炼 Claude Code 会话持久化系统中最值得借鉴的设计
- 对照 nanobot 当前 `SessionStore` 的实现方式
- 总结哪些方向值得逐步演进，哪些暂时不适合直接照搬

## 1. 结论先行

这篇文档最重要的结论不是：

- Claude Code 用了 JSONL

而是：

**Claude Code 把 session persistence 当成一个“日志、恢复、索引、分支、性能”问题来设计，而不是简单的对象序列化问题。**

它当前的核心模型是：

1. append-only JSONL
2. 每条消息/元数据都是独立 entry
3. 用 `uuid -> parentUuid` 形成会话链
4. listing path 和 restore path 分离
5. 主线程 transcript 和 sidechain transcript 分层

这和 nanobot 当前的 session 模型差异很大，也很值得借鉴。

## 2. Claude Code 的 session persistence 在做什么

从这篇文档看，它的会话持久化系统可以理解成 4 层。

## 2.1 写入层：append-only transcript log

正常写入路径是：

- `recordTranscript()`
- `insertMessageChain()`
- `appendEntry()`
- 写入队列（100ms 合并）
- JSONL 文件

关键点：

- 正常运行时不是整文件重写
- 而是把新 entry 追加到现有文件尾部
- 异步写入队列还会做短窗口合并

这让它天然具备：

- 更好的 crash safety
- 更低的写入放大
- 更适合长期会话增长

## 2.2 恢复层：从日志重建对话链

恢复不是“反序列化一个 Session 对象”，而是：

1. 读 JSONL
2. 解析成 `Map<UUID, Msg>`
3. 找叶子节点
4. 沿 `parentUuid` 向根回溯
5. 反转得到按时间顺序的对话链
6. 再做中断检测、过滤和补救

这意味着：

**恢复是一条正式流水线，不是读文件后的附带动作。**

## 2.3 轻量索引层：只读头尾 64KB

Claude Code 很明确地区分了：

- 完整恢复路径
- 会话列表路径

为了让 `--resume` 会话选择器在大量会话下仍然快，它不会完整加载每个 JSONL，而是：

- 只读头部 64KB
- 只读尾部 64KB
- 从中提取：
  - first prompt
  - title
  - last prompt
  - timestamps
  - tags

这说明：

**会话列表和会话恢复，不应该共用同一条重型读取路径。**

## 2.4 层级化 transcript：主线程与 sidechain 隔离

主线程消息和子智能体/侧链消息，不是混在一个大文件里，而是按层级分开：

- 主会话 transcript
- subagent transcript
- workflow transcript
- remote-agent metadata

这使得：

- 子智能体恢复可以独立做
- 主线程不必总带着全部 sidechain 内容
- 会话分叉和工作流更容易管理

## 3. 当前 Nanobot 的实现方式

当前 nanobot 的默认实现主要在：

- `/Users/wenjielei/Projects/claw/nanobot/nanobot/session/jsonl_session_store.py`
- `/Users/wenjielei/Projects/claw/nanobot/nanobot/session/session.py`

现有模型更像：

1. 以 `Session` 对象为中心
2. 内存里维护 `session.messages`
3. 每轮 turn 后调用 `save(session)`
4. `save()` 整份重写 `sessions/<key>.jsonl`
5. `last_consolidated` 决定 prompt 时忽略哪些旧消息

也就是说，nanobot 现在更像：

**对象快照式 session store**

而 Claude Code 更像：

**append-only event log + recovery engine**

## 4. 两者最关键的差异

## 4.1 写入模型不同

Claude Code：

- append-only
- 局部追加
- 队列合并

Nanobot：

- 修改内存中的 session 对象
- 每轮整文件重写

后果：

- nanobot 写入成本随着 session 增长线性上升
- Claude Code 更适合长时运行和大体量 transcript

## 4.2 恢复模型不同

Claude Code：

- 从 event log 重建 conversation chain
- 恢复本身是正式 subsystem

Nanobot：

- 直接读回 metadata + messages
- 恢复更像 Session 反序列化

后果：

- nanobot 当前恢复实现更简单
- 但分支、sidechain、复杂恢复能力较弱

## 4.3 listing 和 restore 的分离程度不同

Claude Code：

- 明确区分轻量会话列表读取和完整恢复

Nanobot：

- 当前 `list_sessions()` 仍然更接近“读会话文件做解析”

后果：

- nanobot 以后会话一多，列表性能会更早遇到压力

## 4.4 transcript 层级不同

Claude Code：

- 主线程与 sidechain transcript 分离

Nanobot：

- 当前主要还是单一 session 文件
- subagent/background work 还没有落到正式 transcript hierarchy

## 5. 最值得借鉴的点

## 5.1 Append-only 写入模型

这是最现实、最直接的借鉴点。

原因：

- 你前面已经注意到当前 nanobot 每轮整文件重写的问题
- append-only 更适合：
  - 长会话
  - crash safety
  - 后续 replay/recovery

建议：

- 先把它作为 session persistence 的主演进方向保留下来

## 5.2 会话列表和完整恢复分离

这是另一个高价值借鉴点。

原因：

- listing 和 restore 的目标不同
- 一个追求快，一个追求完整

建议：

- 后续 session listing 优化时，不要沿用完整读取路径
- 可以考虑轻量 metadata 路径

## 5.3 把 session 看成 event log，而不只是对象快照

这个理念很重要。

当前 nanobot 里 session 更像：

- 一个内存对象
- 定时/每轮保存成快照

Claude Code 的设计则提醒我们：

- session 也可以被看成一条事件日志
- 元数据和消息都可以成为 entry

这对后面做：

- replay
- resume
- compaction record
- richer metadata

都很有帮助。

## 5.4 主线程 transcript 与 sidechain transcript 分离

这一点对 nanobot 的未来也很重要，尤其是如果你们后面要做：

- subagent
- background jobs
- workflow agents

建议：

- 先在设计上保留这个方向
- 不必马上上代码

## 5.5 恢复作为正式 subsystem

Claude Code 的恢复不是附带功能，而是完整的恢复流水线。

对 nanobot 的启发：

- 以后真正做 resume/replay 时，不要只把它当“加载 JSON”
- 应该明确：
  - 恢复语义
  - 恢复边界
  - 中断检测
  - sidechain 处理

## 6. 对 Nanobot 最现实的建议

## 建议 1：先解决写入模型问题

这是当前最值得推进的一步。

可以考虑的路径：

1. physical compaction
2. append-only JSONL
3. active log + archive split
4. 长期再看 SQLite

这和已有文档：

- `/Users/wenjielei/Projects/claw/nanobot/docs/session-persistence-optimization-design.md`

是直接相关的。

## 建议 2：明确 transcript / persisted session / memory 的概念区分

当前 nanobot 里这三者虽然已经开始区分，但还没有完全在代码和设计语言里站稳。

建议：

- 继续把它们视为三个不同概念：
  - active transcript
  - persisted session
  - long-term memory

这样以后重构 storage 时不容易混乱。

## 建议 3：未来把 sidechain transcript 当成一级对象

如果后面要做更强的多 agent/background orchestration：

- 不要把所有消息都塞回主 session 文件
- sidechain transcript 应该有自己的归属

## 建议 4：列表优化不要等到文件变大才想起

当前可以不急着实现，但在设计上要记住：

- listing path
- restore path

应该是两条不同路线。

## 7. 暂时不建议直接照搬的点

## 7.1 不建议现在就引入完整 parent-UUID 链

原因：

- 这个能力很强，但跃迁幅度比较大
- 当前 nanobot 还没到非做不可的时候

现在更现实的顺序是：

1. 先解决写入模型
2. 再做 listing/restore 分离
3. 后面才考虑 richer chain model

## 7.2 不建议现在就把所有 metadata event 化

原因：

- 会一下子把 session store 复杂度拉高
- 当前更重要的是先把 transcript 和 persistence 基础做稳

## 7.3 不建议现在就做完整恢复引擎

原因：

- 当前 session 系统还没演进到那一步
- 过早做重型恢复，会引入大量前置复杂度

## 8. 推荐借鉴顺序

如果按现实落地顺序排：

1. append-only 或 compacted append persistence
2. listing path 和 restore path 分离
3. transcript / persisted session / memory 概念继续分离
4. sidechain transcript 作为未来方向
5. 更晚再考虑 richer chain-based recovery

## 9. 最终判断

这篇 session persistence 文档对 nanobot 最重要的启发是：

1. 会话存储应该被视为日志系统，而不只是对象序列化；
2. 长会话的写入模型和恢复模型必须认真设计；
3. listing 和 restore 是两条不同性能目标的读路径；
4. transcript、session、memory 最终不应混为一体；
5. 长期运行 agent 的“记忆机构”本身就是一等架构问题。

一句话总结：

**对 nanobot 来说，最值得借鉴的不是 Claude Code 具体用了哪种 JSONL 细节，而是它把 session persistence 当成长期运行系统里的核心基础设施来设计。**
