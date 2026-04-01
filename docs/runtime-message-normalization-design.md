# Runtime Message Normalization Design

## 背景

当前 nanobot 里已经存在多种“消息形态”，但还没有被正式分层：

1. **Transport / Bus 消息**
   - `InboundMessage`
   - `OutboundMessage`
   - 位置：
     - [events.py](/Users/wenjielei/Projects/claw/nanobot/nanobot/bus/events.py)

2. **LLM runtime 消息**
   - `ContextAssembler` 组出来的 `list[dict]`
   - `AgentLoop` / tools / provider 会继续修改这些 dict
   - 位置：
     - [context.py](/Users/wenjielei/Projects/claw/nanobot/nanobot/agent/context.py)

3. **Provider 请求消息**
   - 会经过 `_sanitize_request_messages()`、`_sanitize_empty_content()`
   - 位置：
     - [base.py](/Users/wenjielei/Projects/claw/nanobot/nanobot/providers/base.py)

4. **Session 持久化消息**
   - `persist_turn_messages()` 会再次做裁剪和转换
   - 位置：
     - [jsonl_session_store.py](/Users/wenjielei/Projects/claw/nanobot/nanobot/session/jsonl_session_store.py)

这说明：

- 运行时内部已经不只有一种消息语义
- 但中间还缺一个正式、稳定的“内部标准消息层”

## 问题

当前问题不是“消息不能用”，而是：

### 1. normalization 分散

现在消息转换逻辑散在多个模块里：

- `ContextAssembler`
- `LLMProvider`
- `SessionStore`
- `TransportOutboundEvent`

这会导致：

- 规则容易重复
- 不同路径行为可能不一致
- 新增消息能力时容易漏改

### 2. 内部 runtime message 还是裸 `dict`

这意味着：

- 缺少明确边界
- 类型约束弱
- provider / persistence / transport 的差异被隐藏在 if/else 里

### 3. 后续复杂度会继续上升

后面很可能还会继续加：

- multimodal 内容
- richer tool call / tool result
- reasoning / thinking blocks
- private mode redaction
- per-turn memory ingest
- completion / progress / system event

如果没有正式中间层，复杂度会继续散开。

## 目标

这次设计的目标不是重写消息系统，而是：

1. 增加一个正式的 **runtime internal message layer**
2. 明确 transport / runtime / provider / persistence 之间的边界
3. 让 normalization 成为显式模块，而不是 scattered helper
4. 用渐进方式落地，不大改现有主路径

## 非目标

这次设计 **不** 追求：

- 一次性替换全部 `dict` 消息
- 重写 bus/transport 协议
- 重写 provider 接口
- 引入复杂模板/DSL/事件总线
- 一步做成非常复杂的 class hierarchy

## 推荐分层

### 1. Transport Layer

继续保留当前：

- `InboundMessage`
- `OutboundMessage`

职责：

- 作为 transport / bus envelope
- 承载路由信息：
  - `channel`
  - `chat_id`
  - `sender_id`
  - transport metadata

原则：

- transport layer 不负责承载全部内部语义
- 不要求 provider/persistence 直接消费它

### 2. Runtime Layer

新增一层：

- `RuntimeMessage`

职责：

- 作为 agent runtime 内部的标准消息形态
- 被 `AgentLoop`、`ContextAssembler`、`SessionStore`、`MemoryBackend`、provider adapter 共同理解

这一层应该表达的内容包括：

- role
- content
- timestamp
- metadata
- optional tool calls
- optional tool result linkage
- optional media

### 2.5 `RuntimeMessage` 与 `RuntimeEvent` 的区分

随着 transport 也开始接入内部 canonical layer，需要明确区分两类对象：

#### `RuntimeMessage`

表示：

- conversation state
- prompt 内容
- tool result
- session 持久化消息
- memory / consolidation 可能消费的消息

典型例子：

- user message
- assistant message
- tool result
- system message

一句话：

**`RuntimeMessage` 是内部对话内容对象。**

#### `RuntimeEvent`

表示：

- runtime 对外发出的信号
- transport / UI / client 关心的输出事件
- 不一定属于 conversation state

典型例子：

- `assistant.final`
- `progress`
- `turn.complete`
- `error`

一句话：

**`RuntimeEvent` 是内部运行时事件对象。**

#### 为什么不能合并成一个

有些东西明显是事件而不是对话内容，例如：

- `progress`
- `turn.complete`

它们不应该：

- 进入 prompt
- 进入 session transcript
- 进入 memory consolidation

反过来，`user/assistant/tool` message 又明显属于 conversation state，而不只是 transport 信号。

因此：

- `RuntimeMessage` 解决“内部到底有什么对话消息”
- `RuntimeEvent` 解决“runtime 对外到底发出了什么事件”

一句话：

**message 是内容，event 是信号。**

### 3. Provider Layer

保留 provider 最终仍然接收 provider-safe 的 message dict。

但转换不再由调用点临时完成，而是统一通过：

- `MessageNormalizer.to_provider_messages(...)`

职责：

- 过滤 provider 不支持的字段
- 处理空内容
- 处理 assistant/tool message shape
- 将 runtime message 渲染为 provider wire format

