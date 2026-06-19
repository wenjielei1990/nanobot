#!/usr/bin/env python3
"""Apple Calendar helper — locale-safe event management via osascript.

Usage:
  python3 cal.py list [--date YYYY-MM-DD]
  python3 cal.py add    --title TITLE --date YYYY-MM-DD --start HH:MM [--end HH:MM]
                        [--calendar NAME] [--location LOC] [--notes "text"] [--alarm N]
  python3 cal.py update --title TITLE --date YYYY-MM-DD --start HH:MM
                        [--calendar NAME]
                        [--new-title TITLE] [--new-date YYYY-MM-DD]
                        [--new-start HH:MM] [--new-end HH:MM]
                        [--new-location LOC] [--new-notes "text"]
  python3 cal.py delete --title TITLE --date YYYY-MM-DD --start HH:MM [--calendar NAME]
"""

import argparse
import subprocess
import sys


def run(script: str) -> str:
    result = subprocess.run(["osascript", "-e", script], capture_output=True, text=True)
    if result.returncode != 0:
        print("ERROR:", result.stderr.strip(), file=sys.stderr)
        sys.exit(1)
    return result.stdout.strip()


def make_date_block(var: str, year: int, month: int, day: int, hour: int, minute: int) -> str:
    return (
        f"set {var} to current date\n"
        f"set year of {var} to {year}\n"
        f"set month of {var} to {month}\n"
        f"set day of {var} to {day}\n"
        f"set hours of {var} to {hour}\n"
        f"set minutes of {var} to {minute}\n"
        f"set seconds of {var} to 0"
    )


def parse_date(s: str):
    y, m, d = s.split("-")
    return int(y), int(m), int(d)


def parse_time(s: str):
    h, mi = s.split(":")
    return int(h), int(mi)


def cmd_list(args):
    if args.date:
        y, m, d = parse_date(args.date)
        date_start = make_date_block("startDate", y, m, d, 0, 0)
        date_end   = make_date_block("endDate",   y, m, d, 23, 59)
        script = f"""
tell application "Calendar"
  {date_start}
  {date_end}
  set resultStr to ""
  repeat with c in every calendar
    set evts to (every event of c whose start date >= startDate and start date <= endDate)
    repeat with e in evts
      set noteStr to ""
      try
        set noteStr to description of e
      end try
      set resultStr to resultStr & name of c & " | " & summary of e & " | " & (start date of e as string) & " | " & (end date of e as string) & " | notes:" & noteStr & "\\n"
    end repeat
  end repeat
  return resultStr
end tell"""
    else:
        script = """
tell application "Calendar"
  set calNames to {}
  repeat with c in every calendar
    set end of calNames to name of c
  end repeat
  return calNames
end tell"""
    print(run(script))


def add_one_hour(h: int, mi: int) -> tuple[int, int]:
    total = h * 60 + mi + 60
    return total // 60 % 24, total % 60


def cmd_add(args):
    y, m, d     = parse_date(args.date)
    sh, smi     = parse_time(args.start)
    if args.end:
        eh, emi = parse_time(args.end)
    else:
        eh, emi = add_one_hour(sh, smi)
    calendar    = args.calendar or "Home"
    title       = args.title.replace('"', '\\"')
    location    = (args.location or "").replace('"', '\\"')
    notes       = (args.notes or "").replace('"', '\\"').replace("\\n", "\\n")
    alarm       = args.alarm

    date_start  = make_date_block("startDate", y, m, d, sh, smi)
    date_end    = make_date_block("endDate",   y, m, d, eh, emi)

    props = f'summary:"{title}", start date:startDate, end date:endDate'
    if location:
        props += f', location:"{location}"'
    if notes:
        props += f', description:"{notes}"'

    alarm_line = ""
    if alarm:
        alarm_line = f"make new display alarm at beginning of newEvent with properties {{trigger interval:{-abs(alarm)}}}"

    script = f"""
tell application "Calendar"
  tell calendar "{calendar}"
    {date_start}
    {date_end}
    set newEvent to make new event with properties {{{props}}}
    {alarm_line}
  end tell
end tell"""
    out = run(script)
    print("Created:", out)


