---
name: weather
description: Current weather and forecasts via Open-Meteo (free, no API key). Structured JSON for one or more locations; you write the prose.
homepage: https://open-meteo.com/en/docs
metadata: {"nanobot":{"emoji":"🌤️","requires":{"bins":["python3"]}}}
---

# Weather

Use `exec_tool` to run the Open-Meteo CLI. It emits **structured JSON** — you turn
it into a natural sentence. Do **not** invent numbers; only report what the JSON
returns.

```bash
python3 $NANOBOT_ROOT/nanobot/skills/weather/scripts/weather.py <command> -l "City, Region" ...
```

## Commands

| Command | Data | Range | Use for |
|---|---|---|---|
| `brief` | high/low + morning/evening samples | **next 24h from now** | "how's the weather", daily briefing |
| `forecast` | daily | next N days | "tomorrow?", "will it rain this weekend?" |
| `hourly` | raw hourly | one day | "will it rain at 4pm?", "when is it hottest today?" |

`brief` covers the **next 24 hours**, not the calendar day — ask it at night and
the morning/evening samples are **tomorrow's**; ask early and they're today's.

```bash
weather.py brief    -l "Santa Clara, CA"
weather.py forecast -l "Santa Clara, CA" --days 3
weather.py hourly   -l "Santa Clara, CA" --date 2026-06-30
```

## Locations

- `-l` / `--location` is **repeatable** — pass several to compare in one call
  (all fetched together, one request):
  ```bash
  weather.py brief -l "home=Santa Clara, CA" -l "work=Mountain View, CA"
  ```
- Optional **label** with `label=Address` — it's echoed back so you can say
  "home is …, work is …".
- **Resolving where to query** (do this yourself, then pass a real address):
  1. An explicit place in the request ("weather in NYC") → use it.
  2. "home" / "work" / similar → use the concrete address you know from context
     or memory (e.g. `-l "home=Santa Clara, CA"`).
  3. Nothing given → use the user's current location from your runtime context.
- Always pass a real place name (`"Santa Clara, CA"`), never a bare label.

## Options (all commands)

- `--units metric|imperial` — default `metric` (°C, km/h, mm). **Leave it off
  (Celsius) unless the user explicitly wants Fahrenheit.** Do **not** pick units
  from the location's country — a US city does **not** mean °F.
  `celsius` / `fahrenheit` are also accepted (as is `--fahrenheit` / `--celsius`).
- `--timezone` — pass the user's timezone from your runtime context (e.g.
  `America/Los_Angeles`). Omit to let it infer from the coordinates.
- `brief` only: `--morning-hour H` / `--evening-hour H` (24h clock, default 8/18)
  — which hours to sample for the morning/evening snapshots.

## Output

JSON. Field names are **unit-neutral**; the top-level `units` object says which
units the numbers are in. `condition` is a category (e.g. `partly_cloudy`,
`rain`, `clear`). `rain_prob` is the chance of rain as a **percent** — report it
as a number ("10% chance of rain", "0% — no rain expected"), not a vague word.
Example (`brief`):

For `brief`, `high` / `low` / `condition` / `rain_prob` summarize the **next 24
hours**. `morning` and `evening` are **single-hour snapshots** (not averages,
not "now") whose `time` is a **full local datetime** — check its date against
today to know if it's today or tomorrow.

```json
{
  "as_of": "2026-06-30T23:53-07:00",
  "window": "next_24h",
  "units": {"temperature": "C", "wind": "km/h", "precip": "mm"},
  "locations": [
    {
      "label": "home",
      "location": "Santa Clara, California, US",
      "high": 28, "low": 12,
      "condition": "mainly_clear",
      "rain_prob": 0,
      "morning": {"time": "2026-07-01T08:00", "temp": 14, "condition": "clear", "precip_prob": 0},
      "evening": {"time": "2026-07-01T18:00", "temp": 25, "condition": "clear", "precip_prob": 0}
    }
  ]
}
```

**Report numbers in exactly the units the top-level `units` says — never convert
them yourself** (if it says `C`, say °C). When you mention the snapshots, **state
the clock time and, if it's not today, say "tomorrow"**: "tomorrow 8am 14°C, 6pm
25°C". Don't call 18:00 "night". Report `rain_prob` as a percentage ("0% — no
rain", "20% chance"), never a vague word. Write the sentence yourself, e.g. "Next 24h in Santa Clara: 12–28°C, mostly
clear, no rain; tomorrow 14°C at 8am, 25°C by 6pm."

## On failure

If the command exits non-zero (network down, unknown place, a date outside the
forecast window), it prints a clear `ERROR:` line and returns **no** weather.
**Say you couldn't get the weather and why — never make up a forecast.**
