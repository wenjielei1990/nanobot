# Daily Briefing 设计

## 目标

Daily Briefing 是一天开始时的个人简报。它要回答的问题是：

```text
我现在需要知道什么？
```

第一版应该能服务 voice、Telegram 和 Web UI，并且尽量避免用户临时询问时等待所有
数据源实时查询。

## 产品形态

示例语音输出：

```text
早上好。今天 Seattle 最高 72°F，下午转晴，不下雨。
你今天有三个日程：10 点 standup，下午 2 点牙医，晚上 6 点 Costco。
需要注意的是牙医在 Bellevue，建议提前 25 分钟出发。
今天到期的提醒有两个：交水费、买牛奶。
```

简报应该满足：

- 足够短，适合语音播报。
- 足够结构化，适合 Telegram / Web UI 阅读。
- 尽量提前准备，降低用户感知延迟。
- 模块化，方便后续加入新闻、邮件、交通、包裹、账单等来源。

## Prepared + On-Demand 模型

Daily Briefing 应该有两种模式。

### Prepared Briefing

agent 在用户询问前提前生成简报。

示例计划：

```text
06:30  收集 calendar、reminders、weather
07:30  如有必要，刷新 weather
08:00  用户询问时，直接读取 cached briefing
```

提前生成可以显著降低语音交互延迟，也会让助理更像“已经准备好了”。

### On-Demand Fallback

如果用户在简报生成前就询问，系统应该返回一个快速简版。

示例：

```text
我先给你简版：今天上午多云，下午转晴；你有两个日程；提醒里有一项今天到期。
```

系统可以随后在后台补生成完整版本，但不应该让 voice 用户等待新闻、邮件这类慢数据源。

## V1 范围

先从已经比较接近可用的数据源开始：

- weather
- Apple Calendar
- Apple Reminders

如果成本低，可以加入：

- 与今日日程或提醒相关的 shopping lists
- 简单位置上下文，例如用户配置的默认城市/家附近天气

暂缓：

- news
- email
- traffic
- package tracking
- bills / documents
- 精细的位置推断，例如今天在家工作还是去公司、实时通勤路线

新闻和邮件很有价值，但它们涉及更高的延迟、隐私、排序和相关性判断。设计上预留
位置，但不阻塞 V1。

## 架构

Daily Briefing 应该是一个由多个小模块组成的工作流：

```text
BriefingScheduler
  -> BriefingService.prepare(date, profile)
       -> SourceCollectors
       -> BriefingStore
       -> BriefingComposer

BriefingCommand / 自然语言触发
  -> BriefingService.get_or_create(date, mode)
       -> 如果 cached briefing 足够新，直接返回
       -> 否则走 on-demand fallback
```

### BriefingService

`BriefingService` 负责协调整个流程。

职责：

- 判断 cached briefing 是否足够新。
- 收集各个 source snapshot。
- 调用 composer 生成用户可见摘要。
- 写入 briefing artifact。
- 根据 output mode 返回 voice/text 版本。

建议接口：

```python
class BriefingService:
    async def prepare(self, date: str, *, profile: str = "default") -> Briefing:
        ...

    async def get_or_create(
        self,
        date: str,
        *,
        profile: str = "default",
        output_mode: str = "text",
        allow_slow_sources: bool = False,
    ) -> Briefing:
        ...
```

### SourceCollector

每个数据源是一个类似 plugin 的 collector。

建议接口：

```python
class BriefingSourceCollector(Protocol):
    name: str

    async def collect(self, request: BriefingRequest) -> BriefingSourceSnapshot:
        ...
```

示例 collectors：

```text
WeatherCollector
CalendarCollector
RemindersCollector
ShoppingListCollector
LocationContextCollector # future / light V1 optional
NewsCollector          # future
EmailCollector         # future
TrafficCollector       # future
```

Collectors 应该返回结构化 snapshot，而不是直接返回最终文案。

### BriefingComposer

`BriefingComposer` 把 source snapshots 转成用户可见摘要。

