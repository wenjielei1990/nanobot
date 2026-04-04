# Chat Turn UI Projection Design

状态：草稿  
日期：2026-04-03  
目的：统一本地 Web UI 中“实时聊天”和“reload 后恢复聊天”的显示模型，避免直接把 raw transcript entries 渲染成混乱的消息流。

## 1. 背景

当前系统里有两种相关但不相同的数据形态：

1. `TranscriptStore`
   - 保存完整、精确、append-only 的原始会话历史
   - 包含：
     - user message
     - assistant tool-call message
     - tool result
     - final assistant message
2. Web UI 聊天视图
   - 面向人类阅读
   - 需要整洁、稳定、可理解

如果把 transcript 直接作为聊天 UI 的渲染输入，会出现几个问题：

1. 空的 assistant tool-call message 会直接出现在聊天流中
2. tool result 会把主对话区域冲散
3. 实时聊天和 reload 恢复后的显示容易不一致
4. 聊天页会变成“系统内部消息浏览器”，而不是“对话视图”

因此需要一层明确的 **UI projection**：

**Transcript 是 source of truth，Chat UI 展示的是 turn-level projected view。**

## 2. 设计目标

1. 聊天页整洁，不直接暴露所有 raw transcript entries
2. 中间过程仍然可见，但默认折叠
3. 实时聊天和 reload 恢复使用同一套显示规则
4. Transcript 保持精确，不为了 UI 显示去修改持久化格式
5. `Turn Debug` 面板继续承担 raw / trace / provider / tool 细节展示

## 3. 非目标

这份设计不打算：

1. 改 transcript 的持久化格式
2. 把聊天页变成完整 transcript inspector
3. 在第一阶段引入复杂的 server-side turn materialization store
4. 用 UI 投影反向影响 transcript 的 exact history 记录

## 4. 核心原则

### 4.1 Transcript 继续是 raw source of truth

聊天恢复、debug、recovery 都以 transcript 为基础。  
UI 只做读取和投影，不改变 transcript 记录内容。

### 4.2 Chat UI 不直接渲染 raw transcript entries

聊天页渲染的应该是：

- user-facing turn card
- intermediate activity fold
- final assistant answer

而不是一长串 raw event / message rows。

### 4.3 实时流和 reload 恢复必须走同一套 projection

这是这次设计最关键的约束：

1. 实时聊天时不要直接 append “UI message rows”
2. reload 恢复时也不要单独搞另一套 transcript -> bubble 逻辑
3. 两条路径都应该先生成统一的 `ChatTurnView`

## 5. 目标 UI 结构

每一轮聊天统一显示成一个 `Turn Card`：

1. `User message`
2. `Process`
   - 可折叠
   - 默认收起
   - summary 始终可见
3. `Final assistant message`
   - 默认展开

示意：

```text
[User]
How is the weather tomorrow at Santa Clara?

[Process ▸ Used tools: read_file, exec]

[Assistant]
Tomorrow in Santa Clara ...
```

## 6. `Process` 折叠区的设计

### 6.1 默认行为

1. 默认收起
2. summary 一行始终可见
3. 点击后可展开查看中间过程

### 6.2 summary 内容

实时执行中可显示：

1. `Thinking...`
2. `Calling read_file...`
3. `Running 2 tools...`

turn 完成后可显示：

1. `Used tools: read_file, exec`
2. `1 assistant tool-call message`
3. `2 intermediate steps`

### 6.3 `Process` 内容里放什么

折叠栏里包含：

1. 空的 assistant tool-call message
2. tool activity
3. tool result preview
4. 中间 progress / reasoning 片段

默认不直接占据主对话区域。

## 7. 统一的前端投影模型

前端应该引入一个统一的 view model，例如：

```ts
type ChatTurnView = {
  turnId: string | null;
  sessionId: string;
  status: "in_progress" | "completed" | "error";
  userMessage: ChatMessageView | null;
  processSummary: string;
  processItems: ProcessItemView[];
  finalAssistantMessage: ChatMessageView | null;
  traceId: string | null;
  timestamps: {
    startedAt?: string;
    completedAt?: string;
  };
};
```

