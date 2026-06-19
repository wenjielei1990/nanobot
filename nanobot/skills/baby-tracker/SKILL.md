---
name: baby-tracker
description: Log baby feeding and diaper activities, and generate an interactive HTML report.
metadata: {"nanobot":{"emoji":"👶"}}
---

# Baby Activity Tracker

Use `exec_tool` to run the scripts under `$NANOBOT_ROOT/nanobot/skills/baby-tracker/scripts/`.

## Scripts

- `baby_tracker.py` — log and query records
- `baby_report.py` — generate interactive HTML report

## Log an activity

```bash
python3 $NANOBOT_ROOT/nanobot/skills/baby-tracker/scripts/baby_tracker.py log \
  --type feeding|diaper \
  --data '{ ... }'
```

`timestamp` is optional — defaults to current time if omitted.

### Feeding data fields

| Field | Required | Values |
|---|---|---|
| `feeding_type` | Yes | `breastmilk` / `formula` / `mixed` |
| `feeding_method` | Yes | `direct` (breastfeeding) / `bottle` |
| `amount_ml` | Bottle: yes | integer |
| `duration_left_min` | Direct: yes | integer (0 if not used) |
| `duration_right_min` | Direct: yes | integer (0 if not used) |
| `notes` | No | string |

Constraints:
- `direct` → `feeding_type` must be `breastmilk`; no `amount_ml`; both duration fields required
- `bottle` → `amount_ml` required; no duration fields

### Diaper data fields

| Field | Required | Values |
|---|---|---|
| `content` | Yes | `pee` / `poop` / `both` / `dry` |
| `color` | Poop: recommended | `yellow` / `green` / `brown` / `black` / `red` |
| `consistency` | Poop: optional | `soft` / `hard` / `watery` |
| `amount` | Poop: optional | `small` / `medium` / `large` |
| `notes` | No | string |

### Examples

```bash
# Direct breastfeed: left 10 min, right 5 min
baby_tracker.py log --type feeding --data '{"feeding_method":"direct","feeding_type":"breastmilk","duration_left_min":10,"duration_right_min":5}'

# Bottle formula 80ml
baby_tracker.py log --type feeding --data '{"feeding_method":"bottle","feeding_type":"formula","amount_ml":80}'

# Bottle breastmilk 60ml, timestamped
baby_tracker.py log --type feeding --data '{"feeding_method":"bottle","feeding_type":"breastmilk","amount_ml":60,"timestamp":"2026-06-19T09:30:00"}'

# Diaper: poop, yellow, medium
baby_tracker.py log --type diaper --data '{"content":"poop","color":"yellow","amount":"medium"}'
```

## Query records

### Last N records (for "when was the last..." questions)

```bash
# Last feeding
baby_tracker.py last --type feeding

# Last diaper change
baby_tracker.py last --type diaper

# Last 3 feedings
baby_tracker.py last --type feeding --n 3

# Last 5 records of any type
baby_tracker.py last --n 5
```

Searches backwards up to 30 days — always finds the most recent records regardless of what day they were on. Use this for any question about "last time", "most recent", "how long ago", "how much last time".

### Query by date or range

```bash
# Today's records
baby_tracker.py get --date today

# Specific date
baby_tracker.py get --date 2026-06-18

# Time range, feeding only
baby_tracker.py get --start 2026-06-18T00:00:00 --end 2026-06-19T00:00:00 --type feeding
```

Returns a JSON array sorted by `timestamp`.

## Generate report

```bash
python3 $NANOBOT_ROOT/nanobot/skills/baby-tracker/scripts/baby_report.py [--range 24h|7d|30d]
```

- Default range: `24h`
- Outputs the file path; then open it:

```bash
open /path/to/report.html
```

The report page has a time range selector (24h / 7d / 30d) — switching ranges filters the embedded data client-side without regenerating.

## Rules

- **NEVER log without extracting structured data first** — parse the user's natural language into the correct JSON fields before calling `log`.
- **Always confirm the timestamp** — if the user says "just now" or gives no time, omit `timestamp` (the script fills it). If they give a time ("at 9am", "30 minutes ago"), convert to ISO and include it.
- **Missing required fields** — ask the user rather than guessing. For feeding: if method is unclear, ask "direct or bottle?". For diaper poop: color is recommended, ask if not mentioned.
- After logging, reply with the confirmation message returned by the script.
- After generating a report, run `open <path>` to launch it in the browser.

## Natural language → data mapping

| User says | Action |
|---|---|
| "just gave 80ml formula by bottle" | `log feeding` {feeding_method: bottle, feeding_type: formula, amount_ml: 80} |
| "bottle-fed breastmilk 60ml" | `log feeding` {feeding_method: bottle, feeding_type: breastmilk, amount_ml: 60} |
| "direct feed, left 10 right 5" | `log feeding` {feeding_method: direct, feeding_type: breastmilk, duration_left_min: 10, duration_right_min: 5} |
| "fed left side 15 min" | `log feeding` {feeding_method: direct, duration_left_min: 15, duration_right_min: 0} |
| "diaper, poop, yellow, medium" | `log diaper` {content: poop, color: yellow, amount: medium} |
| "show baby report" | `baby_report.py` → `open <path>` |
| "show last 7 days" | `baby_report.py --range 7d` → `open <path>` |
| "baby had milk" | Ask: direct or bottle? breastmilk or formula? |
| "when was the last feeding?" | `last --type feeding` → report timestamp and elapsed time |
| "how much did baby drink last time?" | `last --type feeding` → report amount_ml or duration |
| "when was the last diaper change?" | `last --type diaper` → report timestamp and elapsed time |
| "show me the last 3 feedings" | `last --type feeding --n 3` → summarize each record |
