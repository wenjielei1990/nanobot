# Source / Session Routing Design

## 背景

nanobot 会同时接入多种交流方式：

- local Web UI
- voice daemon
- Telegram / 其他远程通信 app
- 未来的手机端、房间语音节点、硬件设备

这些入口本质上都是在和同一个 nanobot backend 交流。它们的区别是
“消息从哪里来”，而不是“agent 是不是同一个人”。

目前系统里 `session_id` 同时承担了两个角色：

1. 消息来源标识，例如 `telegram:<chat_id>`、`voice:main`
2. 对话上下文标识，例如 `personal:main`、`personal:shopping`

这会带来一个问题：Telegram、voice、Web UI 之间天然形成上下文隔离。
用户在 Telegram 说过的话，切到 voice 继续聊时，agent 不一定能自然看到
刚才的短期上下文。

## 目标

把两个概念拆开：

- **source**：消息来源，描述“谁/哪个入口发来的消息”
- **session**：对话上下文，描述“这条消息应该进入哪条对话线”

目标不是取消 session，而是让 session routing 更明确：

- Web UI 可以继续显式选择 session。
- Telegram / voice 这类没有 session picker 的入口，可以通过 backend 维护
  `source -> current session`。
- `/session`、`/switch`、`/sessions` 这类命令集中在 backend 处理，避免 command
  分散在 comm-gateway、voice daemon、Web UI 里。

## 概念

### source_id

`source_id` 表示消息来源。它应该稳定、可审计、可用于权限控制。

示例：

```text
telegram:<chat_id>
voice:main
web:<client_or_browser_id>
```

source 不等于 session。source 是“联系方式/设备/入口”。`source_id` 可由
`channel:chat_id` 派生，要求稳定、可审计。

### sender_id（principal）

`sender_id` 表示**发消息的人**（principal），是权限/授权的 key。

私聊里 `sender_id` 常常等于 `source_id` 里的 chat_id；但在群聊等场景里，
`source_id`（会话来源）是群，`sender_id`（主体）才是具体的人。授权必须落在
`sender_id` 上，而不是 `source_id`。

三者职责一句话区分：

- `source_id` —— 消息从哪个入口/会话来。
- `sender_id` —— 谁发的（权限以此为准）。
- `session_id` —— 进入哪条对话上下文（最终由 router 决定 `effective_session_id`）。

### requested_session_id

`requested_session_id` 表示客户端显式要求进入的 session。

Web UI 有 session picker，所以它通常会传这个字段。

Telegram / voice 默认不需要传；它们靠 backend 的 source mapping 决定当前 session。

### effective_session_id

`effective_session_id` 是 backend 最终决定使用的 session。

AgentRunner、session lock、trace、turn history、memory recovery、context assembly
都应该使用这个最终值。

## Routing 规则

核心规则：

```text
effective_session_id = SessionRouter.resolve(source_id, requested_session_id)
```

推荐决策顺序：

1. 如果消息显式指定了 `requested_session_id`，优先使用它。
2. 否则查 backend registry：`source_id -> current_session_id`。
3. 如果没有 registry 记录，使用默认 session。

默认 session 建议：

```text
personal:main
```

这样 Telegram、voice 等入口默认进入同一个生活助理上下文。

## 两种客户端模式

### Explicit Session Client

Web UI 属于 explicit session client。

它天然支持 session 列表、创建、切换，所以每条消息都可以显式带上目标 session。

示例：

```text
source_id = web:browser
requested_session_id = personal:shopping
effective_session_id = personal:shopping
```

这种情况下 backend 不需要猜测当前 session。

Explicit client 的 session 选择器是唯一状态源。第一版不支持通过 `/switch`
改变 Web UI 当前选中的 session，避免文本命令和 UI 下拉框形成两个控制源。

如果 Web UI 用户输入：

```text
/switch personal:main
```

backend 应返回引导提示，而不是切换 session：

```text
Web UI uses the session selector. Please switch sessions from the UI.
```

因此第一版不需要 `session.switched` 之类的 control event 来同步前端下拉框。
`effective_session_id` 仍然可以在 outbound event 中返回，用于 debug/trace 展示。

### Implicit Session Client

Telegram、voice daemon 属于 implicit session client。

它们没有天然的 session picker，所以只需要稳定传 source。

示例：

```text
source_id = telegram:123456
requested_session_id = None
```

backend 查 registry：

```text
telegram:123456 -> personal:main
```

最终：

```text
effective_session_id = personal:main
```