这里的 `processItems` 只是 UI 展示层的数据，不要求和 transcript entry 一一等价。

## 8. 两条输入路径都走同一个 projector

### 8.1 实时路径

输入来源：

1. `message.accepted`
2. `progress`
3. `assistant.final`
4. `turn.complete`
5. future: tool-specific WS events（如果后面增加）

这些实时事件不应该直接变成最终聊天卡片，而应该：

1. 定位到当前 turn
2. 更新 `ChatTurnView`
3. 让聊天页只渲染 turn card

### 8.2 reload 恢复路径

输入来源：

1. transcript entries
2. 可选的 session checkpoint 辅助信息

这条路径也应该：

1. 先 `transcript -> ChatTurnView[]`
2. 再渲染 turn card

### 8.3 结论

**实时事件和 transcript 恢复必须共享同一个 projection policy。**

## 9. transcript -> turn 的投影规则

### 9.1 turn 边界

最小规则：

1. 遇到 `user` 开始一个新 turn
2. 之后直到下一个 `user` 之前的 entries，都归属于这个 turn

### 9.2 显示优先级

1. `user` 总是显示在主卡片中
2. 最终 assistant 文本优先显示为 `finalAssistantMessage`
3. 空 assistant tool-call message 进入 `processItems`
4. tool result 进入 `processItems`
5. 如果没有 final assistant 文本，也允许 turn 只有 user + process

### 9.3 默认隐藏项

聊天主视图默认不直接展开：

1. empty assistant tool-call message
2. raw tool result
3. 中间 reasoning / progress 细节

这些都放入 `Process` 折叠区。

## 10. progress 的定位

`progress` 是 transient UI signal，不是 transcript truth。

因此建议：

1. 实时聊天时，progress 作为当前 turn 的中间状态显示
2. turn 完成后，progress 折叠进 `Process`
3. reload 后不强求逐条重建 progress
4. reload 后只保留稳定的中间过程摘要和 transcript-derived process items

这意味着：

**聊天页保证结构一致，不保证 progress 的逐字逐条重放。**

## 11. 与 Turn Debug 的关系

聊天页和 debug 面板职责应保持清晰分工：

### 聊天页

1. user message
2. process fold
3. final assistant message

### Turn Debug

1. raw request
2. preflight
3. assembled context
4. provider calls
5. tool steps
6. final event
7. raw trace details

因此：

**聊天页提供“整洁可读视图”，Turn Debug 提供“完整系统内部视图”。**

## 12. 推荐实施顺序

### Phase 1: 前端本地 projector

1. 引入 `ChatTurnView`
2. 把当前聊天渲染改成 turn cards
3. transcript reload 先走本地 projector
4. 实时事件也改成更新 turn cards

### Phase 2: 折叠式 process UI

1. `Process` summary
2. `Process` details 展开
3. 工具活动和空 assistant tool-call 收到统一容器里

### Phase 3: 后端可选 turn materialization

如果前端 projector 变复杂，再考虑后端返回：

1. `entries`
2. `display_turns`

但这不是第一阶段必需。

## 13. 为什么先前端做，而不是后端先物化

因为当前阶段更重要的是：

1. 先找到合适的 UI 投影规则
2. 先验证这种显示方式是否顺手
3. 避免过早把尚未稳定的显示策略固化进后端 API

因此第一阶段推荐：

**后端继续返回 transcript，前端先完成统一 projection。**

## 14. 成功标准

这一阶段完成后，应满足：

1. 实时聊天和 reload 恢复后的主聊天页显示风格一致
2. 主视图不再被 raw tool / empty assistant message 冲散
3. 中间过程仍然可见，但默认折叠
4. `Turn Debug` 继续提供原始细节，不受影响

## 15. 一句话结论

**聊天页应该展示“按 turn 整理后的对话视图”，而不是 raw transcript entries；并且实时流和 reload 恢复必须共享同一套 turn-level projection 规则。**
