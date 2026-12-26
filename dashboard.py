"""
Build the private dashboard: one self-contained page, data/dashboard.html, from the exported
CSVs and data/papers.json. No server, no network: the page's security policy blocks it from
loading or sending anything, so your readings stay in the file.

  uv run dashboard.py          # rebuild the page from what is already in data/
  uv run dashboard.py open     # rebuild it and open it in the browser
"""
import json
import math
import os
import subprocess
import sys
from datetime import datetime

import garmin_export as ge

TEMPLATE = os.path.join(ge.SCRIPT_DIR, "dashboard_template.html")
DASHBOARD = ge.path("dashboard.html")
PLACEHOLDER = "__DASHBOARD_DATA__"
# every CSV the exporter writes; the page's data browser lists them in this order
TABLES = ("daily_metrics", "body_weight", "blood_pressure", "swim_summary", "swim_lengths",
          "cycle_summary", "cycle_laps", "run_summary", "run_laps", "walk_summary", "walk_laps",
          "personal_records", "race_predictions")
TEXT_COLS = frozenset(("activity_id", "activity_name", "notes", "label", "value_pretty"))


def cell(col, value):
    """A CSV cell as JSON: a number where it is one, null where blank."""
    if value in ("", None):
        return None
    if col in TEXT_COLS:
        return value
    try:
        n = float(value)
    except ValueError:
        return value
    if not math.isfinite(n):
        return None
    return int(n) if n.is_integer() else n


def table(name):
    """One CSV as column names plus row arrays (a third the size of row objects)."""
    rows = ge.read_csv_list(ge.path(f"{name}.csv"))
    cols = list(rows[0]) if rows else []
    return {"cols": cols, "rows": [[cell(c, r[c]) for c in cols] for r in rows]}


def last_synced():
    """When the daily domain last finished, or None before the first export."""
    return ge.load_state(ge.path("daily_export_state.json"), {}).get("generated_at")


def payload(notices=()):
    return {"built_at": datetime.now().isoformat(timespec="seconds"), "synced_at": last_synced(),
            "notices": list(notices), "tables": {t: table(t) for t in TABLES},
            "paper_days": ge.load_state(ge.path("papers.json"), {"days": []})["days"]}


def build(notices=()):
    """Write the page and return its path. `<` is escaped so no text in the data (an activity
    name, a note, a paper title) can close the script block it is embedded in."""
    with open(TEMPLATE, encoding="utf-8") as f:
        page = f.read()
    data = json.dumps(payload(notices), ensure_ascii=False, separators=(",", ":"))
    with ge.atomic_write(DASHBOARD, encoding="utf-8") as f:
        f.write(page.replace(PLACEHOLDER, data.replace("<", "\\u003c")))
    os.chmod(DASHBOARD, 0o600)
    return DASHBOARD


def show(p):
    subprocess.run(["open", p], check=False)


if __name__ == "__main__":
    built = build()
    print(f"Dashboard: {built}")
    if sys.argv[1:] == ["open"]:
        show(built)