## 跨 Channel Transcript 同步

即使多个 source 最终进入同一个 session，也不建议自动把一个 channel 的 transcript
同步到另一个 channel 的 UI。

需要把三层分清楚：

```text
Agent 上下文（session chat history + memory）：共享。
Channel transcript UI：本地，只属于该 channel。
```

- **session chat history**：每条 session 只保留较短的近况（例如最近 8 轮）。多个
  channel 共享同一个 session 时，这部分天然跨 channel 连续——agent 直接就能看到
  另一个 channel 刚说过的话。这是跨 channel 连续性的**主要**来源。
- **memory**：更早的内容沉淀进长期 memory。需要更久以前的上下文时靠 memory；
  agent 也有工具按需调出更早的 chat turns。
- **channel transcript UI**：只是界面层，不互相回灌。

例如：

- Telegram 不需要显示 voice daemon 里的每一句对话。
- Voice daemon 不需要回放 Telegram 的历史。
- Web UI 可以作为 debug/inspection 工具查看完整 session，但这不是每个 channel
  都必须实现的体验。

这个体验更接近真实的人际沟通：电话、短信、当面聊天不会自动彼此回填 transcript，
但同一个人会记得上下文。

需要回顾时，用户可以显式询问：

```text
我们刚才聊到哪了？
我之前是不是说过 Costco 要买什么？
总结一下今天我们聊过的事情。
```

也可以提供确定性的 recall command：

```text
/recap
/recap today
/recap shopping
```

`/recap` 的目标不是同步 UI，而是让 agent 基于 shared session history / memory /
recent activity 生成摘要。

注意：共享 session 时，跨 channel 的连续性已由 session history **自动**提供；
`/recap` 主要用于**显式摘要**或**跨 session**回顾，而不是连续性的前提。这样既保留
跨 channel 连续，又避免自动同步带来的噪音、隐私和顺序一致性问题。

## Backend Command 行为

session 相关 command 应该集中在 backend dispatcher / session router 层。

建议支持：

```text
/session
/sessions
/switch <name>
/new_session <name?>
/recap <scope?>
```

含义：

- `/session`：显示当前 source 正在使用的 session。
- `/sessions`：列出可见 session，以及当前 active session。
- `/switch shopping`：对 implicit client，把当前 source 的 active session 切到
  `personal:shopping`。
- `/new_session project-x`：创建或切换到一个新 session。
- `/recap`：显式请求当前 session / 指定 scope 的跨 channel 摘要。

`/switch` 和 `/new_session` 只对 implicit client 生效。对于 Web UI 这类
explicit client，session 应由 UI session selector 控制。

现有 backend command 仍然保留：

```text
/new
/stop
/help
```

建议语义：

- `/new`：重置当前 effective session。
- `/stop`：停止当前 effective session 的正在运行任务。
- `/help`：展示 backend 支持的 command。

> 已知局限：多个 channel 共享同一个 session（如默认 `personal:main`）时，在某个
> channel 上 `/new` 会重置**所有** channel 共享的那条上下文。这是“单 session 多
> 入口”的副作用，v1 先接受，后续单独优化 `/new` 的作用域。

### Command registry / allowlist

Telegram、Web UI、voice 都可能产生 slash command，但不是所有 slash command
都应该被当成 agent 指令。

> 产品原则：slash command 是给 power user 的**控制/调试面**，不是主要交互方式。
> 目标是自然语言人机交互，尽量让用户**不需要记命令**；能用自然语言表达的就别强迫
> 用命令。命令体系要克制——**首先**保证“不把自然语言/路径误当命令”，其次才是
> “拦住平台命令和手误”。

例如 Telegram 可能出现：

```text
/start
/settings
/privacy
```

这些可能是平台/bot 层面的命令，也可能是用户误输入。backend 不应该把未知
slash command 交给 LLM 自由解释。

推荐策略：

0. **先用轻量解析器判断“这到底是不是命令”**，不要只看 `startswith("/")`。只有首
   token 匹配 `^/[a-z][a-z0-9_]*$`（单个前导 `/`、不含第二个 `/`、小写）才算
   command 候选。这样 `/etc/hosts`、`/Users/foo` 这类路径不会被误判。
1. 候选且命中 allowlist → 确定性处理。
2. 候选但不在 allowlist：
   - 整条消息**就是一个裸命令**（没有其它自然语言），如 `/settings`、`/foo` →
     返回 `Unknown nanobot command: /foo. Try /help.`，不进 agent loop（用来拦
     Telegram 平台命令和手误）。
   - 命令后**跟了自然语言**，如 `/home 帮我看看这个目录下面有什么` → 视为自然语言，
     **照常进 agent loop** 交给 agent（它更可能是个路径问题）。
