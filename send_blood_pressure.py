"""
Send blood pressure readings to Garmin Connect — the one script here that writes to Garmin.

  uv run send_blood_pressure.py FILE           # preview: what would be added; sends nothing
  uv run send_blood_pressure.py FILE --send    # add the new ones, then check that they arrived
  add --json for machine-readable output on stdout

FILE is a CSV with the columns date, time, systolic, diastolic and pulse (others are ignored);
dates are YYYY-MM-DD and times HH:MM:SS on this computer's clock. A reading already in Garmin is
left out, also when it was typed in by hand. A reading outside the limits Garmin accepts is listed
but never sent; if a line can't be read at all, nothing is sent.
"""
import json
import sys
from collections import Counter
from datetime import datetime, timedelta

import garmin_export as ge

NOTE = "Omron"                          # tells sent readings from typed ones: Garmin calls both MANUAL
SAME_READING = timedelta(hours=2)       # a typed reading may carry a rounded or later time
OLDEST = timedelta(days=90)
LIMITS = frozendict(systolic=(70, 260), diastolic=(40, 150), pulse=(20, 250))    # what Garmin takes
USAGE = __doc__.strip()


def read_readings(p, now):
    """The file's readings, oldest first. Raises ValueError naming the first line that looks wrong."""
    readings = []
    for n, row in enumerate(ge.read_csv_list(p), start=2):
        try:
            readings.append(parse_reading(row, now))
        except (KeyError, TypeError, ValueError) as e:
            raise ValueError(f"line {n} of {p}: {e}") from None
    return sorted(readings, key=lambda r: r["when"])


def parse_reading(row, now):
    reading = {"when": datetime.fromisoformat(f"{row['date']} {row['time']}")}
    if not now - OLDEST <= reading["when"] <= now + timedelta(minutes=5):
        raise ValueError(f"{reading['when']} is in the future or more than {OLDEST.days} days ago")
    for name, (low, high) in LIMITS.items():
        reading[name] = int(row[name])
        if not low <= reading[name] <= high:
            reading["status"] = f"{name} is outside Garmin's {low}-{high}"
    if reading["diastolic"] >= reading["systolic"]:
        raise ValueError("diastolic is not below systolic")
    return reading


def in_garmin(g, readings):
    """Garmin's readings for the days around these, as (time, systolic, diastolic)."""
    days = [r["when"] for r in readings]
    answer = g.get_blood_pressure((min(days) - SAME_READING).date().isoformat(),
                                  (max(days) + SAME_READING).date().isoformat()) or {}
    rows = map(ge.bp_row, ge._by_day(answer, "measurementSummaries", "measurements"))
    return [(datetime.fromisoformat(f"{r['date']} {r['time']}"), r["systolic"], r["diastolic"]) for r in rows]


def mark(readings, known, found, missing):
    """Sets each reading's status to `found` or `missing`. The pulse isn't compared, as it is the
    likeliest typing slip, and each of Garmin's readings accounts for one of ours at most."""
    left = list(known)
    for r in readings:
        same = [k for k in left if k[1:] == (r["systolic"], r["diastolic"])
                and abs(k[0] - r["when"]) <= SAME_READING]
        if same:
            left.remove(min(same, key=lambda k: abs(k[0] - r["when"])))
        r["status"] = found if same else missing


def send(g, new):
    """Adds the readings and asks Garmin which arrived. Never tries one twice: a failed answer may
    still have been saved, and a second try would then double it."""
    already = in_garmin(g, new)
    for r in new:
        r["status"] = "not sent"
    for r in new:
        try:
            g.set_blood_pressure(r["systolic"], r["diastolic"], r["pulse"],
                                 timestamp=r["when"].astimezone().isoformat(), notes=NOTE)
        except Exception as e:
            ge.log(f"stopped sending: {e}", icon="✗")
            break
    try:
        now_there = in_garmin(g, new)
    except Exception as e:
        ge.log(f"couldn't check what arrived: {e}", icon="✗")
        for r in new:
            r["status"] = "unknown"
        return
    mark(new, list((Counter(now_there) - Counter(already)).elements()), "sent", "not sent")


def show(readings, as_json):
    rows = [{"date": f"{r['when']:%Y-%m-%d}", "time": f"{r['when']:%H:%M:%S}",
             **{name: r[name] for name in LIMITS}, "status": r["status"]} for r in readings]
    if as_json:
        print(json.dumps(rows))
        return
    for r in rows:
        print(f"{r['date']} {r['time'][:5]}  {r['systolic']}/{r['diastolic']}  pulse {r['pulse']}  {r['status']}")


def parse_args(argv):
    """(file, send, as_json); exits with the usage text when something is off."""
    options = {a for a in argv if a.startswith("-")}
    files = [a for a in argv if not a.startswith("-")]
    if len(files) != 1 or options - {"--send", "--json"}:
        sys.exit(USAGE)
    return files[0], "--send" in options, "--json" in options


def load(p):
    try:
        readings = read_readings(p, datetime.now())
    except ValueError as e:
        sys.exit(f"Nothing sent: {e}")
    return readings or sys.exit(f"Nothing sent: no readings in {p}")


def main(argv):
    p, sending, as_json = parse_args(argv)
    readings = load(p)
    g = ge.login()
    mark([r for r in readings if "status" not in r], in_garmin(g, readings), "in Garmin", "new")
    new = [r for r in readings if r["status"] == "new"]
    if sending and new:
        send(g, new)
    show(readings, as_json)
    if any(r["status"] in ("not sent", "unknown") for r in readings):
        sys.exit(1)


if __name__ == "__main__":
    main(sys.argv[1:])
