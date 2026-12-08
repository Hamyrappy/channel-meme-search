"""Run ``python -m cms nightly`` once a day at ``CMS_NIGHTLY_AT`` (local time, default 03:10).

A tiny scheduler for the docker compose ``nightly`` service, where there is no cron.
The time is wall-clock time in the container's time zone (``TZ``). The loop sleeps
in short steps and re-reads the clock, so daylight saving changes and a suspended
host do not shift the schedule. A failed night is logged and the loop goes on; the
next night retries whatever was left (see ``cms.nightly``).

Run from the instance directory (CMS_HOME): ``python -m cms.schedule``.
"""
import datetime
import subprocess
import sys
import time

from cms import config

DEFAULT_AT = "03:10"
STEP = 60              # seconds between clock checks while waiting


def log(*parts):
    print(time.strftime("%Y-%m-%d %H:%M:%S"), *parts, flush=True)


def parse_at(value: str) -> datetime.time:
    """«HH:MM» (24-hour) -> time; ValueError for anything else."""
    hours, sep, minutes = (value or "").strip().partition(":")
    if not sep or not hours.isdigit() or not minutes.isdigit() or len(minutes) != 2:
        raise ValueError(f"CMS_NIGHTLY_AT must look like 03:10, got {value!r}")
    return datetime.time(int(hours), int(minutes))


def next_run(now: datetime.datetime, at: datetime.time) -> datetime.datetime:
    """The first moment at ``at`` strictly after ``now`` (today or tomorrow)."""
    today = datetime.datetime.combine(now.date(), at)
    return today if today > now else today + datetime.timedelta(days=1)


def wait_until(moment: datetime.datetime, step: float = STEP) -> None:
    while True:
        left = (moment - datetime.datetime.now()).total_seconds()
        if left <= 0:
            return
        time.sleep(min(step, left))


def run_nightly() -> int:
    return subprocess.run([sys.executable, "-m", "cms", "nightly"], cwd=config.ROOT).returncode


def main() -> int:
    try:
        at = parse_at(config.setting("NIGHTLY_AT", DEFAULT_AT))
    except ValueError as error:
        log(error)
        return 78
    while True:
        moment = next_run(datetime.datetime.now(), at)
        log("next nightly run:", moment.strftime("%Y-%m-%d %H:%M"))
        wait_until(moment)
        log("nightly started")
        code = run_nightly()
        log("nightly finished with exit code", code)


if __name__ == "__main__":
    sys.exit(main())