def cmd_update(args):
    y, m, d  = parse_date(args.date)
    sh, smi  = parse_time(args.start)
    calendar = args.calendar or "Home"
    title    = args.title.replace('"', '\\"')

    find_date = make_date_block("targetDate", y, m, d, sh, smi)

    update_lines = []

    if args.new_title:
        t = args.new_title.replace('"', '\\"')
        update_lines.append(f'set summary of e to "{t}"')

    if args.new_date or args.new_start:
        ny, nm, nd = parse_date(args.new_date or args.date)
        nh, nmi    = parse_time(args.new_start or args.start)
        update_lines.append(make_date_block("newStart", ny, nm, nd, nh, nmi))
        update_lines.append("set start date of e to newStart")

    if args.new_end:
        base_date = args.new_date or args.date
        ny, nm, nd = parse_date(base_date)
        nh, nmi    = parse_time(args.new_end)
        update_lines.append(make_date_block("newEnd", ny, nm, nd, nh, nmi))
        update_lines.append("set end date of e to newEnd")

    if args.new_location is not None:
        loc = args.new_location.replace('"', '\\"')
        update_lines.append(f'set location of e to "{loc}"')

    if args.new_notes is not None:
        notes = args.new_notes.replace('"', '\\"').replace("\\n", "\\n")
        update_lines.append(f'set description of e to "{notes}"')

    if not update_lines:
        print("Nothing to update — no --new-* flags provided.", file=sys.stderr)
        sys.exit(1)

    updates = "\n      ".join(update_lines)

    script = f"""
tell application "Calendar"
  tell calendar "{calendar}"
    {find_date}
    set evts to (every event whose summary is "{title}" and start date is targetDate)
    repeat with e in evts
      {updates}
    end repeat
  end tell
end tell"""
    run(script)
    print("Updated.")


def cmd_delete(args):
    y, m, d  = parse_date(args.date)
    sh, smi  = parse_time(args.start)
    calendar = args.calendar or "Home"
    title    = args.title.replace('"', '\\"')

    date_block = make_date_block("targetDate", y, m, d, sh, smi)

    script = f"""
tell application "Calendar"
  tell calendar "{calendar}"
    {date_block}
    set evts to (every event whose summary is "{title}" and start date is targetDate)
    repeat with e in evts
      delete e
    end repeat
  end tell
end tell"""
    run(script)
    print("Deleted.")


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd")

    p_list = sub.add_parser("list")
    p_list.add_argument("--date")

    p_add = sub.add_parser("add")
    p_add.add_argument("--title",    required=True)
    p_add.add_argument("--date",     required=True, help="YYYY-MM-DD")
    p_add.add_argument("--start",    required=True, help="HH:MM")
    p_add.add_argument("--end",      default=None,  help="HH:MM (default: start + 1 hour)")
    p_add.add_argument("--calendar", default="Home")
    p_add.add_argument("--location", default="")
    p_add.add_argument("--notes",    default="")
    p_add.add_argument("--alarm",    type=int, default=0, help="minutes before event")

    p_upd = sub.add_parser("update")
    p_upd.add_argument("--title",        required=True, help="current event title")
    p_upd.add_argument("--date",         required=True, help="current event date YYYY-MM-DD")
    p_upd.add_argument("--start",        required=True, help="current event start HH:MM")
    p_upd.add_argument("--calendar",     default="Home")
    p_upd.add_argument("--new-title")
    p_upd.add_argument("--new-date",     help="YYYY-MM-DD")
    p_upd.add_argument("--new-start",    help="HH:MM")
    p_upd.add_argument("--new-end",      help="HH:MM")
    p_upd.add_argument("--new-location", default=None)
    p_upd.add_argument("--new-notes",    default=None)

    p_del = sub.add_parser("delete")
    p_del.add_argument("--title",    required=True)
    p_del.add_argument("--date",     required=True)
    p_del.add_argument("--start",    required=True)
    p_del.add_argument("--calendar", default="Home")

    args = parser.parse_args()
    if args.cmd == "list":
        cmd_list(args)
    elif args.cmd == "add":
        cmd_add(args)
    elif args.cmd == "update":
        cmd_update(args)
    elif args.cmd == "delete":
        cmd_delete(args)
    else:
        parser.print_help()
        sys.exit(1)


if __name__ == "__main__":
    main()
