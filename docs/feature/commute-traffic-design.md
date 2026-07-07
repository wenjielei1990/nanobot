# Commute Traffic 设计

## 背景

Nanobot 作为日常生活助理，除了天气、日历、提醒事项之外，还应该能回答一个很高频的
问题：

```text
现在去公司堵不堵？
```

这类问题通常发生在早上出门前、下班前、或者 daily briefing 里。用户真正关心的不是完整
导航，而是一个快速判断：

- 现在去公司大概要多久？
- 比平时慢多少？
- 是否明显拥堵？
- 需不需要早点出门？

## 目标

V1 目标是提供一个稳定、低成本、可解释的通勤交通查询能力。

典型回答：

```text
现在去公司大概 32 分钟，比正常多 8 分钟，有点堵。
```

或者：

```text
现在回家大概 24 分钟，交通正常。
```

## 非目标

V1 不做：

- 车载导航。
- 地图路线渲染。
- 多段复杂路线规划。
- 自动替用户选择出发时间。
- 对外暴露用户家庭和公司地址。
- 长期保存逐次通勤轨迹。

第一版只回答“从 A 到 B 现在或某个时间出发大概多久”。

## 推荐 Provider

V1 推荐使用 **Google Maps Routes API**。

原因：

- 支持服务端 API 查询路线 ETA。
- 支持 `TRAFFIC_AWARE` / `TRAFFIC_AWARE_OPTIMAL`。
- 返回 `duration` 和 `staticDuration`，适合判断当前交通是否比正常慢。
- 可以直接按出发时间计算未来 ETA。

关键字段：

```text
duration       考虑实时/预测交通后的 ETA
staticDuration 不考虑当前实时交通的基础 ETA
distanceMeters 路线距离
description    路线描述，可能包含主要道路
```

官方文档：

- https://developers.google.com/maps/documentation/routes/config_trade_offs
- https://developers.google.com/maps/documentation/routes/reference/rest/v2/TopLevel/computeRoutes
- https://developers.google.com/maps/documentation/routes/usage-and-billing
- https://developers.google.com/maps/billing-and-pricing/pricing

Apple Maps Server API 也有 ETA / directions 能力，但 V1 暂不作为首选。原因是当前需求更
依赖“traffic-aware duration 与 baseline duration 的差值”，Google Routes API 的服务端
数据模型更直接。

## 成本模型

Google Routes API 是收费服务，但个人 daily assistant 用量通常会落在免费额度内。

截至 2026-06-30，官方价格表显示：

- `Routes: Compute Routes Essentials`：每月 10,000 次免费，超出后按量收费。
- 使用 `TRAFFIC_AWARE` 或 `TRAFFIC_AWARE_OPTIMAL` 会触发 `Routes: Compute Routes Pro`。
- `Routes: Compute Routes Pro`：每月 5,000 次免费，超出后按量收费。

个人使用估算：

```text
每天查上班 + 回家 2 次
每月约 60 次
远低于 5,000 次/月免费额度
```

但由于 Google Cloud 仍然需要开启 billing，V1 必须有成本保护：

- 默认加 daily quota。
- 默认加 monthly soft limit。
- 同一路线短时间缓存。
- trace 中记录 provider 和 request count，但不记录完整私人地址。

## 用户体验

### 直接查询

```text
用户：现在去公司堵吗？
助手：现在去公司大概 32 分钟，比正常多 8 分钟，有点堵。
```

```text
用户：现在回家要多久？
助手：现在回家大概 24 分钟，交通正常。
```

```text
用户：明早 8 点去公司会堵吗？
助手：明早 8 点预计大概 38 分钟，比正常慢 12 分钟，可能会比较堵。
```

### Daily Briefing

Daily briefing 可以把 commute traffic 作为一个可选 source：

```text
今天上午去公司预计 35 分钟，比正常慢 10 分钟，建议稍微早点出门。
```

如果用户当天日历里没有出门相关事件，V1 可以只按默认上班时间查询。

## 配置

建议把位置配置抽象成具名地点，避免 skill 里写死地址。

```json
{
  "locations": {
    "home": {
      "label": "home",
      "address": "Seattle, WA"
    },
    "work": {
      "label": "work",
      "address": "Bellevue, WA"
    }
  },
  "commute": {
    "provider": "google_routes",
    "defaultOrigin": "home",
    "defaultDestination": "work",
    "defaultMode": "DRIVE",
    "routingPreference": "TRAFFIC_AWARE",
    "cacheTtlSeconds": 300,
    "dailyQuota": 50,
    "monthlySoftLimit": 1000,
    "briefingDepartureTimes": {
      "morning": "08:00",
      "evening": "17:30"
    }
  }
}
```

### 地址 vs 经纬度

V1 可以支持两种配置：

```json
{
  "address": "Seattle, WA"
}
```

或者：

```json
{
  "latitude": 37.3541,
  "longitude": -121.9552
}
```

推荐用户最终配置经纬度，因为：

- 避免每次 geocoding。
- 减少地址解析不稳定。
- 降低额外 API 调用。
- 可以在 trace 和日志里只显示 `home` / `work`，不显示完整地址。

## Skill / Tool 形态

建议新增一个专门的 `commute` 或 `traffic` skill。

初期命令可以是：

```bash
python3 commute.py eta --from home --to work --json
python3 commute.py eta --from work --to home --json
python3 commute.py eta --from home --to work --departure "2026-06-30T08:00:00-07:00" --json
```

输出结构化 JSON：