3. 非候选 → 照常进 agent loop。

allowlist 不应长期维护成一个硬编码字符串列表，而应由已注册的 command
handlers 动态生成：

```text
allowlist = registered command handlers
```

建议第一批注册 handlers：

```text
/start
/help
/stop
/new
/session
/sessions
/switch
/new_session
/recap
```

`/start` 可以作为跨 channel 的轻量入口命令，返回 nanobot 已连接以及可用命令。

这个策略有两个好处：

- command 行为集中、可审计、可测试。
- 防止 Telegram/platform command 被 LLM 当普通用户问题处理。
- 新增 command 时通过注册 handler 扩展，而不是修改一串分散的 if/else。

### Command 模块化

现有 backend 已经有 `CommandDispatcher`，但随着 session command 增加，不建议把
所有逻辑继续堆在一个大函数里。

推荐拆成轻量模块：

```text
nanobot/agent/commands/
  router.py              # parse + allowlist + dispatch
  runtime.py             # /help /start /stop /new
  sessions.py            # /session /sessions /switch /new_session
```

核心接口可以保持简单：

```python
@dataclass
class CommandContext:
    source_id: str
    effective_session_id: str
    client_mode: Literal["explicit", "implicit"]
    channel: str
    chat_id: str
    sender_id: str


@dataclass
class CommandResult:
    handled: bool
    text: str
    effective_session_id: str | None = None


class CommandHandler(Protocol):
    name: str
    aliases: tuple[str, ...]
    description: str

    async def handle(
        self,
        args: list[str],
        ctx: CommandContext,
    ) -> CommandResult:
        ...


class CommandRouter:
    async def dispatch(self, msg: InboundMessage) -> CommandResult | None:
        ...
```

返回值含义：

- `None`：不是 command，继续进入普通 agent loop。
- `CommandResult.handled=True`：command 已处理，返回 assistant response。
- 未知 slash command：也返回 handled response，不进入 LLM。

这样可以把三类逻辑分开：

- command parsing / allowlist
- runtime 控制命令
- session routing 命令

权限检查后续也可以放在 command router 这一层，而不是散在 transport 或 adapter。

### Command 和 Skill 的边界

Slash command 不应该自动映射到同名 skill。

例如未来如果支持：

```text
/alarm 10m take a break
```

它应该由显式注册的 `AlarmCommandHandler` 处理。这个 handler 可以调用底层
reminders/EventKit/timer service，但不应该因为存在一个 `alarm` skill 就自动把
`/alarm` 丢给 LLM 或任意 skill。

边界规则：

- command 是确定性 control/API surface。
- skill 是 agent reasoning 可用的能力说明。
- command handler 可以复用 skill 背后的底层 service / CLI。
- 暴露一个 skill 为 slash command 必须显式写 handler。
- handler 负责参数解析、权限、确认和错误处理。

这样既保留 `/alarm`、`/schedule` 等未来扩展能力，又不会破坏 command 的安全边界。

### Session 生命周期

随着使用时间变长，session 数量会自然增长。session registry 应该从一开始预留
生命周期字段，避免后续只能依赖文件名或最近 transcript 猜测状态。

建议 session metadata：

```json
{
  "session_id": "personal:shopping",
  "title": "Shopping",
  "status": "active",
  "created_at": "2026-06-27T10:00:00-07:00",
  "last_active_at": "2026-06-27T10:30:00-07:00",
  "archived_at": null
}
```

第一版暂不实现 archive / delete。当前阶段先把 source/session routing 和 session
switching 打扎实。

未来可以考虑 archive，不推荐一开始做 hard delete：

```text
/archive_session <name>
/restore_session <name>
```

语义：

- archived session 默认不出现在 `/sessions` 列表里。
- `/sessions --all` 可以显示 archived session。
- archived session 的 transcript、trace、memory 不立即删除。
- 如果 source 当前指向的 session 被 archive，应自动切回默认 session，例如
  `personal:main`。

不建议轻易支持：

```text
/delete_session <name>
```

原因是 hard delete 需要同时处理 session transcript、trace、memory、source mapping
和审计恢复，风险比 archive 高。未来如果需要删除，应做成显式确认流程，并区分：

- 删除 session registry entry
- 删除 transcript / trace
- 删除或保留长期 memory

