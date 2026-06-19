# 宝宝活动记录功能设计

## 目标

通过自然语言向 agent 汇报宝宝的喂奶、换尿布等日常活动，由 agent 提取结构化数据并持久化，同时支持按需生成交互式 HTML 报告。

---

## 数据 Schema

### 喂奶记录（feeding）

```json
{
  "type": "feeding",
  "timestamp": "2026-06-18T09:05:00",
  "feeding_type": "breastmilk | formula | mixed",
  "feeding_method": "direct | bottle",
  "amount_ml": 80,
  "duration_left_min": 10,
  "duration_right_min": 5,
  "notes": "喝得很好，没有吐奶"
}
```

| 字段 | 必填 | 说明 |
|---|---|---|
| `timestamp` | 是 | 开始喂奶时间，自然语言中提取，缺省时用当前时间 |
| `feeding_type` | 是 | `breastmilk` / `formula` / `mixed` |
| `feeding_method` | 是 | `direct`（亲喂）/ `bottle`（瓶喂） |
| `amount_ml` | 瓶喂必填 | 摄入量（ml） |
| `duration_left_min` | 亲喂必填 | 左侧哺乳时长（分钟），未喂设为 0 |
| `duration_right_min` | 亲喂必填 | 右侧哺乳时长（分钟），未喂设为 0 |
| `notes` | 否 | 备注 |

约束关系：

| feeding_method | feeding_type | amount_ml | duration_left/right_min |
|---|---|---|---|
| `direct` | `breastmilk` 限定 | 不填 | 必填（未喂设为 0） |
| `bottle` | `breastmilk` / `formula` / `mixed` | 必填 | 不填 |

### 换尿布记录（diaper）

```json
{
  "type": "diaper",
  "timestamp": "2026-06-18T10:30:00",
  "content": "pee | poop | both | dry",
  "color": "yellow | green | brown | black | red | null",
  "consistency": "soft | hard | watery | null",
  "amount": "small | medium | large | null",
  "notes": "颜色正常"
}
```

| 字段 | 必填 | 说明 |
|---|---|---|
| `timestamp` | 是 | 换尿布时间 |
| `content` | 是 | 尿 / 便 / 两者都有 / 干净（误报） |
| `color` | 便时建议 | 颜色，异常颜色（黑色、红色）会在报告中高亮 |
| `consistency` | 便时可选 | 质地 |
| `amount` | 便时可选 | 大便量：`small`（少量）/ `medium`（中等）/ `large`（大量） |
| `notes` | 否 | 备注 |

### 其他可扩展记录类型（预留）

- `sleep`：入睡时间、醒来时间
- `weight`：体重测量
- `medicine`：用药记录

---

## 存储格式

每日一个 JSONL 文件，存放在 workspace 下：

```
~/.nanobot/workspace/baby-activity-tracker/
    2026-06-18.jsonl
    2026-06-19.jsonl
    ...
    reports/
        report.html
```

每行一条记录，按 `timestamp` 顺序追加。文件小、人类可读、易备份。

---

## 实现：baby_tracker.py CLI

所有逻辑放在 skill 目录内，agent 通过 `exec_tool` 调用，不需要修改 tool registry。与 calendar `cal.py` 模式完全一致。

```
nanobot/skills/baby-tracker/
    SKILL.md
    scripts/
        baby_tracker.py       # log / get 子命令
        baby_report.py        # 报告生成
        report_template.html  # HTML 报告模板
```

通过 `$NANOBOT_ROOT` 引用（在 `commands.py` 启动时注入）：

```bash
python3 $NANOBOT_ROOT/nanobot/skills/baby-tracker/scripts/baby_tracker.py <subcommand>
python3 $NANOBOT_ROOT/nanobot/skills/baby-tracker/scripts/baby_report.py [--range 24h]
```

### baby_tracker.py 子命令

**记录活动：**
```bash
baby_tracker.py log --type feeding --data '{"feeding_type":"breastmilk","feeding_method":"direct","duration_left_min":10,"duration_right_min":5}'
baby_tracker.py log --type diaper  --data '{"content":"poop","color":"yellow","amount":"medium"}'
```
- `timestamp` 缺省时自动填入当前时间
- 追加写入当日 JSONL 文件
- 返回确认消息："已记录：09:05 母乳亲喂 左10分钟 右5分钟"

