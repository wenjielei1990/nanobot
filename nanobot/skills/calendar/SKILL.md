---
name: calendar
description: Apple Calendar events — appointments, meetings, activities with a date/time on the calendar (and optional alerts). For standalone to-dos / "remind me to ...", use the reminders skill instead.
metadata: {"nanobot":{"emoji":"📅"}}
---

# Apple Calendar

Use `exec_tool` to run the `event calendar` CLI (on PATH, EventKit-native) for Apple Calendar **events**. Pass `--json` on reads so you can parse fields (especially the event `id`).

**This skill is for events** that go on the calendar with a date/time — appointments, meetings, activities — and alerts attached to those events. For a **standalone to-do / "remind me to ..."** with no calendar event, use the **reminders** skill instead.

**Date/time format:**
- All-day: `YYYY-MM-DD`
- Timed: `"YYYY-MM-DD HH:MM:SS"` (24-hour, seconds required, quoted)
- **Resolve relative dates yourself** into absolute values using today's date from your context — "明天下午3点" / "next Monday" / "周五" → compute the concrete `YYYY-MM-DD HH:MM:SS`. **Never pass natural language** to `event` (e.g. `--start "tomorrow"` fails with `Invalid date`).

## List events for a day

`list` end date is **exclusive**, so to list a single day pass the **next day** as `--end`:

```bash
event calendar list --start 2026-06-26 --end 2026-06-27 --json
```

- For a range, set `--start` and `--end` to the first day and the day **after** the last day.
- `[--calendar "Home"]` filters to one calendar.
- Output is a JSON array of events; each has `id`, `title`, `startDate`, `endDate`, `calendar`, `isAllDay`, `location`, `notes`, `alarms`.

## Create an event

```bash
event calendar create \
  --title "TITLE" \
  --start "2026-06-26 21:00:00" \
  --end "2026-06-26 22:00:00" \
  [--calendar "Home"] \
  [--location "LOCATION"] \
  [--notes "• item1\n• item2"] \
  [--alarm N ...] \
  --json
```

- `--start` / `--end` are full datetimes for timed events; use `YYYY-MM-DD` (no time) for all-day. `--end` is **required and must be after `--start`** — if the user gives only a start time, set `--end` to one hour later (never make `--end` equal `--start`).
- `--calendar`: defaults to `Home` if omitted. **Never ask the user for the calendar name** — default to `Home` unless they specify.
- `--location`: venue or address.
- `--notes`: bullet list for shopping lists, agendas, etc. Omit if nothing to list.
- `--alarm N`: alert N minutes before the event start. Repeatable (`--alarm 15 --alarm 60`).
- **On `create` the alarm flag is `--alarm` only.** `--add-alarm` and `--clear-alarms` exist **only on `update`** — passing them to `create` fails with "Unknown option".

## Update an event (id-based — list first)

`update` and `delete` operate on the event **`id`**, not on title/date. So you must **`list --json` first to find the event and read its `id`**, then:

```bash
event calendar update --id "<EVENT_ID>" \
  [--title "NEW TITLE"] [--start "YYYY-MM-DD HH:MM:SS"] [--end "..."] \
  [--location "LOC"] [--notes "..."] \
  [--add-alarm N ...] [--alarm N ...] [--clear-alarms] --json
```

- Only pass the flags for fields that change.
- To edit notes: read the current notes from the `list --json` output, apply the user's edits, pass the full updated bullet list via `--notes`.
- **Alerts on an existing event** (three mutually-exclusive flags):
  - `--add-alarm N` — add an alert N min before, **keeping existing alerts**. Use this for "add an alert to my event" (e.g. "给这个事件加个30分钟的提醒" → `--add-alarm 30`).
  - `--alarm N` — replace all alerts with the given set.
  - `--clear-alarms` — remove all alerts.

## Delete an event (id-based — list first)

```bash
event calendar list --start DAY --end NEXTDAY --json   # find the event, read its id
event calendar delete --id "<EVENT_ID>" [--span this|future|all]
```

- `--span` (default `this`) matters for **recurring** events: `this` deletes one occurrence, `future` deletes this and later occurrences.
- If the `list` returns multiple events matching what the user described, **confirm which one** before deleting.

## calendar vs. reminders vs. cron

- An **appointment / meeting / activity** with a date/time, or an **alert before such an event** → this skill (`event calendar`, with `--alarm` / `--add-alarm` for alerts).
- A **standalone to-do** with no event ("remind me to buy soil", "提醒我交房租") → the **reminders** skill.
- The **agent** should run a task automatically on a schedule ("每天帮我查邮件并汇总") → the **cron** tool.

## Rules

- **NEVER write raw osascript / AppleScript** — always use `event`.
- **NEVER ask the user for the calendar name** — default to `Home` unless they specify.
- **update/delete require the event `id`** — always `list --json` first to obtain it; never guess an id.
- Before deleting, confirm which event the user means if the `list` result is ambiguous.
- If `event` fails with a permissions error, the `event` binary needs Calendar access in System Settings → Privacy & Security → Calendars.

## Title and notes generation

**Title**: activity name only — short and clean (≤ 4 words). **NEVER put list items, parenthetical enumerations, or extra details in the title.**

| User input | Title | Notes |
|---|---|---|
| "Trader Joe's run, buy Coke, chips, milk" | `Trader Joe's Run` | `• Coke\n• Chips\n• Milk` |
| "Costco trip, buy Coke, chips, milk" | `Costco Run` | `• Coke\n• Chips\n• Milk` |
| "dentist checkup" | `Dentist` | *(omit --notes)* |

**Notes**: any list, agenda, or extra detail goes here as bullet points (`• item\n• item`). Omit `--notes` only when there is truly nothing to list.

## Validation after create / update / delete — NEVER claim success blindly

1. **Check the command actually succeeded first.** If the command output contains `Error:` / `Unknown option` / a non-zero result, the operation **did NOT happen**. Do **not** tell the user it worked — report the failure, say what went wrong, and retry with a corrected command. (e.g. `Error: Unknown option '--add-alarm'` on create → that flag is update-only; redo with `--alarm`.)
2. **Only after a clean result**, run `list --start DAY --end NEXTDAY --json` to read back, and base your reply on the read-back output, not on your memory of what you typed.

Reply format (one short sentence), **only when the read-back confirms it**:
> Added: **[title]** on [calendar], [start] – [end].

If the read-back shows unexpected results, tell the user and offer to fix it. **Never report "已创建/已添加/done" for a command that errored.**

## Example interactions

**Query today's schedule** (today = 2026-06-26):
→ `event calendar list --start 2026-06-26 --end 2026-06-27 --json`

**Add a shopping event with notes:**
User: "Costco tonight 9-10pm, buy Coke, chips, milk"
→ `event calendar create --title "Costco Run" --start "2026-06-26 21:00:00" --end "2026-06-26 22:00:00" --notes "• Coke\n• Chips\n• Milk" --json`

❌ Wrong: `--title "Costco Run (Coke, Chips, Milk)"` — never put items in the title

**Alert before an event** (the alert belongs on the event):
User: "remind me 15 minutes before my 3pm dentist"
- creating it now → `event calendar create --title "Dentist" --start "2026-06-26 15:00:00" --end "2026-06-26 16:00:00" --alarm 15 --json`
- event already exists → `list --json` to get its id → `event calendar update --id "<EVENT_ID>" --add-alarm 15 --json`

**Delete an event:**
User: "cancel tomorrow's dentist"
→ `event calendar list --start 2026-06-27 --end 2026-06-28 --json` → find the dentist event's `id` → confirm → `event calendar delete --id "<EVENT_ID>"`