自动垃圾回收也不建议第一版启用。可以先依赖 `last_active_at` 做观察和 UI 折叠，
以后再考虑长尾 session 自动 archive。

## Protocol 方向

往前看的协议应明确区分 source 和 session。

推荐 inbound message 形态：

```json
{
  "event_type": "user.message",
  "source_id": "telegram:123456",
  "requested_session_id": null,
  "payload": {
    "channel": "telegram",
    "chat_id": "123456",
    "sender_id": "123456",
    "text": "现在几点钟？",
    "media": []
  },
  "metadata": {
    "input_mode": "text",
    "output_mode": "text",
    "timezone": "America/Los_Angeles",
    "location": "Santa Clara, CA"
  }
}
```

backend 解析后生成内部消息：

```text
source_id = telegram:123456
effective_session_id = personal:main
channel = telegram
chat_id = 123456
```

`channel/chat_id` 继续用于回复用户；`effective_session_id` 用于 agent 上下文。

## 需要改动的地方

### nanobot backend

1. 增加 `SessionRouter` / `SessionRegistry`。
2. **流水线顺序固定为：resolve `effective_session_id` → command dispatch → agent
   loop**；命令必须作用在 `effective_session_id` 上，所以解析要在 dispatch 之前。
3. 复用现有 `InboundMessage.session_key_override` 作为 `requested_session_id`
   （改名即可），现有默认 `f"{channel}:{chat_id}"` 即 `source_id`；不必新造字段。
4. 扩展 `CommandDispatcher`：严格 allowlist + 命令检测解析器（见上），支持 session
   routing commands；`client_mode`（explicit / implicit）由 backend 按 channel 推断，
   不信任入站自报。
5. 让 `RuntimeRequest.session_key` 取值为 `effective_session_id`。
6. 让 trace / memory / session lock 继续依赖 `RuntimeRequest.session_key`。

### WebSocket transport

1. inbound contract 增加 `source_id` 和 `requested_session_id`。
2. `session_id` 不再同时承担 source/session 两种语义。
3. outbound event 需要带上 `effective_session_id`，方便 UI/debug 展示。

### Web UI

1. 继续显式传当前选中的 session。
2. 同时传自己的 `source_id`。
3. UI 展示可以使用 backend 返回的 `effective_session_id`。

### voice daemon

1. 传稳定的 `source_id`，例如 `voice:main`。
2. 默认不传 `requested_session_id`。
3. `/switch` 等语音转写出来的 command 交给 backend 处理。

### comm-gateway / Telegram

1. 传稳定的 `source_id`，例如 `telegram:<chat_id>`。
2. 默认不管理 session mapping。
3. 不过滤 slash command，让 backend dispatcher 统一处理。
4. 继续负责认证、allowlist、平台消息收发。

## 数据存储

Session registry 可以先用 workspace 下的 JSON 文件：

```text
~/.nanobot/workspace/session_registry.json
```

示例：

```json
{
  "sources": {
    "telegram:123456": {
      "current_session_id": "personal:main"
    },
    "voice:main": {
      "current_session_id": "personal:main"
    }
  },
  "sessions": {
    "personal:main": {
      "title": "Personal Main"
    },
    "personal:shopping": {
      "title": "Shopping"
    }
  }
}
```

registry 是并发写入点（voice 与 telegram 可能同时 `/switch`），写入用“临时文件 +
原子 rename”并加单写锁，避免 read-modify-write 丢更新。

后续如果 memstore 成为主状态库，可以再把 registry 迁入 memstore。

## 权限模型

这个设计为后续权限集中化留出入口。

授权判断以 `sender_id`（principal，即“谁”）为 key，而不是 `source_id`（会话来源 /
chat_id）。私聊里两者常一致，群聊里 `source_id` 是群、`sender_id` 才是人，权限必须
落在人身上。

未来可以在 backend 判断：

- source 能否访问某个 session
- source 能否创建 session
- source 能否切换到 shared session
- source 是否只能访问 private session

comm-gateway 仍然做平台级认证；backend 做 agent/session 级授权。

## 实现顺序

推荐分阶段实现：

1. 增加内部 `source_id / requested_session_id / effective_session_id` 概念。
2. 实现 `SessionRouter.resolve(...)`，先支持默认 `personal:main`。
3. 接入 Telegram / voice，让它们默认走 backend session routing。
4. 扩展 backend command：`/session`、`/sessions`、`/switch`。
5. 调整 Web UI protocol，让显式 session 继续优先。
6. 增加 registry 持久化和权限规则。