它至少应该生成两个版本：

```text
voice_summary
text_summary
```

语音版：

- 短。
- 高信号。
- 除非重要，不读长列表。
- 普通早晨控制在 20-40 秒左右。

文字版：

- 更结构化。
- 可以有 bullet points。
- 可以包含 source 状态和更多细节。

V1 可以先用确定性模板。后续如果用 LLM 做排序和润色，LLM 输入也应该是结构化
snapshots，而不是一堆未经整理的工具输出。

### BriefingStore

`BriefingStore` 存提前生成的简报和 source snapshots。

建议路径：

```text
~/.nanobot/workspace/briefings/YYYY-MM-DD/default.json
```

示例结构：

```json
{
  "date": "2026-06-27",
  "profile": "default",
  "generated_at": "2026-06-27T06:30:00-07:00",
  "valid_until": "2026-06-27T09:00:00-07:00",
  "sources": {
    "weather": {
      "status": "fresh",
      "collected_at": "2026-06-27T06:30:02-07:00"
    },
    "calendar": {
      "status": "fresh",
      "collected_at": "2026-06-27T06:30:04-07:00"
    },
    "reminders": {
      "status": "fresh",
      "collected_at": "2026-06-27T06:30:05-07:00"
    },
    "news": {
      "status": "skipped"
    },
    "email": {
      "status": "skipped"
    }
  },
  "voice_summary": "...",
  "text_summary": "...",
  "source_snapshots": {}
}
```

Store 里要保留每个 source 的状态，这样 agent 可以解释“这是完整简报”还是“这是部分简报”。

## 数据源细节

### Weather

天气应该包含：

- 当前天气状况。
- 最高 / 最低温度。
- 降雨概率。
- 重要提醒：下雨、高温、空气差、大风等。

V1 可以使用现有 weather 能力。后续可以迁到专门的 weather collector，并加缓存。

### Calendar

日历应该包含：

- 今日事件。
- 需要出门、通勤或提前准备的事件。
- 特别早或特别晚的事件。
- 如果能检测，提示冲突或紧凑衔接。

V1 不要过度解释所有日程。语音里可以先说数量，再点名最重要的几个。

### Reminders

提醒应该包含：

- 今天到期。
- 已经过期。
- 高优先级 / flagged。
- 有明确时间的提醒。

普通未定时 todo 不应该默认淹没 morning brief，除非它被标成重要。

### Shopping Lists

购物清单通常只在相关时出现：

- 今天有某个商店相关的 calendar event 或 reminder。
- 有紧急 grocery / household items。
- 用户明确问购物相关内容。

默认不要读完整长购物清单。

### Location Context

位置上下文会显著影响 daily briefing 的质量：

- 天气应该基于用户今天所在的大致区域。
- 如果今天去公司，briefing 可能需要包含通勤、停车、出门时间。
- 如果今天在家工作，briefing 可以减少通勤信息，强调会议、家务、提醒。
- 如果某个 calendar event 有地点，系统可以提醒出发时间或路线风险。

初版不要做复杂实时定位。可以先使用低风险、显式来源：

- config 里的默认 location，例如 `Seattle, WA`。
- calendar event 的 location 字段。
- 用户自然语言说出的状态，例如“今天我在家工作”。
- 未来从手机/房间节点传来的 coarse location。

V1 只需要保证 weather 使用默认 location，并在 calendar event 有明显地点时能提示
“这个日程需要出门”。更精细的“今天在家还是去公司”可以作为 future collector：

```text
LocationContextCollector
```

它输出结构化状态，而不是直接写文案：

```json
{
  "work_location": "home",
  "confidence": "medium",
  "basis": ["user stated today", "no commute event"],
  "location_label": "Seattle, WA"
}
```

这个模块后续可以连接交通、天气、calendar preparation 和 proactive nudges。

### News

未来数据源。

新闻应该按 topic opt-in。泛泛的新闻 dump 很容易变成噪音。

可能的 profiles：