```json
{
  "provider": "google_routes",
  "origin": "home",
  "destination": "work",
  "departure_time": "2026-06-30T08:00:00-07:00",
  "travel_mode": "DRIVE",
  "routing_preference": "TRAFFIC_AWARE",
  "duration_seconds": 1920,
  "static_duration_seconds": 1440,
  "traffic_delay_seconds": 480,
  "distance_meters": 23800,
  "traffic_level": "moderate",
  "summary": {
    "duration_text": "32 min",
    "delay_text": "8 min",
    "traffic_text": "a little slow"
  },
  "source_status": "fresh"
}
```

Agent 根据 JSON 生成自然语言回答，不让脚本直接生成最终散文。

## Traffic Level 判断

V1 可以用确定性规则：

```text
delay = duration - staticDuration
ratio = duration / staticDuration
```

建议阈值：

| traffic_level | 条件 |
|---|---|
| `normal` | delay < 5 min 且 ratio < 1.15 |
| `moderate` | delay 5-15 min 或 ratio 1.15-1.35 |
| `heavy` | delay 15-30 min 或 ratio 1.35-1.75 |
| `severe` | delay >= 30 min 或 ratio >= 1.75 |

语音回答应该短：

```text
交通正常。
有点堵。
比较堵。
很堵，建议晚点或早点出发。
```

## 缓存策略

交通状态变化很快，但 1-5 分钟内重复查询通常没有必要。

建议缓存 key：

```text
provider + origin_id + destination_id + travel_mode + routing_preference + departure_bucket
```

`departure_bucket`：

- `now` 查询按 5 分钟 bucket。
- 未来时间按精确出发时间或 15 分钟 bucket。

默认：

```text
cacheTtlSeconds = 300
```

如果用户明确说“刷新一下”，可以绕过缓存。

## 隐私与日志

通勤功能会处理敏感地点。日志和 trace 应该遵守：

- 默认记录 `home` / `work` 这样的 label。
- 不在普通日志里打印完整地址。
- 不在 trace summary 里打印经纬度。
- API key 放在 config secret 或环境变量，不进入 prompt。
- Provider 原始响应只在 debug 模式可选保存，并且默认脱敏。

## Prompt / Tool Exposure

这个能力适合和 Tool Gating 结合。

常驻工具里不必暴露完整地图工具。可以只在 query 命中以下意图时暴露 commute tool：

```text
堵不堵
交通
去公司多久
回家多久
commute
ETA
开车多久
```

对 voice 模式来说，这个工具也适合 fast path：

```text
voice query -> deterministic intent: commute_eta -> commute tool -> short answer
```

但 V1 不必跳过 agent loop。先作为普通 skill/tool 接入更稳。

## Daily Briefing 集成

Daily Briefing V1 当前推荐 weather + calendar。Commute Traffic 可以作为 V1.5 source。

Collector 形态：

```python
class CommuteTrafficCollector:
    async def collect(self, request: BriefingRequest) -> BriefingSourceSnapshot:
        ...
```

触发策略：

- 工作日早晨，查询 `home -> work`。
- 工作日下午，查询 `work -> home`。
- 如果 calendar 中第一个地点型事件不在家附近，可以查询 `home -> event_location`。
- 如果用户 profile 表示今天在家工作，则跳过。

输出给 composer 的 snapshot：

```json
{
  "status": "fresh",
  "route": "home_to_work",
  "duration_seconds": 2100,
  "traffic_delay_seconds": 600,
  "traffic_level": "moderate",
  "recommendation": "leave_early"
}
```

## 错误处理

常见失败：

- 没有配置 home/work。
- Google API key 缺失。
- billing 未开启。
- 请求超 quota。
- 路线不可达。
- Provider timeout。

用户可见回答应该简短：

```text
我现在还没有公司地址，不能查通勤时间。
```

```text
地图服务现在不可用，我暂时查不到交通。
```

不要把 API key、HTTP status 细节、完整 provider payload 直接说给 voice 用户。

## 实现阶段

### Phase 1: 手动查询

- 新增 `commute` skill。
- 支持 `home -> work` / `work -> home`。
- 支持 `now` departure。
- 读取 Google API key。
- 加缓存和 quota。
- 返回结构化 JSON。

### Phase 2: 自然语言入口

- 更新 skill 描述。
- 支持“现在去公司堵吗”“现在回家多久”。
- 在 tool gating 里加入 commute query gating。
- Trace 记录 commute source、cache hit、traffic level。

### Phase 3: Daily Briefing

- 加 `CommuteTrafficCollector`。
- 工作日早晨自动准备。
- 简报里只在异常交通时重点提示。

### Phase 4: 位置感知

- Telegram 位置消息作为临时 origin。
- Voice daemon / 本机位置作为可选 origin。
- 支持“从这里去公司多久”。

### Phase 5: 更高阶建议

- 对比多个出发时间。
- 如果 calendar 事件有地点，自动估计出门时间。
- 主动提醒“如果要准时到，建议 20 分钟内出发”。

## Open Questions

- 默认 provider 名称叫 `commute` 还是 `traffic`？
- home/work 是否进入统一 `locations` config，而不是 commute 私有配置？
- Google API key 应该放在 `~/.nanobot/config.json` 的 secret 区，还是环境变量？
- daily briefing 是否默认查询交通，还是只有开启 commute feature 后才查询？
- 是否需要支持 Apple Maps 作为 fallback provider？

## 建议

先做最小闭环：

```text
配置 home/work + Google API key
-> 用户问“现在去公司堵吗”
-> 调 Compute Routes Pro / TRAFFIC_AWARE
-> 回答 ETA + 比正常慢多少
```

这个能力成本低、频率高、和 daily briefing 强相关，很适合作为生活助理的下一批核心功能。
