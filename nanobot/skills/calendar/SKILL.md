---
name: calendar
description: Read and write Apple Calendar and Reminders — add events, query schedule, set reminders.
metadata: {"nanobot":{"emoji":"📅"}}
---

# Apple Calendar & Reminders

Use `exec_tool` to run the `event` CLI (on PATH, EventKit-native) for all calendar and reminder operations.

- Calendar events, and alerts on them → `event calendar ...` (event alerts via `--alarm` / `--add-alarm`)
- Standalone "remind me to ..." with no event → `event reminders ...` (Apple Reminders)
- Pass `--json` on reads so you can parse fields (especially the event `id`).

**Date/time format:**
- All-day: `YYYY-MM-DD`
- Timed: `"YYYY-MM-DD HH:MM:SS"` (24-hour, seconds required, quoted)

## Calendar commands

### List events for a day

`list` end date is **exclusive**, so to list a single day pass the **next day** as `--end`:

```bash
event calendar list --start 2026-06-26 --end 2026-06-27 --json
```

- For a range, set `--start` and `--end` to the first day and the day **after** the last day.
- `[--calendar "Home"]` filters to one calendar.
- Output is a JSON array of events; each has `id`, `title`, `startDate`, `endDate`, `calendar`, `isAllDay`, `location`, `notes`.

### Create an event

```bash
event calendar create \
  --title "TITLE" \
  --start "2026-06-26 21:00:00" \
  --end "2026-06-26 22:00:00" \
  [--calendar "Home"] \
  [--location "LOCATION"] \
  [--notes "• item1\n• item2"] \
  --json
```

- `--start` / `--end` are full datetimes for timed events; use `YYYY-MM-DD` (no time) for all-day. `--end` is **required and must be after `--start`** — if the user gives only a start time, set `--end` to one hour later (never make `--end` equal `--start`).
- `--calendar`: defaults to `Home` if omitted. **Never ask the user for the calendar name** — default to `Home` unless they specify.
- `--location`: venue or address.
- `--notes`: bullet list for shopping lists, agendas, etc. Omit if nothing to list.
- `--alarm N`: add an alert N minutes before the event start. Repeatable (`--alarm 15 --alarm 60`). Use this when the user wants to be reminded **about this event**.
- **On `create` the alarm flag is `--alarm` only.** `--add-alarm` and `--clear-alarms` exist **only on `update`** — passing them to `create` fails with "Unknown option".

### Update an event (id-based — list first)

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
  - `--add-alarm N` — add an alert N min before, **keeping existing alerts**. Use this for "add a reminder/alert to my event" (e.g. "给这个事件加个30分钟的提醒" → `--add-alarm 30`).
  - `--alarm N` — replace all alerts with the given set.
  - `--clear-alarms` — remove all alerts.

### Delete an event (id-based — list first)

```bash
event calendar list --start DAY --end NEXTDAY --json   # find the event, read its id
event calendar delete --id "<EVENT_ID>" [--span this|future|all]
```

- `--span` (default `this`) matters for **recurring** events: `this` deletes one occurrence, `future` deletes this and later occurrences.
- If the `list` returns multiple events matching what the user described, **confirm which one** before deleting.

## Reminders ("remind me to ...")

Use Apple Reminders for a **standalone** to-do/nudge **not tied to a calendar event** — e.g. "remind me to take medicine at 9am", "remind me to call mom". To be alerted **before a calendar event**, add an alarm to the event instead (`--alarm` on create / `--add-alarm` on an existing event), not a separate Reminder.

### Create a reminder

```bash
event reminders create --title "TITLE" --due "2026-06-26 09:00:00" [--list "NAME"] [--notes "..."] --json
```

- `--due` is when the reminder alerts the user.

### List / search / complete

```bash
event reminders list --json
event reminders search "keyword" --json
event reminders delete --id "<REMINDER_ID>"   # list --json first to get the id
```

## event vs. cron — decision rule

The deciding question is **who performs the action**:

- **The user does it themselves** (you just nudge them at a time) → `event reminders create --due`.
- **The agent should do the work automatically** (fetch/check/compute/send on a schedule) → `cron`.

**"Remind me to ..." / "提醒我..." always means the user is the actor → create a Reminder, even when the task is something you could technically do yourself** (sending an email, a message, etc.). Only use `cron` when the user explicitly asks you to do it automatically ("每天帮我查...", "automatically send...", "你去...").

| User says | Use |
|---|---|
| "add a dentist appointment" | `event calendar create` |
| "remind me to take medicine at 9am" (no event) | `event reminders create --due` |
| "提醒我明天上午10点发邮件,回复 Danying 的内推" (no event) | `event reminders create --due` (user sends the email) |
| "set a Costco event tonight, remind me 15 min before" | `event calendar create ... --alarm 15` (alert on the event) |
| "给我的牙医这个 event 加个30分钟提醒" | `event calendar update --id <id> --add-alarm 30` (list first) |
| "every day at 8am, check my email and summarize it **to me**" | cron (agent does the work) |

Alert **about a calendar event** → put it on the event (`--alarm` / `--add-alarm`). A **standalone** reminder with no event → Apple Reminders.

**When in doubt between cron and a reminder: if the user said "remind me", it's a Reminder.**

## Rules

- **NEVER write raw osascript / AppleScript for calendar or reminders** — always use `event`.
- **NEVER use the `cron` tool for user-facing reminders** — use `event reminders create --due`.
- **NEVER ask the user for the calendar name** — default to `Home` unless they specify.
- **update/delete require the event `id`** — always `list --json` first to obtain it; never guess an id.
- Before deleting, confirm which event the user means if the `list` result is ambiguous.
- If `event` fails with a permissions error, the `event` binary needs Calendar/Reminders access in System Settings → Privacy & Security → Calendars (and Reminders).

## Title and notes generation

**Title**: activity name only — short and clean (≤ 4 words). **NEVER put list items, parenthetical enumerations, or extra details in the title.**

| User input | Title | Notes |
|---|---|---|
| "Trader Joe's run, buy Coke, chips, milk" | `Trader Joe's Run` | `• Coke\n• Chips\n• Milk` |
| "Costco trip, buy Coke, chips, milk" | `Costco Run` | `• Coke\n• Chips\n• Milk` |
| "dentist checkup" | `Dentist` | *(omit --notes)* |

**Notes**: any list, agenda, or extra detail goes here as bullet points (`• item\n• item`). Omit `--notes` only when there is truly nothing to list.

## Validation after create / update / delete — NEVER claim success blindly

1. **Check the command actually succeeded first.** If the command output contains `Error:` / `Unknown option` / a non-zero result, the operation **did NOT happen**. Do **not** tell the user it worked — report the failure, say what went wrong, and retry with a corrected command. (e.g. `Error: Unknown option '--add-alarm'` on create → you used an update-only flag; redo with `--alarm`.)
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

**Standalone reminder** (no event):
User: "remind me to call mom at 5pm"
→ `event reminders create --title "Call mom" --due "2026-06-26 17:00:00" --json`

**Delete an event:**
User: "cancel tomorrow's dentist"
→ `event calendar list --start 2026-06-27 --end 2026-06-28 --json` → find the dentist event's `id` → confirm → `event calendar delete --id "<EVENT_ID>"`
