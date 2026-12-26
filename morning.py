"""
Morning routine: sync Garmin, find today's papers, rebuild the dashboard, open it.

  uv run morning.py                    # do it now
  uv run morning.py schedule 09:30     # do it every day at 09:30 (macOS launchd)
  uv run morning.py unschedule         # stop the daily run

A Mac asleep at that time runs it on waking. Everything runs on this computer.
"""
import os
import plistlib
import re
import shutil
import subprocess
import sys
import time

import dashboard
import garmin_export as ge
import papers

LABEL = "local.garmin-dashboard"
PLIST = os.path.expanduser(f"~/Library/LaunchAgents/{LABEL}.plist")
LOG = ge.path("morning.log")
SYNC_TRIES, SYNC_WAIT = 3, 60       # after waking, the network can take a minute to return


def sync():
    """Run the normal incremental export; True once it succeeds."""
    cmd = [sys.executable, os.path.join(ge.SCRIPT_DIR, "garmin_export.py"), "all", "update", "-q"]
    for attempt in range(SYNC_TRIES):
        if attempt:
            time.sleep(SYNC_WAIT)
        if subprocess.run(cmd, check=False).returncode == 0:
            return True
    return False


def run():
    """Every step is independent: a failed one becomes a notice on the page. Returns success."""
    notices = []
    if not sync():
        notices.append("Garmin did not sync fully this time, so some figures may be older. "
                       "Run the morning routine again to retry.")
    try:
        papers.refresh()
    except (OSError, ValueError) as e:
        ge.log(f"papers: search failed ({e}) — kept the earlier picks", icon="!")
        notices.append("Today's paper search failed, so the latest earlier picks are shown.")
    dashboard.show(dashboard.build(notices))
    return not notices


def plist(hour, minute):
    """The launchd job. `uv run` keeps the libraries at the versions pinned in uv.lock."""
    return {"Label": LABEL, "WorkingDirectory": ge.SCRIPT_DIR,
            "ProgramArguments": [shutil.which("uv") or "uv", "run", "morning.py"],
            "StartCalendarInterval": {"Hour": hour, "Minute": minute},
            "StandardOutPath": LOG, "StandardErrorPath": LOG}


def launchctl(*args):
    return subprocess.run(["launchctl", *args], check=False, capture_output=True, text=True)


def unschedule():
    launchctl("bootout", f"gui/{os.getuid()}/{LABEL}")
    if os.path.exists(PLIST):
        os.remove(PLIST)


def schedule(at):
    m = re.fullmatch(r"([01]?\d|2[0-3]):([0-5]\d)", at)
    if not m:
        sys.exit(f"Not a time: {at} (use HH:MM, e.g. 09:30)")
    unschedule()
    os.makedirs(os.path.dirname(PLIST), exist_ok=True)
    with open(PLIST, "wb") as f:
        plistlib.dump(plist(int(m[1]), int(m[2])), f)
    done = launchctl("bootstrap", f"gui/{os.getuid()}", PLIST)
    if done.returncode:
        sys.exit(f"macOS did not accept the schedule: {done.stderr.strip()}")
    print(f"Scheduled every day at {at}. Log: {LOG}")


def main(argv):
    match argv:
        case []:
            sys.exit(0 if run() else 1)
        case ["schedule", at]:
            schedule(at)
        case ["unschedule"]:
            unschedule()
            print("The daily run is off.")
        case _:
            sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
