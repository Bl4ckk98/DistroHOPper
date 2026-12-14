"""Scheduled copies: one systemd user timer per job.

``distrohopper@.service`` runs a job by id; ``distrohopper-<job>.timer``
starts it daily, weekly or monthly. Timers are persistent: a copy missed
while the computer was off runs at the next start, and only when the
destination is connected (otherwise it is postponed without error).
"""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path

from distrohopper import APP_ID
from distrohopper.core import frozen
from distrohopper.core.paths import AppPaths
from distrohopper.core.runner import Runner
from distrohopper.core.settings import Job

_ONCALENDAR = {"daily": "daily", "weekly": "weekly", "monthly": "monthly"}


def _unit_quote(value: str) -> str:
    value = value.replace("%", "%%").replace("\\", "\\\\").replace('"', '\\"')
    return '"' + value.replace("\n", "\\n").replace("\r", "\\r") + '"'


def unit_dir(paths: AppPaths) -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or str(paths.home / ".config")
    return Path(base) / "systemd/user"


def program_command() -> tuple[str, str]:
    """(ExecStart prefix, extra Environment line) to run this program from systemd."""
    if getattr(sys, "frozen", False) or "__compiled__" in globals():
        return _unit_quote(frozen.executable()), ""
    src = Path(__file__).resolve().parents[2]
    return f"{_unit_quote(sys.executable)} -m distrohopper", f"Environment={_unit_quote(f'PYTHONPATH={src}')}"


def timer_name(job: Job) -> str:
    if not re.fullmatch(r"[a-zA-Z0-9_-]+", job.id):
        raise ValueError("invalid job id")
    return f"{APP_ID}-{job.id}.timer"


def write_units(paths: AppPaths, job: Job) -> None:
    timer_name(job)
    folder = unit_dir(paths)
    folder.mkdir(parents=True, exist_ok=True)
    command, env = program_command()
    (folder / f"{APP_ID}@.service").write_text(
        "[Unit]\n"
        "Description=DistroHOPper: scheduled copy %i\n\n"
        "[Service]\n"
        "Type=oneshot\n"
        f"ExecStart={command} backup --job %i --unattended\n"
        + (f"{env}\n" if env else "")
        + "Nice=10\nIOSchedulingClass=idle\n",
        encoding="utf-8",
    )
    (folder / timer_name(job)).write_text(
        "[Unit]\n"
        f"Description=DistroHOPper: {job.name.replace(chr(10), ' ').replace(chr(13), ' ').replace('%', '%%')}\n\n"
        "[Timer]\n"
        f"OnCalendar={_ONCALENDAR.get(job.schedule, 'weekly')}\n"
        "Persistent=true\n"
        "RandomizedDelaySec=30min\n"
        f"Unit={APP_ID}@{job.id}.service\n\n"
        "[Install]\n"
        "WantedBy=timers.target\n",
        encoding="utf-8",
    )


def enable(paths: AppPaths, runner: Runner, job: Job) -> bool:
    write_units(paths, job)
    runner.run(["systemctl", "--user", "daemon-reload"])
    return runner.run(["systemctl", "--user", "enable", "--now", timer_name(job)]).ok


def disable(paths: AppPaths, runner: Runner, job: Job) -> None:
    runner.run(["systemctl", "--user", "disable", "--now", timer_name(job)])
    (unit_dir(paths) / timer_name(job)).unlink(missing_ok=True)
    runner.run(["systemctl", "--user", "daemon-reload"])


def is_enabled(runner: Runner, job: Job) -> bool:
    return runner.query(["systemctl", "--user", "is-enabled", "-q", timer_name(job)]).ok


def next_run(runner: Runner, job: Job) -> str:
    res = runner.query(["systemctl", "--user", "show", "-p", "NextElapseUSecRealtime", "--value", timer_name(job)])
    return res.out.strip()


def run_now(runner: Runner, job: Job) -> bool:
    timer_name(job)
    return runner.run(["systemctl", "--user", "start", "--no-block", f"{APP_ID}@{job.id}.service"]).ok
