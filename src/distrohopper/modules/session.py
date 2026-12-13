"""Closing what would overwrite the restored files: the Plasma panel, the wallet, open apps."""

from __future__ import annotations

import time

from distrohopper.core.i18n import _
from distrohopper.engine.context import RunContext
from distrohopper.system import flatpak


def stop_plasma(ctx: RunContext) -> None:
    """Plasma writes its layout when it quits: stopped before the restore, it cannot undo it."""
    if ctx.dry_run or not ctx.system.is_kde or ctx.state.get("plasma_stopped"):
        return
    r = ctx.runner
    if not r.query(["pgrep", "-u", str(ctx.system.uid), "-x", "plasmashell"]).ok:
        return
    ctx.events.info(_("Closing the Plasma panel while the settings are copied"))
    if r.query(["systemctl", "--user", "is-active", "-q", "plasma-plasmashell.service"]).ok:
        r.run(["systemctl", "--user", "stop", "plasma-plasmashell.service"])
    elif r.which("kquitapp6"):
        r.run(["kquitapp6", "plasmashell"])
    else:
        r.run(["pkill", "-u", str(ctx.system.uid), "-x", "plasmashell"])
    ctx.state["plasma_stopped"] = True
    ctx.events.report.reboot_recommended = True


def restart_plasma(ctx: RunContext) -> None:
    if not ctx.state.pop("plasma_stopped", False):
        return
    r = ctx.runner
    if not r.run(["systemctl", "--user", "start", "plasma-plasmashell.service"]).ok:
        if r.which("kstart"):
            r.run(["kstart", "plasmashell"])
        else:
            r.run(["setsid", "-f", "plasmashell"])
    ctx.events.info(_("Plasma panel started again"))


def stop_desktop_services(ctx: RunContext) -> None:
    """The wallet and similar services keep files open and rewrite them on exit."""
    if ctx.dry_run or ctx.state.get("services_stopped"):
        return
    r = ctx.runner
    for tool, service in (("kquitapp6", "kwalletd6"), ("kquitapp5", "kwalletd5")):
        if r.which(tool):
            r.run([tool, service])
    r.run(["pkill", "-u", str(ctx.system.uid), "-x", "xfconfd"])
    ctx.state["services_stopped"] = True
    ctx.events.report.reboot_recommended = True


def close_flatpak_apps(ctx: RunContext, app_ids: list[str]) -> None:
    open_apps = flatpak.running(ctx.runner) & set(app_ids)
    for app in sorted(open_apps):
        ctx.runner.run(["flatpak", "kill", app])
    if open_apps:
        ctx.events.info(
            _("Closed the apps whose data is being restored: {apps}").format(apps=", ".join(sorted(open_apps)))
        )


def close_steam(ctx: RunContext) -> None:
    r = ctx.runner
    if not r.query(["pgrep", "-u", str(ctx.system.uid), "-x", "steam"]).ok:
        return
    ctx.events.info(_("Closing Steam"))
    r.run(["steam", "-shutdown"])
    for _i in range(30):
        if not r.query(["pgrep", "-u", str(ctx.system.uid), "-x", "steam"]).ok:
            return
        time.sleep(1)
