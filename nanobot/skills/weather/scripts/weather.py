#!/usr/bin/env python3
"""Open-Meteo weather CLI for the nanobot weather skill.

Standalone, stdlib-only (no nanobot imports). Emits structured JSON on stdout;
the agent turns it into prose. On any failure it prints a clear message to
stderr and exits non-zero — it never returns a fabricated or silently-empty
weather, so the agent can honestly say "couldn't get the weather" instead of
guessing.

Commands (data layer + range):
  brief    daily + hourly (commute sampling)   today
  forecast daily                                next N days
  hourly   raw hourly                           one given day

Locations: -l / --location is repeatable; every location is geocoded (cached)
and all of them are fetched in a single Open-Meteo call. A location may carry a
label, e.g.  -l "home=Santa Clara, CA".
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
FORECAST_WINDOW_DAYS = 15  # Open-Meteo forecast horizon (~16 days)
_HTTP_TIMEOUT = 15

DAILY_FIELDS = [
    "temperature_2m_max",
    "temperature_2m_min",
    "precipitation_probability_max",
    "precipitation_sum",
    "weather_code",
    "sunrise",
    "sunset",
]
HOURLY_FIELDS = [
    "temperature_2m",
    "apparent_temperature",
    "precipitation_probability",
    "precipitation",
    "weather_code",
    "wind_speed_10m",
    "relative_humidity_2m",
]

UNIT_PRESETS = {
    "metric": {
        "params": {
            "temperature_unit": "celsius",
            "wind_speed_unit": "kmh",
            "precipitation_unit": "mm",
        },
        "labels": {"temperature": "C", "wind": "km/h", "precip": "mm"},
    },
    "imperial": {
        "params": {
            "temperature_unit": "fahrenheit",
            "wind_speed_unit": "mph",
            "precipitation_unit": "inch",
        },
        "labels": {"temperature": "F", "wind": "mph", "precip": "in"},
    },
}

# WMO weather interpretation codes → coarse condition categories (lookup, not NL).
_WMO = {
    0: "clear",
    1: "mainly_clear",
    2: "partly_cloudy",
    3: "overcast",
    45: "fog",
    48: "fog",
    51: "drizzle",
    53: "drizzle",
    55: "drizzle",
    56: "freezing_drizzle",
    57: "freezing_drizzle",
    61: "rain",
    63: "rain",
    65: "rain",
    66: "freezing_rain",
    67: "freezing_rain",
    71: "snow",
    73: "snow",
    75: "snow",
    77: "snow_grains",
    80: "rain_showers",
    81: "rain_showers",
    82: "rain_showers",
    85: "snow_showers",
    86: "snow_showers",
    95: "thunderstorm",
    96: "thunderstorm_hail",
    99: "thunderstorm_hail",
}


def _fail(message: str) -> "None":
    """Print a clear error to stderr and exit non-zero (never fabricate weather)."""
    print(f"ERROR: {message}", file=sys.stderr)
    sys.exit(1)


def _http_get_json(url: str, params: dict[str, Any]) -> Any:
    full = f"{url}?{urllib.parse.urlencode(params)}"
    req = urllib.request.Request(full, headers={"User-Agent": "nanobot-weather/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=_HTTP_TIMEOUT) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        _fail(f"weather API HTTP {exc.code} ({exc.reason}) for {url}")
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        _fail(f"network error reaching {url}: {exc}")
    except json.JSONDecodeError as exc:
        _fail(f"invalid JSON from {url}: {exc}")


# --- geocoding (with on-disk cache) -----------------------------------------


def _cache_path() -> Path:
    base = Path.home() / ".nanobot" / "workspace" / "cache"
    try:
        base.mkdir(parents=True, exist_ok=True)
        return base / "weather_geocode.json"
    except OSError:
        return Path(tempfile.gettempdir()) / "nanobot_weather_geocode.json"


def _load_cache(path: Path) -> dict[str, Any]:
    try:
        return json.loads(path.read_text("utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def _save_cache(path: Path, cache: dict[str, Any]) -> None:
    try:
        path.write_text(json.dumps(cache, ensure_ascii=False), "utf-8")
    except OSError:
        pass  # cache is best-effort; a write failure must not break the query


# Open-Meteo geocoding takes a bare place name (not "City, Region") and returns
# admin1 as a full name ("California"), so map US state codes to disambiguate
# "City, CA"-style qualifiers.
_US_STATES = {
    "AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas",
    "CA": "California", "CO": "Colorado", "CT": "Connecticut", "DE": "Delaware",
    "FL": "Florida", "GA": "Georgia", "HI": "Hawaii", "ID": "Idaho",
    "IL": "Illinois", "IN": "Indiana", "IA": "Iowa", "KS": "Kansas",
    "KY": "Kentucky", "LA": "Louisiana", "ME": "Maine", "MD": "Maryland",
    "MA": "Massachusetts", "MI": "Michigan", "MN": "Minnesota", "MS": "Mississippi",
    "MO": "Missouri", "MT": "Montana", "NE": "Nebraska", "NV": "Nevada",
    "NH": "New Hampshire", "NJ": "New Jersey", "NM": "New Mexico", "NY": "New York",
    "NC": "North Carolina", "ND": "North Dakota", "OH": "Ohio", "OK": "Oklahoma",
    "OR": "Oregon", "PA": "Pennsylvania", "RI": "Rhode Island", "SC": "South Carolina",
    "SD": "South Dakota", "TN": "Tennessee", "TX": "Texas", "UT": "Utah",
    "VT": "Vermont", "VA": "Virginia", "WA": "Washington", "WV": "West Virginia",
    "WI": "Wisconsin", "WY": "Wyoming", "DC": "District of Columbia",
}


def _score_result(result: dict[str, Any], qualifiers: list[str]) -> int:
    """Score how well a geocoding result matches the "City, Region" qualifiers."""
    admin1 = (result.get("admin1") or "").lower()
    country = (result.get("country") or "").lower()
    country_code = (result.get("country_code") or "").lower()
    score = 0
    for q in qualifiers:
        ql = q.lower()
        state = _US_STATES.get(q.upper())
        if state and state.lower() == admin1:
            score += 3
        elif ql and ql in (admin1, country):
            score += 3
        elif ql and ql == country_code:
            score += 2
        elif ql and (ql in admin1.split() or ql in country.split()):
            score += 1
    return score


def _geocode(query: str, cache: dict[str, Any]) -> tuple[float, float, str]:
    key = query.strip().lower()
    cached = cache.get(key)
    if cached:
        return cached["lat"], cached["lon"], cached["name"]

    parts = [p.strip() for p in query.split(",") if p.strip()]
    if not parts:
        _fail(f"empty location: {query!r}")
    primary, qualifiers = parts[0], parts[1:]

    data = _http_get_json(
        GEOCODE_URL, {"name": primary, "count": 10, "language": "en", "format": "json"}
    )
    results = (data or {}).get("results") or []
    if not results:
        _fail(f"could not find a location matching {query!r}")
    if qualifiers:
        # Stable sort keeps the API's relevance order among equal-scoring ties.
        results = sorted(
            results, key=lambda r: _score_result(r, qualifiers), reverse=True
        )
    top = results[0]
    resolved = ", ".join(
        part
        for part in (top.get("name"), top.get("admin1"), top.get("country_code"))
        if part
    )
    cache[key] = {"lat": top["latitude"], "lon": top["longitude"], "name": resolved}
    return top["latitude"], top["longitude"], resolved


def _parse_location_arg(raw: str) -> tuple[str | None, str]:
    """Parse "label=Address" (label optional) into (label, address)."""
    if "=" in raw:
        label, _, address = raw.partition("=")
        label, address = label.strip(), address.strip()
        if label and address:
            return label, address
    return None, raw.strip()


def _resolve_locations(
    location_args: list[str], cache: dict[str, Any]
) -> list[dict[str, Any]]:
    resolved: list[dict[str, Any]] = []
    for raw in location_args:
        label, address = _parse_location_arg(raw)
        if not address:
            _fail("empty --location value")
        lat, lon, name = _geocode(address, cache)
        resolved.append(
            {"label": label, "query": address, "lat": lat, "lon": lon, "resolved": name}
        )
    return resolved


# --- forecast fetch ----------------------------------------------------------


def _fetch(
    locations: list[dict[str, Any]],
    *,
    units: str,
    timezone: str,
    daily: bool,
    hourly: bool,
    forecast_days: int | None = None,
    forecast_hours: int | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
) -> list[dict[str, Any]]:
    """One Open-Meteo call for all coordinates; returns a per-location list."""
    preset = UNIT_PRESETS[units]
    params: dict[str, Any] = {
        "latitude": ",".join(str(loc["lat"]) for loc in locations),
        "longitude": ",".join(str(loc["lon"]) for loc in locations),
        "timezone": timezone,
        **preset["params"],
    }
    if daily:
        params["daily"] = ",".join(DAILY_FIELDS)
    if hourly:
        params["hourly"] = ",".join(HOURLY_FIELDS)
    if forecast_days is not None:
        params["forecast_days"] = forecast_days
    if forecast_hours is not None:
        params["forecast_hours"] = forecast_hours
    if start_date is not None:
        params["start_date"] = start_date
    if end_date is not None:
        params["end_date"] = end_date

    data = _http_get_json(FORECAST_URL, params)
    # Open-Meteo returns a bare object for a single coordinate, an array for many.
    results = data if isinstance(data, list) else [data]
    if len(results) != len(locations):
        _fail(
            f"weather API returned {len(results)} result(s) for "
            f"{len(locations)} location(s)"
        )
    return results


# --- interpretation ----------------------------------------------------------


def _condition(weather_code: Any) -> str:
    try:
        return _WMO.get(int(weather_code), "unknown")
    except (TypeError, ValueError):
        return "unknown"


def _round(value: Any) -> Any:
    return round(value) if isinstance(value, (int, float)) else value


def _daypart_slot(hourly: dict[str, Any], hour: int) -> dict[str, Any] | None:
    """Single-hour snapshot (not an average) at the next `hour:00` in the window.

    Because the window starts at the current hour, this is today's if that hour
    hasn't passed yet, otherwise tomorrow's — the full dated ``time`` makes which
    one explicit.
    """
    suffix = f"T{hour:02d}:00"
    times = hourly.get("time", [])
    idx = next((i for i, ts in enumerate(times) if ts.endswith(suffix)), None)
    if idx is None:
        return None
    return {
        "time": times[idx],  # full local datetime → today vs tomorrow is explicit
        "temp": _round(hourly["temperature_2m"][idx]),
        "condition": _condition(hourly["weather_code"][idx]),
        "precip_prob": hourly["precipitation_probability"][idx],
    }


# --- commands ----------------------------------------------------------------


def _envelope(units: str, extra: dict[str, Any] | None = None) -> dict[str, Any]:
    env = {
        "as_of": datetime.now().astimezone().isoformat(timespec="minutes"),
        "units": UNIT_PRESETS[units]["labels"],
    }
    if extra:
        env.update(extra)
    return env


def _nums(values: list[Any]) -> list[float]:
    return [v for v in values if isinstance(v, (int, float))]


def cmd_brief(args: argparse.Namespace, cache: dict[str, Any]) -> dict[str, Any]:
    # The brief covers the next 24 hours from now (not the calendar day), so a
    # night-time question naturally reports tomorrow morning, an early one today.
    locations = _resolve_locations(args.location, cache)
    results = _fetch(
        locations,
        units=_resolve_units(args),
        timezone=args.timezone,
        daily=False,
        hourly=True,
        forecast_hours=24,
    )
    out = []
    for loc, res in zip(locations, results):
        hourly = res.get("hourly", {})
        temps = _nums(hourly.get("temperature_2m", []))
        probs = _nums(hourly.get("precipitation_probability", []))
        codes = _nums(hourly.get("weather_code", []))
        out.append(
            {
                "label": loc["label"],
                "location": loc["resolved"],
                "high": _round(max(temps)) if temps else None,
                "low": _round(min(temps)) if temps else None,
                # Most-significant code in the window (higher WMO ~ more notable).
                "condition": _condition(max(codes)) if codes else "unknown",
                "rain_prob": max(probs) if probs else None,
                "morning": _daypart_slot(hourly, args.morning_hour),
                "evening": _daypart_slot(hourly, args.evening_hour),
            }
        )
    return _envelope(_resolve_units(args), {"window": "next_24h", "locations": out})


def cmd_forecast(args: argparse.Namespace, cache: dict[str, Any]) -> dict[str, Any]:
    locations = _resolve_locations(args.location, cache)
    results = _fetch(
        locations,
        units=_resolve_units(args),
        timezone=args.timezone,
        daily=True,
        hourly=False,
        forecast_days=args.days,
    )
    out = []
    for loc, res in zip(locations, results):
        daily = res.get("daily", {})
        days = []
        for i, day in enumerate(daily.get("time", [])):
            prob = (daily.get("precipitation_probability_max") or [])[i:i + 1]
            prob = prob[0] if prob else None
            days.append(
                {
                    "date": day,
                    "high": _round(daily["temperature_2m_max"][i]),
                    "low": _round(daily["temperature_2m_min"][i]),
                    "condition": _condition(daily["weather_code"][i]),
                    "rain_prob": prob,
                    "precip_sum": daily["precipitation_sum"][i],
                    "sunrise": daily["sunrise"][i],
                    "sunset": daily["sunset"][i],
                }
            )
        out.append(
            {"label": loc["label"], "location": loc["resolved"], "days": days}
        )
    return _envelope(_resolve_units(args), {"locations": out})


def _validate_hourly_date(raw: str) -> str:
    try:
        requested = datetime.strptime(raw, "%Y-%m-%d").date()
    except ValueError:
        _fail(f"invalid --date {raw!r}; expected YYYY-MM-DD")
    today = date.today()
    if requested < today:
        _fail(
            f"{raw} is in the past; this forecast API only covers today onward "
            "(past dates need the historical weather API)"
        )
    if requested > today + timedelta(days=FORECAST_WINDOW_DAYS):
        _fail(
            f"{raw} is beyond the ~{FORECAST_WINDOW_DAYS + 1}-day forecast window"
        )
    return raw


def cmd_hourly(args: argparse.Namespace, cache: dict[str, Any]) -> dict[str, Any]:
    day = _validate_hourly_date(args.date)
    locations = _resolve_locations(args.location, cache)
    results = _fetch(
        locations,
        units=_resolve_units(args),
        timezone=args.timezone,
        daily=False,
        hourly=True,
        start_date=day,
        end_date=day,
    )
    out = []
    for loc, res in zip(locations, results):
        hourly = res.get("hourly", {})
        rows = []
        for i, ts in enumerate(hourly.get("time", [])):
            rows.append(
                {
                    "time": ts,
                    "temp": hourly["temperature_2m"][i],
                    "apparent_temp": hourly["apparent_temperature"][i],
                    "precip_prob": hourly["precipitation_probability"][i],
                    "precip": hourly["precipitation"][i],
                    "condition": _condition(hourly["weather_code"][i]),
                    "wind": hourly["wind_speed_10m"][i],
                    "humidity": hourly["relative_humidity_2m"][i],
                }
            )
        out.append(
            {"label": loc["label"], "location": loc["resolved"], "hours": rows}
        )
    return _envelope(_resolve_units(args), {"date": day, "locations": out})


# --- argument parsing --------------------------------------------------------


def _add_common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "-l",
        "--location",
        action="append",
        required=True,
        metavar='"[label=]City, Region"',
        help="location to query; repeatable. Optional label: -l 'home=Santa Clara, CA'",
    )
    parser.add_argument(
        "--units",
        choices=["metric", "imperial", "celsius", "fahrenheit"],
        default="metric",
        help="metric/celsius (C/km/h/mm, default) or imperial/fahrenheit (F/mph/in)",
    )
    # Tolerate the natural unit words as flags too (celsius/fahrenheit).
    parser.add_argument(
        "--fahrenheit", "--imperial", dest="fahrenheit", action="store_true",
        help="shorthand for --units imperial",
    )
    parser.add_argument(
        "--celsius", "--metric", dest="celsius", action="store_true",
        help="shorthand for --units metric",
    )
    parser.add_argument(
        "--timezone",
        default="auto",
        help="IANA tz (pass the client's timezone); default 'auto' (infer from coords)",
    )


# celsius/fahrenheit are user-facing synonyms for the API's metric/imperial.
_UNIT_ALIAS = {"metric": "metric", "imperial": "imperial",
               "celsius": "metric", "fahrenheit": "imperial"}


def _resolve_units(args: argparse.Namespace) -> str:
    if getattr(args, "fahrenheit", False):
        return "imperial"
    if getattr(args, "celsius", False):
        return "metric"
    return _UNIT_ALIAS[args.units]


def main() -> None:
    parser = argparse.ArgumentParser(description="Open-Meteo weather (JSON output).")
    sub = parser.add_subparsers(dest="command", required=True)

    p_brief = sub.add_parser(
        "brief", help="next 24h: high/low, condition, rain chance, morning/evening"
    )
    _add_common(p_brief)
    p_brief.add_argument("--morning-hour", type=int, default=8, dest="morning_hour")
    p_brief.add_argument("--evening-hour", type=int, default=18, dest="evening_hour")
    p_brief.set_defaults(func=cmd_brief)

    p_fc = sub.add_parser("forecast", help="daily forecast for the next N days")
    _add_common(p_fc)
    p_fc.add_argument("--days", type=int, default=3)
    p_fc.set_defaults(func=cmd_forecast)

    p_hr = sub.add_parser("hourly", help="raw hourly forecast for one day")
    _add_common(p_hr)
    p_hr.add_argument("--date", required=True, help="YYYY-MM-DD (today onward)")
    p_hr.set_defaults(func=cmd_hourly)

    args = parser.parse_args()

    cache_path = _cache_path()
    cache = _load_cache(cache_path)
    result = args.func(args, cache)
    _save_cache(cache_path, cache)

    json.dump(result, sys.stdout, ensure_ascii=False, indent=2)
    sys.stdout.write("\n")


if __name__ == "__main__":
    main()