### 4. Persistence Layer

session store 最终仍然持久化 JSON-serializable entry。

但转换不再由 `persist_turn_messages()` 内部直接手搓，而是统一通过：

- `MessageNormalizer.to_session_entries(...)`

职责：

- 去掉 runtime-only metadata
- 去掉 runtime context 注入段
- 统一 tool result truncation
- 统一图片 / multimodal 降级表示

## 推荐的数据模型

第一阶段不建议做很重的继承体系。

推荐先用一个轻量 dataclass：

```python
@dataclass
class RuntimeMessage:
    role: str
    content: Any
    timestamp: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    tool_call_id: str | None = None
    name: str | None = None
    media: list[str] = field(default_factory=list)
```

后面如果复杂度继续上升，再演进到：

- `RuntimeUserMessage`
- `RuntimeAssistantMessage`
- `RuntimeToolMessage`
- `RuntimeSystemMessage`

## 推荐的 MessageNormalizer 边界

新增一个很薄的模块，例如：

- `nanobot/agent/messages.py`
- 或 `nanobot/runtime/messages.py`

里面先只做两件事：

### 1. `to_provider_messages(...)`

输入：

- `list[RuntimeMessage]`

输出：

- `list[dict[str, Any]]`

职责：

- provider-safe 过滤
- content shape 规范化
- assistant/tool_calls 格式化

### 2. `to_session_entries(...)`

输入：

- `list[RuntimeMessage]`

输出：

- `list[dict[str, Any]]`

职责：

- session-safe 裁剪
- runtime-context removal
- tool result truncation
- image placeholder normalization

后续再考虑是否增加：

- `from_inbound_message(...)`
- `to_outbound_message(...)`

### 3.5 Transport / Event Layer

如果 transport 也接入 canonical layer，推荐再引入：

- `RuntimeEvent`
- `RuntimeEventNormalizer`

职责：

- 将 runtime canonical event 渲染为当前 `OutboundMessage`
- 再由 transport 层将 `OutboundMessage` 映射为 `TransportOutboundEvent`

推荐路径：

- `RuntimeEvent`
  ->
- `OutboundMessage`
  ->
- `TransportOutboundEvent`

而不是让 transport 长期直接从 `OutboundMessage.metadata` 猜全部运行时语义。

## 和现有模块的关系

### `InboundMessage` / `OutboundMessage`

继续存在，不替换。

它们是：

- transport envelope

不是：

- runtime canonical message

如果后续 transport 升级，则它们更适合作为：

- transport / bus envelope

而不是：

- runtime canonical event

### `DefaultContextAssembler`

后续应逐步改成：

- 消费 `RuntimeMessage`
- 输出 provider-ready message 前，经过 normalizer

但第一阶段不要求大改。

### `JsonlSessionStore`

后续应逐步改成：

- 不再直接操作裸 provider-style dict
- 而是消费 runtime message，再调用 normalizer 生成 session entry

### `LLMProvider`

provider 层继续吃 dict，但：

- dict 不再由调用点自由拼装
- 而由统一 normalizer 生成

### `RuntimeEventNormalizer`

后续如果 transport 接入 canonical layer，则：

- `AgentRunner`
- `AgentLoop` 的 progress/final/error/completion
- `CommandDispatcher`
- transport mapping

都应优先走 `RuntimeEventNormalizer`

## 第一阶段修改方案

推荐第一阶段只做这些：

1. 定义 `RuntimeMessage`
2. 新增 `MessageNormalizer`
3. 先接两条路径：
   - runtime -> provider
   - runtime -> session
4. 暂时不改 transport 层
5. 暂时不全面替换 `ContextAssembler` / `AgentLoop` 内部所有 dict

也就是说，第一阶段目标是：

- 先把“标准内部消息层”立住
- 再逐步让现有代码迁移过来

## 第二阶段修改方案

在第一阶段稳定后，再考虑：

1. `ContextAssembler` 改为显式输出 runtime message
2. transport mapping 也统一走 normalizer
3. 明确 system/progress/completion/error 等 runtime event 形态
4. 视复杂度决定是否拆成多个 RuntimeMessage 子类

## 风险与取舍

### 风险 1：过早抽象

如果一上来就想把所有消息都 class 化，scope 会变大。

规避方式：

- 第一阶段只引入轻量 runtime model
- 只接最值得统一的两条路径

### 风险 2：中间层过多

如果 transport/runtime/provider/persistence 四层都同时大改，开发体验会变差。

规避方式：

- transport 先不动
- 先只治理 runtime -> provider / persistence

### 风险 3：dict 和 class 长期双轨并存

这是迁移期不可避免的问题。

规避方式：

- 明确 `RuntimeMessage` 是长期方向
- 每次新逻辑优先落在 normalizer 上

## 最终判断

当前 nanobot 已经隐含存在：

- transport message
- runtime message
- provider message
- session entry

只是 runtime message 这一层还没有被正式建模。

因此最合理的下一步不是重写消息系统，而是：

**补一个正式的 `RuntimeMessage + MessageNormalizer` 层，先统一 provider 和 persistence 两条核心出口，再逐步把 transport 和 assembler 接进来。**
