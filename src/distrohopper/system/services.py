"""systemd units, read in one call instead of one per unit."""

from __future__ import annotations

from distrohopper.core.runner import Runner


def unit_files(runner: Runner, user: bool = False) -> dict[str, str]:
    """{unit: state} for every installed unit file ("enabled", "disabled", "static"...)."""
    if not runner.which("systemctl"):
        return {}
    args = ["systemctl"] + (["--user"] if user else []) + ["list-unit-files", "--no-legend", "--no-pager"]
    res = runner.query(args, timeout=60)
    out: dict[str, str] = {}
    for line in res.lines():
        parts = line.split()
        if len(parts) >= 2:
            out[parts[0]] = parts[1]
    return out


def enabled(
    runner: Runner, user: bool = False, types: tuple[str, ...] = ("service", "socket", "timer", "path")
) -> list[str]:
    return sorted(
        u for u, state in unit_files(runner, user).items() if state == "enabled" and u.rsplit(".", 1)[-1] in types
    )
