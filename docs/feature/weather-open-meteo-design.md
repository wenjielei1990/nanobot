# Weather / Open-Meteo 设计

## 背景

当前内置 `weather` skill 主要依赖 `wttr.in` 文本接口。它适合快速查看当前天气，
但不太适合稳定回答：

- 今天下午会不会下雨？
- 明天早上气温怎么样？
- 我下午 2 点出门时要不要带伞？
- 这周末哪天适合出门？
- daily briefing 里按日程判断天气风险

这些问题需要结构化的 hourly / daily forecast。

## 推荐方向

将 weather skill 升级为 **Open-Meteo JSON-first**，**替换**现有 wttr.in skill（而不是
并存——两个重叠 skill 会让 agent 搞混，calendar/reminders 拆分时踩过）。

Open-Meteo 的优点：

- 免费。
- 不需要 API key。
- 支持 daily forecast。
- 支持 hourly forecast。
- 返回 JSON，适合程序解析和 daily briefing。
- 可以用 geocoding API 把城市名转换成经纬度。

## Daily Briefing 需要的数据

Daily briefing 不只需要“现在天气”，更需要“今天每个时间段的天气”。

建议 weather collector 获取两层数据：

```text
daily  = 今日/未来几天的总体天气
hourly = 逐小时天气，用于日程相关判断
```

### Daily fields

建议包含：

```text
temperature_2m_max
temperature_2m_min
precipitation_probability_max
precipitation_sum
weather_code
sunrise
sunset
```

用途：

- 今日最高/最低温。
- 今天会不会下雨。
- 是否有明显天气状况，例如晴、多云、雨。
- 生成一句话总览。

### Hourly fields

建议包含：

```text
temperature_2m
apparent_temperature
precipitation_probability
precipitation
weather_code
wind_speed_10m
relative_humidity_2m
```

用途：

- 判断早上、下午、晚上各时段天气。
- 判断 calendar event 开始前后天气。
- 判断出门时是否需要带伞、外套、防晒。
- 找出一天中最可能下雨/最热/最冷的时间段。

## 示例请求

Seattle, WA 附近示例：

```bash
curl "https://api.open-meteo.com/v1/forecast?latitude=37.3541&longitude=-121.9552&hourly=temperature_2m,apparent_temperature,precipitation_probability,precipitation,weather_code,wind_speed_10m,relative_humidity_2m&daily=temperature_2m_max,temperature_2m_min,precipitation_probability_max,precipitation_sum,weather_code,sunrise,sunset&timezone=America/Los_Angeles&forecast_days=3&temperature_unit=celsius&wind_speed_unit=kmh&precipitation_unit=mm"
```

## Skill / CLI 形态

建议把 weather skill 做成类似 calendar/reminders 的 CLI wrapper：

```text
nanobot/skills/weather/
  SKILL.md
  scripts/weather.py
```

建议命令（`--location/-l` **可重复**，一次查多个地址）：

```bash
# 家 + 公司一次查
python3 weather.py brief -l "Seattle, WA" -l "Bellevue, WA" --json
python3 weather.py forecast -l "Seattle, WA" --days 3 --json
python3 weather.py hourly -l "Seattle, WA" --date 2026-06-28 --json
```

- `--timezone`：默认取 agent 上下文里的 `client_timezone`（路由工作已打通），别写死。
- `--units`：支持 **C / F**（及对应 wind/precip 单位）。**默认从 config 读**（习惯用 C
  就把默认设成 metric），`--units` 按次覆盖。Open-Meteo 侧用
  `temperature_unit` / `wind_speed_unit` / `precipitation_unit` 控制。
- `--date`（hourly）：要校验在 forecast 窗口内；过去的日期属于 historical API（另一个
  endpoint），给明确提示而不是静默返回空。

三个命令按“数据层 + 范围”分工（注意 `brief` **也用 hourly**）：

| 命令 | 数据层 | 范围 |
|------|--------|------|
| `brief` | **daily + hourly**（hourly 给 commute 时段取样）| 今天 |
| `forecast` | daily | 未来几天 |
| `hourly` | hourly（原始逐小时，不聚合）| 指定某天 |

### `brief`

返回适合普通问答和 daily briefing 的**结构化**数据（不含预生成的散文——句子由
agent 写）。支持多地址，输出按地址列出：

```json
{
  "as_of": "2026-06-29T07:00:00-07:00",
  "units": {"temperature": "C", "wind": "kmh", "precip": "mm"},
  "locations": [
    {
      "label": "home",
      "location": "Seattle, WA",
      "high": 24,
      "low": 14,
      "condition": "partly_cloudy",
      "rain_risk": "low",
      "commute": {
        "morning": {"temp": 16, "condition": "cloudy", "precip_prob": 10},
        "evening": {"temp": 20, "condition": "clear",  "precip_prob": 5}
      }
    }
  ]
}
```

字段名**单位中立**（`high/low`、`commute.*.temp`，不带 `_f`/`_c`），具体单位看顶层
`units`（回显这次实际用的单位）；agent 据此措辞。

字段说明：

