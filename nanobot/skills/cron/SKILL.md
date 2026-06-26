---
name: cron
description: Schedule agent-executed background and recurring tasks (not human reminders).
---

# Cron

Use the `cron` tool to schedule **agent-executed automated tasks** — work the *agent itself* should run, once or repeatedly, in the background (and optionally report the result to the user).

## cron vs. reminders — the key distinction

The deciding question is **who performs the action**:

- **The user will do it themselves** (you're just nudging them at a time) → **Apple Reminders** (`event reminders create --due`), via the `calendar` skill. **NOT cron.**
- **The agent should perform the work** (fetch/check/compute/send something automatically) → **cron**.

**"Remind me to ..." / "提醒我..." means the user is the actor → Apple Reminders, even when the task is something the agent could technically do** (e.g. "remind me to send the email" → Reminder; the user sends it). Only use cron when the user explicitly wants the agent to do it automatically ("每天帮我查...", "automatically send me...", "你去...").

| User says | Use |
|---|---|
| "remind me to send the email at 10am" | **Reminders** (`event reminders create --due`) |
| "提醒我明天上午10点发邮件" | **Reminders** — the user sends it |
| "remind me about the meeting at 3pm" | **Reminders** |
| "appointment / event on my calendar" | **Calendar** (`event calendar create`) |
| "every day at 8am, check my email and summarize it to me" | **cron** — agent does the work |
| "check my GitHub stars every hour and report" | **cron** |
| "run this script every Monday morning" | **cron** |

**Never use cron to remind a human to do something** — that is an Apple Reminder.

## Modes (all agent-executed)

1. **Recurring task** — agent runs the task each interval and sends the result.
2. **One-time task** — runs once at a specific time, then auto-deletes.

## Examples

Recurring agent task (agent fetches and reports each time):
```
cron(action="add", message="Check HKUDS/nanobot GitHub stars and report", every_seconds=600)
```

One-time agent task (compute ISO datetime from current time):
```
cron(action="add", message="Pull today's PR list and summarize", at="<ISO datetime>")
```

Recurring digest with timezone:
```
cron(action="add", message="Fetch weather for San Jose and send me a summary", cron_expr="0 8 * * *", tz="America/Los_Angeles")
```

List/remove:
```
cron(action="list")
cron(action="remove", job_id="abc123")
```

## Time Expressions

| User says | Parameters |
|-----------|------------|
| every 20 minutes | every_seconds: 1200 |
| every hour | every_seconds: 3600 |
| every day at 8am | cron_expr: "0 8 * * *" |
| weekdays at 5pm | cron_expr: "0 17 * * 1-5" |
| 9am Vancouver time daily | cron_expr: "0 9 * * *", tz: "America/Vancouver" |
| at a specific time | at: ISO datetime string (compute from current time) |

## Timezone

Use `tz` with `cron_expr` to schedule in a specific IANA timezone. Without `tz`, the server's local timezone is used.
