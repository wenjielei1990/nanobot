#!/usr/bin/env python3
"""Baby activity tracker — log and query feeding/diaper records.

Usage:
  baby_tracker.py log --type feeding|diaper --data '{...}'
  baby_tracker.py get [--date YYYY-MM-DD] [--start ISO] [--end ISO] [--type feeding|diaper]
"""

import argparse
import json
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

WORKSPACE = Path.home() / ".nanobot" / "workspace" / "baby-activity-tracker"


def data_dir() -> Path:
    WORKSPACE.mkdir(parents=True, exist_ok=True)
    return WORKSPACE


def jsonl_path(d: date) -> Path:
    return data_dir() / f"{d.isoformat()}.jsonl"


def validate_feeding(record: dict) -> str | None:
    method = record.get("feeding_method")
    if method not in ("direct", "bottle"):
        return "feeding_method must be 'direct' or 'bottle'"
    if method == "direct":
        if record.get("feeding_type") != "breastmilk":
            return "direct feeding_method requires feeding_type 'breastmilk'"
        if "amount_ml" in record:
            return "amount_ml should not be set for direct feeding"
        if "duration_left_min" not in record or "duration_right_min" not in record:
            return "direct feeding requires both duration_left_min and duration_right_min"
    if method == "bottle":
        if "amount_ml" not in record:
            return "bottle feeding requires amount_ml"
    return None


def validate_diaper(record: dict) -> str | None:
    if record.get("content") not in ("pee", "poop", "both", "dry"):
        return "content must be one of: pee, poop, both, dry"
    return None


def confirmation_message(record: dict) -> str:
    ts = datetime.fromisoformat(record["timestamp"])
    t = ts.strftime("%H:%M")
    if record["type"] == "feeding":
        method = record.get("feeding_method", "")
        ft = record.get("feeding_type", "")
        if method == "bottle":
            ml = record.get("amount_ml", "?")
            return f"已记录：{t} {ft} 瓶喂 {ml}ml"
        left = record.get("duration_left_min", 0)
        right = record.get("duration_right_min", 0)
        return f"已记录：{t} 母乳亲喂 左{left}分钟 右{right}分钟"
    content = record.get("content", "?")
    amount = record.get("amount", "")
    suffix = f" ({amount})" if amount else ""
    return f"已记录：{t} 换尿布 {content}{suffix}"


def cmd_log(args):
    try:
        record = json.loads(args.data)
    except json.JSONDecodeError as e:
        print(f"ERROR: invalid JSON: {e}", file=sys.stderr)
        sys.exit(1)

    record["type"] = args.type
    if "timestamp" not in record:
        record["timestamp"] = datetime.now().isoformat(timespec="seconds")

    err = validate_feeding(record) if args.type == "feeding" else validate_diaper(record)
    if err:
        print(f"ERROR: {err}", file=sys.stderr)
        sys.exit(1)

    ts = datetime.fromisoformat(record["timestamp"])
    path = jsonl_path(ts.date())
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")

    print(confirmation_message(record))


def read_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    records = []
    with path.open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                try:
                    records.append(json.loads(line))
                except json.JSONDecodeError:
                    pass
    return records


def cmd_get(args):
    records: list[dict] = []

    if args.date:
        d = date.today() if args.date == "today" else date.fromisoformat(args.date)
        records = read_jsonl(jsonl_path(d))
    elif args.start and args.end:
        start_dt = datetime.fromisoformat(args.start)
        end_dt = datetime.fromisoformat(args.end)
        current = start_dt.date()
        while current <= end_dt.date():
            for r in read_jsonl(jsonl_path(current)):
                try:
                    rt = datetime.fromisoformat(r["timestamp"])
                    if start_dt <= rt <= end_dt:
                        records.append(r)
                except (KeyError, ValueError):
                    pass
            current += timedelta(days=1)
    else:
        records = read_jsonl(jsonl_path(date.today()))

    if args.type:
        records = [r for r in records if r.get("type") == args.type]

    records.sort(key=lambda r: r.get("timestamp", ""))
    print(json.dumps(records, ensure_ascii=False, indent=2))


def cmd_last(args):
    """Return the most recent N records, searching backwards up to 30 days."""
    found: list[dict] = []
    today = date.today()
    for i in range(30):
        d = today - timedelta(days=i)
        batch = read_jsonl(jsonl_path(d))
        if args.type:
            batch = [r for r in batch if r.get("type") == args.type]
        found = batch + found  # prepend older records
        if len(found) >= args.n:
            break
    found.sort(key=lambda r: r.get("timestamp", ""))
    result = found[-args.n:]
    print(json.dumps(result, ensure_ascii=False, indent=2))


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd")

    p_log = sub.add_parser("log")
    p_log.add_argument("--type", required=True, choices=["feeding", "diaper"])
    p_log.add_argument("--data", required=True, help="JSON string of the record fields")

    p_get = sub.add_parser("get")
    p_get.add_argument("--date", default=None, help="YYYY-MM-DD or 'today'")
    p_get.add_argument("--start", default=None, help="ISO datetime")
    p_get.add_argument("--end", default=None, help="ISO datetime")
    p_get.add_argument("--type", default=None, choices=["feeding", "diaper"])

    p_last = sub.add_parser("last")
    p_last.add_argument("--type", default=None, choices=["feeding", "diaper"])
    p_last.add_argument("--n", type=int, default=1, help="number of records to return")

    args = parser.parse_args()
    if args.cmd == "log":
        cmd_log(args)
    elif args.cmd == "get":
        cmd_get(args)
    elif args.cmd == "last":
        cmd_last(args)
    else:
        parser.print_help()
        sys.exit(1)


if __name__ == "__main__":
    main()