```text
local
technology
AI
finance
world
```

### Email

未来数据源。

邮件要保守：

- 总结重要未读邮件。
- 找出需要回复的邮件。
- 没有明确确认，不发送邮件。
- 隐私和账号权限必须清晰。

邮件排序本身是一个产品能力，不只是接一个 API。

## 触发方式

### 手动触发

自然语言：

```text
今天 brief 一下
早上有什么要注意的？
今天我有什么安排？
```

命令：

```text
/brief
/brief today
```

### 定时准备

使用 nanobot cron 做 agent-executed preparation：

```text
06:30 prepare today's briefing
07:30 refresh weather
```

定时任务只需要写入 `BriefingStore`，不一定主动推送给用户。主动推送应该单独配置。

### 主动推送

未来功能。

示例：

```text
每个工作日 8:00 发 Telegram briefing。
早上 7:00 后用户第一次唤醒 voice daemon 时，播报 morning briefing。
```

主动推送应该 opt-in，并且容易关闭。

## 输出模式

### Voice

Voice mode 优先使用 cached `voice_summary`。

规则：

- 保持简短。
- 只说重要信息。
- 必要时问用户是否需要更多细节。
- 避免长篇新闻/邮件摘要。

### Telegram / Web UI

文字模式可以更结构化：

```text
Weather
Calendar
Reminders
Notes
```

Telegram 里保持简洁但可扫读。

Web UI 未来可以展示 source snapshots 和 source freshness，方便 debug。

## Skill / Command 边界

Daily Briefing 可以通过两种方式暴露：

1. 用户自然语言请求。
2. 确定性 command，例如 `/brief`。

`/brief` 应该是一个 command handler，调用 `BriefingService`。它不应该是任意
skill invocation。

同时可以有一个 `daily-briefing` skill，教 agent 如何理解自然语言 briefing 请求，
以及什么时候调用 briefing service 或相关工具。

## 失败行为

Briefing 应该优雅降级。

例子：

- Weather 失败，但 calendar / reminders 成功。
- Calendar 权限缺失。
- Reminders CLI 不可用。
- News / email 被跳过。

assistant 应该讲用户关心的部分：

```text
我拿到了日程和提醒，但天气暂时取不到。
```

Voice mode 不应该暴露内部路径或工具实现细节。

## 隐私

Briefing 可能组合多个敏感数据源。

初始规则：

- 不主动推送 email/news，除非用户配置。
- 不在共享/公共 channel 中包含私人邮件细节。
- source credentials 不放进 repo context。
- briefing artifacts 存在用户 workspace，不存代码 repo。

未来应该由 source/session 权限决定哪个 channel 可以接收哪些 briefing 细节。

## 实现计划

### Phase 1: Manual Briefing V1

- 添加 `BriefingService`。
- 添加 Weather / Calendar / Reminders collectors。
- 添加 JSON `BriefingStore`。
- 添加 `/brief` command handler。
- 添加自然语言 daily briefing skill guidance。
- 根据 output mode 返回 voice/text summary。

### Phase 2: Prepared Briefing

- 添加 cron job 或 setup command，在早晨前生成 briefing。
- 缓存 source snapshots 和 summaries。
- 语音响应优先使用 cache，降低 latency。
- 如有必要，单独刷新 weather。

### Phase 3: Proactive Delivery

- 允许用户 opt-in 定时 Telegram briefing。
- 添加 per-source / per-channel privacy controls。
- 添加 delivery history，避免重复打扰。

### Phase 4: Slow Sources

- 添加 opt-in news topics。
- 添加 email important-unread summary。
- 如果有价值，添加 traffic / commute。

## Open Questions

- `/brief` 是否默认只看今天，还是支持 tomorrow / this week？
- profile 应该怎么设计：weekday、weekend、travel、workday？
- 语音版最长应该控制在多少秒？
- 日历或 reminders 有重大变化后，是否要自动重新生成 prepared briefing？
- Web UI 是否需要展示 source snapshots 供 debug？
