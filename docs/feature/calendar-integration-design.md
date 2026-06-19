# Apple Calendar Integration Design

## Goal

Let the agent read and write Apple Calendar events: add events, query schedule, set reminders.

> Google Calendar integration is deferred to a future iteration.

---

## Approach Evaluation

| Dimension | PyObjC + EventKit | MCP Server | exec_tool + osascript (current) | CalDAV |
|---|---|---|---|---|
| Mechanism | In-process native EventKit | Local MCP server, nanobot as client | exec_tool runs osascript | Direct iCloud/CalDAV backend |
| nanobot changes | New tool + pyobjc dep | None (reuse MCP framework) | **None** (reuse exec_tool) | New CalDAV tool |
| Data model | Structured Python objects | Standard MCP schema | Text, agent parses | Structured (icalendar) |
| External deps | pyobjc-framework-EventKit | Node.js + working MCP package | **None** | caldav Python lib |
| Offline | Yes | Yes | **Yes** | No (needs network) |
| "On My Mac" calendars | Yes | Yes | **Yes** | No |
| macOS TCC permission | Yes (poor CLI UX) | Yes | Yes (one-time grant) | No |

**Current implementation: exec_tool + osascript**

MCP route was investigated and abandoned — all major community packages are not self-contained (see below). osascript has zero dependencies and is verified working.

**Future upgrade path**: if osascript text output becomes unstable to parse, write a lightweight in-repo MCP server (~60 lines Node.js + osascript) to get structured schema.

---

## Community MCP Package Investigation

| Package | Issue |
|---|---|
| `mcp-apple-calendars` | HTTP client only — requires a separate bridge server on localhost:8080 |
| `mcp-server-apple-events` | Requires manually compiled Swift binary not included in the npm package |

---

## Implementation: cal.py Wrapper

Rather than having the agent write AppleScript directly, all operations go through `nanobot/skills/calendar/scripts/cal.py`. The agent only passes simple CLI arguments — it never touches AppleScript.

**Why a wrapper?** The agent (especially smaller/faster models) repeatedly ignores AppleScript rules in SKILL.md and generates one-liner scripts with locale-dependent date literals (e.g. `date "2026-06-18 15:00:00"` silently produces year 12186 on Chinese macOS). The wrapper eliminates the entire class of AppleScript bugs.

### Known AppleScript pitfalls handled by cal.py

| Bug | Fix |
|---|---|
| Locale-dependent date literals produce wrong year | Set date components individually via `make_date_block()` |
| Reference aliasing: `set a to x; set b to x` → both alias same object | Separate `make_date_block()` calls for start and end |
| `result` is a reserved AppleScript variable | Use `resultStr` instead |

### cal.py interface

```
nanobot/skills/calendar/scripts/cal.py
```

Referenced at runtime via `$NANOBOT_ROOT` env var injected at startup in `nanobot/cli/commands.py`:

```python
os.environ.setdefault("NANOBOT_ROOT", str(Path(__file__).parent.parent.parent))
```

Commands:

```bash
cal.py list [--date YYYY-MM-DD]
cal.py add  --title TITLE --date YYYY-MM-DD --start HH:MM [--end HH:MM]
            [--calendar NAME] [--location LOC] [--notes "text"] [--alarm N]
cal.py update --title TITLE --date YYYY-MM-DD --start HH:MM
              [--new-title] [--new-date] [--new-start] [--new-end]
              [--new-location] [--new-notes]
cal.py delete --title TITLE --date YYYY-MM-DD --start HH:MM [--calendar NAME]
```

Defaults:
- `--end`: start + 1 hour if omitted
- `--calendar`: `Home`

### Alarm support

Native Calendar.app alerts via:
```applescript
make new display alarm at beginning of newEvent with properties {trigger interval:-N}
```
where N is minutes before the event. Agent uses `--alarm N`; never cron for this.

---

## Skill Design

`nanobot/skills/calendar/SKILL.md` — built-in skill loaded automatically. Key rules enforced:

- **Never write raw osascript** — always use cal.py
- **Never use cron for user-facing reminders** — use cal.py `--alarm N`
- **Never ask the user for calendar name** — default to `Home`
- **Title**: activity name only, ≤ 4 words; never enumerate items
- **Notes**: shopping lists, agendas, any extra detail as bullet points
- **Validation**: after every add/delete, read back with `list --date` and base the reply on the actual result

---

## cron vs. Calendar distinction

| Situation | Use |
|---|---|
| User wants an appointment or event | cal.py |
| User wants a reminder tied to an event | cal.py `--alarm N` |
| Agent should run a task automatically | cron |
| Recurring background job | cron |

Rule documented in both `calendar/SKILL.md` and `cron/SKILL.md`.

---

## File Structure

```
nanobot/skills/calendar/
    SKILL.md                    # built-in skill with all rules and examples
    scripts/
        cal.py                  # AppleScript wrapper, locale-safe

nanobot/cli/commands.py         # injects NANOBOT_ROOT at startup

docs/feature/
    calendar-integration-design.md
```

---

## Design Decisions

| Question | Decision | Reason |
|---|---|---|
| Calendar access method | exec_tool + osascript | Community MCP packages all require extra infrastructure; osascript has zero deps |
| PyObjC | No | TCC + asyncio compatibility issues outweigh benefits |
| Write own MCP server | Not yet | osascript working; revisit if structured schema becomes necessary |
| Google Calendar | Deferred | Future iteration |
| Time parsing | LLM handles it | No extra NLP lib needed |
| Reminder implementation | Calendar.app native alarm | System notifications are complex; Calendar.app already has a complete alert mechanism |
| Hardcoded script path | No — use $NANOBOT_ROOT | Scripts live in repo under `nanobot/skills/calendar/scripts/`; env var injected at startup makes path portable across installs |
| Agent writes AppleScript | No — cal.py wrapper | Smaller models repeatedly ignore AppleScript rules; wrapper eliminates the entire bug class |
| Default end time | start + 1 hour (in cal.py) | Enforced in code, not in prompt — agent cannot forget it |