- `high/low`：当天最高/最低温（最关心的）。
- `condition`：当天整体天气（WMO code → 类别的**查表**，不是 NL）。
- `rain_risk`：**确定性**（`precipitation_probability_max` 卡阈值）。
- `commute`：上下班两个时段的 `temp/condition/precip_prob`——从 hourly 取样，体现“天气
  变化”里最关心的点。**通勤时段默认早 ~8 点、晚 ~18 点，做成可配置**；daily briefing 还
  可以按 calendar 里实际的出门时间对齐。

分工：**脚本只出上面这些结构化字段**，agent 用它们写“今天 14–24°C，多云转晴；早上通勤
偏凉、傍晚转晴”，并跨地址比较/总结——不预生成散文。

### `forecast`

返回未来几天 daily forecast。

适合回答：

- 明天天气怎么样？
- 周末哪天适合去公园？
- 未来三天会下雨吗？

### `hourly`

返回指定日期逐小时 forecast。

适合回答：

- 今天下午四点会下雨吗？
- 我下午两点出门时温度多少？
- 今天什么时候最热？

## Location 处理

### 解析优先级

一次天气查询的 location 按以下顺序确定：

```text
1. query 里显式写的地址/城市（“看看 NYC 的天气”）   → 直接用
2. query 里的别名（home / work）                  → 解析成配置里的具名地址
3. 都没有                                         → client_location（设备当前位置，
                                                     agent 上下文里已有）
4. daily briefing（cron，无 client_location）      → 配置默认（home），可加 work
```

### 具名地址（config）

家和公司常常是两个地址（隔得不远但不同）。config 里存**具名地址**，避免每次打全名，
也给 daily briefing 提供确定的 location 来源：

```text
locations:
  home: "Seattle, WA"     # 默认
  work: "Bellevue, WA"
```

这样 query 里能直接说“看看家和公司的天气”，agent 解析 home/work → 传两个地址。

### 多地址：一次请求

`--location` 可重复。脚本对每个地址 geocode（**结果缓存**），再拼成**一次** Open-Meteo
调用（坐标逗号分隔，Open-Meteo 原生支持多坐标返回数组），输出按地址列出。所以“家和公司
一起看”= 1 次 geocode 批量 + 1 次 forecast 调用 + 1 次工具调用，agent 拿到全量一起总结。

### Geocoding 注意

> **什么是 geocoding**：Open-Meteo 的 forecast API **只收经纬度，不收城市名**。所以查
> 天气前要先把 location 用单独的 geocoding endpoint 转成坐标（`"Seattle, WA"` →
> `37.35, -121.95`）。这就是 geocoding。

- **缓存**（V1 就做）：城市→经纬度几乎不变，缓存避免每次都重复打 geocoding API。具名
  地址（home/work）甚至可以在配置时 geocode 一次、把坐标直接存进 config，查天气时连
  geocoding 调用都省了。
- **歧义**：同名城市（多个 Springfield）默认取第一个，必要时带 admin/country 消歧。

## 可靠性

Open-Meteo 需要联网。网络/API 失败时脚本必须**返回明确错误 + 非零退出**，绝不能静默
失败——否则 agent 会编一个天气出来（calendar 那次踩过这个坑）。SKILL.md 要写明：拿不到
数据就如实说“查不到天气”，不要猜。

## Daily Briefing 使用方式

Daily briefing 的 `WeatherCollector` 应该：

1. 使用配置默认 location（home），并对当天日程里**带 location 的 event**各取一份
   （多地址一次调用）。
2. 获取 daily + hourly forecast。
3. 生成结构化 snapshot。
4. 把每个时段 / event 的天气风险和 calendar event 对齐——天气最有用的不只是“家的
   天气”，而是**你今天要去的地方的天气**（牙医在 Bellevue → 给那边的天气）。

示例：

```text
下午 2 点牙医在 Bellevue。出门时大约 72°F，降雨概率很低。
```

如果今天没有外出日程，则 briefing 可以只给总览：

```text
今天最高 76°F，下午转晴，不太可能下雨。
```

## 后续增强

### NWS Alerts

美国地区可以后续接 National Weather Service API，用于 severe weather alerts。

Open-Meteo 负责日常 hourly/daily forecast；NWS 负责美国官方警报。

### WeatherKit

WeatherKit 能力强，但需要 Apple Developer 认证和 token/signing。后续如果需要
Apple 生态深度集成，可以再考虑。

## 实现建议

V1：

- Open-Meteo 为主，支持 geocoding（**结果缓存**）。
- 支持 brief / forecast / hourly，**`--location` 可重复（多地址一次调用）**。
- **具名地址**（config: home/work）+ location 解析优先级。
- 单位**可配置**：支持 C / F，config 设默认（你用 C 就设 metric）+ `--units` 覆盖；
  输出字段单位中立 + 顶层 `units` 回显。`--timezone` 取 `client_timezone`。
- 输出**结构化 JSON**：`rain_risk`（确定性阈值）+ `condition`（WMO 查表）由脚本给，
  **散文由 agent 写**。
- 失败明确报错，不让 agent 幻觉天气。

V1.5：

- rain / heat / cold / wind 更细的风险分类。
- weather snapshot 缓存。
- daily briefing 跟着 calendar event 的 location 取天气并对齐时间段。

V2：

- NWS alerts。
- 通勤/出行天气建议。