**查询记录：**
```bash
baby_tracker.py get --date 2026-06-18
baby_tracker.py get --start 2026-06-18T00:00:00 --end 2026-06-19T00:00:00 [--type feeding]
```
- `--date` 与 `--start/--end` 互斥
- 返回按 `timestamp` 排序的 JSON 数组

### baby_report.py

```bash
baby_report.py [--range 24h]   # "24h" | "7d" | "30d"，默认 "24h"
```
- 读取过去 30 天全量数据（覆盖所有可选时间段）
- 基于 `report_template.html` 生成自包含 HTML，数据内嵌为 JSON
- 保存到 `~/.nanobot/workspace/baby-activity-tracker/reports/report.html`（覆盖写入）
- 输出文件路径，agent 随后执行 `open <path>` 在浏览器打开

---

## 报告页面

自包含 HTML + Chart.js（CDN），无需本地服务器。

- **时间段选择器**（页面顶部）：过去 24 小时（默认）/ 过去 7 天 / 过去 30 天 — 客户端 JS 过滤已内嵌数据，无需重新生成
- **图表：**
  1. 喂奶时间线：横轴时间，标出每次喂奶，颜色区分亲喂 / 瓶喂母乳 / 配方奶
  2. 喂奶量/时长趋势：按小时或天聚合，瓶喂显示 ml，亲喂显示左右侧时长
  3. 换尿布频率：按小时分布柱状图，颜色区分 pee / poop / both
- **摘要卡片：** 总喂奶次数、总量、平均间隔、换尿布次数、异常提醒（颜色异常等）

---

## Skill 设计

内置 Skill，位于 `nanobot/skills/baby-tracker/SKILL.md`，自动加载。

Skill 告诉 agent：
1. 识别宝宝活动描述 → 调用 `baby_tracker.py log`
2. 收到"生成报告"/"查看记录"类请求 → 调用 `baby_tracker.py report`
3. 提取自然语言时间表达（"刚才"、"9点"、"半小时前"）→ ISO 时间戳
4. 缺失必填字段时主动追问，不静默跳过

---

## 自然语言示例

| 用户输入 | agent 行为 |
|---|---|
| "刚才瓶喂配方奶 80ml" | `log --type feeding` {feeding_type: formula, feeding_method: bottle, amount_ml: 80} |
| "瓶喂母乳 60ml" | `log --type feeding` {feeding_type: breastmilk, feeding_method: bottle, amount_ml: 60} |
| "亲喂了，左边10分钟右边5分钟" | `log --type feeding` {feeding_type: breastmilk, feeding_method: direct, duration_left_min: 10, duration_right_min: 5} |
| "喂了左边15分钟" | `log --type feeding` {feeding_method: direct, duration_left_min: 15, duration_right_min: 0} |
| "9点半换尿布了，拉了，黄色" | `log --type diaper` {timestamp: 09:30, content: poop, color: yellow} |
| "帮我看看宝宝记录" | `report --range 24h` → `open <path>` |
| "看过去7天的数据" | `report --range 7d` → `open <path>` |
| "宝宝喝奶了" | 追问：亲喂还是瓶喂？母乳还是配方奶？ |

---

## 文件结构

```
nanobot/skills/baby-tracker/
    SKILL.md
    scripts/
        baby_tracker.py         # CLI：log / get
        baby_report.py          # 报告生成
        report_template.html    # HTML + Chart.js 模板

~/.nanobot/workspace/baby-activity-tracker/
    2026-06-18.jsonl
    2026-06-19.jsonl
    reports/
        report.html
```

---

## 依赖

- `Chart.js` — 前端图表库，via CDN，无需安装
- 无 matplotlib，无额外服务进程，无 tool registry 改动

---

## 设计决策

| 问题 | 决策 | 原因 |
|---|---|---|
| 存储格式 | JSONL 每日一文件 | 轻量、人类可读、与现有 workspace 风格一致 |
| 时间提取 | agent LLM 负责 | 避免引入 NLP 库，LLM 本身擅长时间表达解析 |
| 报告形式 | 自包含 HTML + Chart.js | 支持交互式时间段切换；数据内嵌 JSON，客户端过滤；无需 matplotlib 或服务器 |
| 实现方式 | exec_tool + baby_tracker.py CLI | Skill 自包含模块，无需改动 tool registry；与 calendar/cal.py 模式一致 |
| Skill 触发 | keywords 触发，非 always | 不影响日常对话 |
| 缺失字段处理 | agent 主动追问 | 保证数据质量，不静默跳过 |
