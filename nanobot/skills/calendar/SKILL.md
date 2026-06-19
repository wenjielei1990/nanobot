---
name: calendar
description: Read and write Apple Calendar events — add events, query schedule, set reminders.
metadata: {"nanobot":{"emoji":"📅"}}
---

# Apple Calendar

Use `exec_tool` to run `python3 $NANOBOT_ROOT/nanobot/skills/calendar/scripts/cal.py` for all calendar operations. Never write raw AppleScript — the helper handles locale-safe date construction internally.

## Commands

### List calendars

```bash
python3 $NANOBOT_ROOT/nanobot/skills/calendar/scripts/cal.py list
```

### List events for a date

```bash
python3 $NANOBOT_ROOT/nanobot/skills/calendar/scripts/cal.py list --date YYYY-MM-DD
```

### Add an event

```bash
python3 $NANOBOT_ROOT/nanobot/skills/calendar/scripts/cal.py add \
  --title "TITLE" \
  --date YYYY-MM-DD \
  --start HH:MM \
  [--end HH:MM] \
  [--calendar "Home"] \
  [--location "LOCATION"] \
  [--notes "• item1\n• item2"] \
  [--alarm N]
```

- `--end`: optional. Defaults to start + 1 hour if omitted.
- `--alarm N`: alert N minutes before the event. Never use the `cron` tool for this.
- `--location`: venue or address, shown in Calendar.app and used for maps/directions.
- `--notes`: bullet list for shopping lists, agendas, etc. Omit if no extra details.
- `--calendar`: defaults to `Home` if not specified by the user.

### Update an event

```bash
python3 $NANOBOT_ROOT/nanobot/skills/calendar/scripts/cal.py update \
  --title "TITLE" --date YYYY-MM-DD --start HH:MM \
  [--calendar "Home"] \
  [--new-title "NEW TITLE"] \
  [--new-date YYYY-MM-DD] [--new-start HH:MM] [--new-end HH:MM] \
  [--new-location "LOC"] \
  [--new-notes "• item1\n• item2"]
```

- Identify the event by its current `--title`, `--date`, `--start`.
- Only pass the flags for fields that need to change.
- To add/remove notes items: run `list` first to read the current notes, apply the user's edits, then pass the full updated bullet list via `--new-notes`.

### Delete an event

```bash
python3 $NANOBOT_ROOT/nanobot/skills/calendar/scripts/cal.py delete \
  --title "TITLE" \
  --date YYYY-MM-DD \
  --start HH:MM \
  [--calendar "Home"]
```

## cal.py vs. cron — decision rule

Use **cal.py** (this skill) when the user wants something on their calendar — an appointment, activity, event, or any time-based reminder visible in Calendar.app.

Use **cron** only when the agent itself needs to execute a task automatically in the background (e.g. "check my GitHub stars every hour", "send me a daily weather report").

| User says | Use |
|---|---|
| "add a dentist appointment" | cal.py |
| "remind me to take medicine at 9am" | cal.py (create event + `--alarm`) |
| "set a Costco shopping event with a 15-min alert" | cal.py + `--alarm 15` |
| "every day at 8am, check my email and summarize it" | cron |
| "run a script every Monday morning" | cron |

**When in doubt, default to cal.py.**

## Rules

- **NEVER write raw osascript for calendar events** — always use cal.py.
- **NEVER use the `cron` tool for user-facing reminders or calendar events** — use cal.py with `--alarm N`.
- **NEVER ask the user for the calendar name** — default to `Home` unless the user specifies otherwise.
- Before deleting, confirm with the user which event they mean if the query is ambiguous.
- If a cal.py call fails with "error -600", run `open -a Calendar` and retry once.

## Title and notes generation

**Title**: activity name only — short and clean (≤ 4 words). **NEVER put list items, parenthetical enumerations, or extra details in the title.**

| User input | Title | Notes |
|---|---|---|
| "Trader Joe's run, buy Coke, chips, milk" | `Trader Joe's Run` | `• Coke\n• Chips\n• Milk` |
| "Costco trip, buy Coke, chips, milk" | `Costco Run` | `• Coke\n• Chips\n• Milk` |
| "dentist checkup" | `Dentist` | *(omit --notes)* |
| "world cup match" | `World Cup` | *(omit --notes)* |

**Notes**: any list, agenda, or extra detail goes here as bullet points (`• item\n• item`). Omit `--notes` only when there is truly nothing to list.

## Validation after add/delete

After every `add` or `delete`, immediately run `list --date YYYY-MM-DD` to read back the result. Use the read-back output as the basis for your reply — not your own memory of what you wrote.

Reply format (one short sentence):
> Added: **[title]** on [calendar], [start] – [end]. [alarm if set]

If the read-back shows unexpected results, tell the user and offer to fix it.

## Example interactions

**Query today's schedule:**
→ `cal.py list --date 2026-06-18`

**Add a shopping event with notes and alarm:**
User: "Costco tonight 9-10pm, buy Coke, chips, milk, remind me 15 min before"
→ `cal.py add --title "Costco Run" --date 2026-06-18 --start 21:00 --end 22:00 --notes "• Coke\n• Chips\n• Milk" --alarm 15`

❌ Wrong: `--title "Costco Run (Coke, Chips, Milk)"` — never put items in the title

**Add a simple event:**
User: "dentist at 3pm next Wednesday"
→ `cal.py add --title "Dentist" --date 2026-06-24 --start 15:00 --end 16:00`

**Delete an event:**
User: "cancel tomorrow's dentist"
→ `cal.py list --date 2026-06-19` → confirm → `cal.py delete --title "Dentist" --date 2026-06-19 --start 15:00`