> 第 1+2 步建议合成**一个独立、可回滚的 PR**：只做字段改名 + `resolve` 返回恒等
> （默认 `personal:main`），不动 command、不动 UI。它会改变
> `RuntimeRequest.session_key` 的取值口径，牵动 trace / lock / memory / session
> 文件路径，值得单独压一版稳住，再叠加 `/switch`、registry、权限。

## 最终实现的行为（as-built）

这一节记录代码里**实际落地**的行为，和上面的设计对齐。

### 四个概念

| 概念 | 含义 | 谁产生 |
|------|------|--------|
| transport `session_id` | **连接键**——WS 绑定 + 把回复发回正确连接。**不再是 agent session** | 客户端（连接标识） |
| `source_id` | 消息从哪来，默认 `channel:chat_id`（可被显式 `source_id` 覆盖）。稳定，用于路由 + 将来审计/权限 | 后端推导 or 客户端显式 |
| `requested_session_id` | 客户端**显式要进**的 session（= `InboundMessage.session_key_override`）。只有带选择器的客户端才发 | 显式客户端（Web UI 选择器） |
| `effective_session_id`（= `RuntimeRequest.session_key`） | 后端真正用于 **session lock / history / memory / trace** 的值 | `SessionRouter.resolve()` 算出 |

### 解析规则（`SessionRouter.resolve(source_id, requested_session_id)`）

```text
1. requested_session_id 有值        → 用它            （显式优先）
2. 否则 registry 里有 source_id     → 用映射目标       （/switch 写的，已持久化）
3. 否则 source_id 的 channel ∈ SHARED_SESSION_CHANNELS{telegram, voice}
                                    → personal:main   （共享默认）
4. 否则                             → source_id 本身   （按来源隔离）
* system 消息（cron）整个跳过 router，保留自己的 channel:chat_id
```

### 各 source 怎么走（默认，未 /switch）

| Source | channel | transport session_id | requested | source_id | effective session | 隔离/共享 |
|--------|---------|----------------------|-----------|-----------|-------------------|-----------|
| Telegram | telegram | `telegram:{chat}`（连接） | 无 | `telegram:{chat}` | **personal:main** | 与 voice 共享 |
| Voice | voice | voice key（连接） | 无 | `voice:{key}` | **personal:main** | 与 telegram 共享 |
| Web UI | ws | sessionId（连接） | **sessionId**（选择器） | `ws:{sessionId}` | = sessionId | 每个 tab 各自一个 session |
| CLI（`nanobot agent`） | cli | —（不走 WS，直连 bus） | 无 | `cli:{chat}` | `cli:{chat}` | 隔离 |
| cron / system | system | — | — | — | `cron:{job}` | 自己独立，绕过 router |

### 关键不变量

- **共享 = 共享上下文**：telegram 和 voice 都落到 `personal:main`，读写同一份 session
  history + memory；在 telegram 说过的话，voice 接着聊 agent 能看到。
- **回复永远按来源地址走**：effective session 是 `personal:main`，但回复用
  `channel/chat_id`（telegram 的回 telegram、voice 的回 voice），不会串台。
- **`/switch` 是 per-source 覆盖**：telegram 上 `/switch shopping` →
  `registry[telegram:{chat}] = personal:shopping`，只这一个来源改道（规则 2 压过共享
  默认），写进 `~/.nanobot/workspace/session_registry.json`，重启不丢。
- **隐式/显式客户端**：telegram、voice 是隐式（不发 requested，后端帮它们路由）；
  Web UI 是显式（选择器发 requested，自己说了算）；CLI 默认隔离，想进别的 session 用
  `--session`。
- **权限将来按 `sender_id`**（谁发的）判断，而不是 `source_id`（哪个会话来的）；
  目前只留了口子，未实现。

### 尚未实现（设计里标注为后续）

- 权限模型（按 `sender_id` 的 source→session 授权）。
- `/new` 在共享 session 下的作用域（目前会重置所有共享该 session 的 channel）。
- session 生命周期（archive / delete）。
- voice 的自然语言切 session（语音没有 `/` 命令，需 NL 意图识别）。

## 总结

source 和 session 应该是独立概念：

- source 描述消息从哪里来。
- session 描述消息进入哪条对话上下文。

Web UI 可以显式选择 session；Telegram 和 voice 通过 backend 维护当前 active
session。session command 集中在 backend 管理，这样未来权限、审计、多端体验都会
更清晰。
