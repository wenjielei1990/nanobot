#!/usr/bin/env python3
"""Baby activity report generator — produces a self-contained HTML report.

Usage:
  baby_report.py [--range 24h|7d|30d]
"""

import argparse
import json
from datetime import date, timedelta
from datetime import datetime
from pathlib import Path

WORKSPACE = Path.home() / ".nanobot" / "workspace" / "baby-activity-tracker"
SCRIPTS_DIR = Path(__file__).parent
TEMPLATE = SCRIPTS_DIR / "report_template.html"
REPORTS_DIR = WORKSPACE / "reports"
OUTPUT = REPORTS_DIR / "report.html"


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


def load_data(days: int = 30) -> list[dict]:
    records = []
    today = date.today()
    for i in range(days):
        d = today - timedelta(days=i)
        records.extend(read_jsonl(WORKSPACE / f"{d.isoformat()}.jsonl"))
    records.sort(key=lambda r: r.get("timestamp", ""))
    return records


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--range", default="24h", choices=["24h", "7d", "30d"])
    args = parser.parse_args()

    WORKSPACE.mkdir(parents=True, exist_ok=True)
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)

    records = load_data(days=30)
    data_json = json.dumps(records, ensure_ascii=False)
    # Prevent </script> in data from breaking the HTML
    data_json = data_json.replace("</script>", "<\\/script>")

    generated_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    template = TEMPLATE.read_text(encoding="utf-8")
    html = (
        template
        .replace("__INITIAL_RANGE__", args.range)
        .replace("__DATA_JSON__", data_json)
        .replace("__GENERATED_AT__", generated_at)
    )

    OUTPUT.write_text(html, encoding="utf-8")
    print(str(OUTPUT))


if __name__ == "__main__":
    main()
