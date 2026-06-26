---
name: reminders
description: Apple Reminders — to-do items and "remind me to ..." nudges (a due time is optional). For appointments/meetings/events with a date/time on the calendar, use the calendar skill instead.
metadata: {"nanobot":{"emoji":"✅"}}
---

# Apple Reminders

Use `exec_tool` to run the `event reminders` CLI (on PATH, EventKit-native) for Apple Reminders. Pass `--json` on reads so you can parse fields (especially the reminder `id`).

**This skill is for standalone to-dos** — "remind me to buy soil", "remind me to call mom", "记得交房租". For anything that belongs **on the calendar with a date/time** (an appointment, meeting, activity), use the **calendar** skill. To be alerted **before a calendar event**, that is a calendar-event alarm (calendar skill), not a reminder here.

For ongoing shopping checklists that are updated repeatedly over time ("Costco 加牛奶和鸡蛋", "Costco 的牛奶买到了"), use the **shopping-list** skill instead.

## The #1 rule: act, do NOT ask for a time

When the user says "remind me to X" / "提醒我...", **create the reminder immediately**:

```bash
event reminders create --title "X" --json
```

- **DO NOT ask "when?" / "什么时候?" / "what time?".** Most quick reminders have no time, and that is normal and correct. Asking for a time is wrong here.
- Add `--due` **only if the user stated a time or deadline** ("at 9am", "明天早上", "周五以前"). If they did not, **omit `--due`** and just create it.
- **Resolve relative dates yourself** into `YYYY-MM-DD HH:MM:SS` using today's date from your context — "this Friday" / "明天" / "周五以前" → compute the concrete datetime (for a deadline like "before Friday", use that day, e.g. `09:00:00`). **Never pass natural language** like `--due "this Friday"` (it fails with `Invalid date`), and **don't ask the user for an absolute timestamp** — you can work it out.
- Never block on a clarifying question — create the reminder, then confirm what you added (e.g. "已添加提醒:去 Home Depot 买种植土").

## Create a reminder (full form)

```bash
event reminders create --title "TITLE" [--due "YYYY-MM-DD HH:MM:SS"] [--list "NAME"] [--notes "..."] [--priority 0-9] --json
```

- Only `--title` is required; everything else is optional.
- `--due` format: `"YYYY-MM-DD HH:MM:SS"` (24-hour, quoted).

## List / search / delete

```bash
event reminders list --json
event reminders search "keyword" --json
event reminders delete --id "<REMINDER_ID>"   # list/search --json first to get the id
```

- `delete` operates on the reminder **`id`** — list or search `--json` first to obtain it; never guess an id.

## reminders vs. cron — who performs the action?

- **The user does the task themselves** (you just nudge them at a time) → a reminder, here. "Remind me to ..." / "提醒我..." means the user is the actor — **even when the task is something you could technically do yourself** (send an email, a message). → reminder.
- **The agent should do work automatically on a schedule** (fetch / check / summarize / send something) → use `cron`, not a reminder.

| User says | Use |
|---|---|
| "remind me to take medicine at 9am" | `event reminders create --due` |
| "提醒我去买种植土" (no time) | `event reminders create` (no `--due`) |
| "提醒我明天上午10点发邮件回复 Danying 的内推" | `event reminders create --due` (the user sends the email) |
| "every day at 8am, check my email and summarize it **to me**" | cron (the agent does the work) |
| "remind me 15 min before my 3pm dentist" | **calendar** skill — an alarm on the dentist event, not a reminder here |

## Never claim success blindly

If the command output contains `Error:` / `Unknown option` / a non-zero result, the reminder was **not** created — do not report success; say what failed and retry with a corrected command. Otherwise base your reply on the JSON the command returned, e.g. "Added reminder: **[title]**".
