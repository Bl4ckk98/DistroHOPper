"""System settings: data disks, groups, login shell, services, files in /etc, name, time zone, language."""

from __future__ import annotations

import grp
import json
import os
import re
import shlex
from pathlib import Path
from typing import Any

from distrohopper.core.i18n import _
from distrohopper.core.model import PATH, Default, Group, Item, Section
from distrohopper.core.runner import read_text
from distrohopper.engine.context import RunContext
from distrohopper.modules import fit
from distrohopper.modules.base import Module
from distrohopper.modules.lists import _settings
from distrohopper.storage.base import CopyReader
from distrohopper.system import services


def _json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _group_exists(name: str) -> bool:
    try:
        grp.getgrnam(name)
        return True
    except KeyError:
        return any(line.startswith(f"{name}:") for line in read_text("/usr/lib/group").splitlines())


def _device_present(spec: str) -> int:
    """1 present, 0 absent, 2 network share."""
    for prefix, folder in (
        ("UUID=", "by-uuid"),
        ("LABEL=", "by-label"),
        ("PARTUUID=", "by-partuuid"),
        ("PARTLABEL=", "by-partlabel"),
    ):
        if spec.startswith(prefix):
            return int(Path(f"/dev/disk/{folder}/{spec[len(prefix) :]}").exists())
    if spec.startswith("/dev/"):
        return int(Path(spec).exists())
    return 2


def kernel_args_hint(ctx: RunContext, args: list[str]) -> str:
    """How to add kernel parameters on this system."""
    if ctx.system.package_manager == "rpm-ostree":
        cmd = "sudo rpm-ostree kargs " + " ".join(shlex.quote(f"--append={a}") for a in args)
    elif ctx.runner.which("grubby"):
        cmd = "sudo grubby --update-kernel=ALL " + shlex.quote("--args=" + " ".join(args))
    else:
        return _("Add them in the boot loader settings if you still need them.")
    return _("Add the ones you still need with this command, then restart: {cmd}").format(cmd=cmd)


def old_home_paths(copy: CopyReader, home: str) -> list[str]:
    src = copy.manifest.get("source") or {}
    out = []
    for p in (src.get("home_real"), src.get("home")):
        if p and p != home and p != os.path.realpath(home) and p not in out:
            out.append(p)
    return sorted(out, key=len, reverse=True)


class SystemModule(Module):
    id = "system"
    group = Group.SYSTEM
    restore_order = 130

    def title(self) -> str:
        return _("System settings")

    def description(self) -> str:
        return _(
            "Data disks, permissions (groups), the terminal shell, services that start by themselves, your files in /etc, "
            "computer name, time zone and language."
        )

    def restore_inventory(self, ctx: RunContext, copy: CopyReader) -> Section | None:
        lists = ctx.lists
        section = self.section()
        src = copy.manifest.get("source") or {}

        for old in old_home_paths(copy, ctx.system.home):
            if not os.path.lexists(old):
                section.add(
                    Item(
                        f"link:{old}",
                        _("Find your files at their old address too ({path})").format(path=old),
                        None,
                        Default.ON,
                        _(
                            "On the old computer your files were in this folder, here they are in your new home: programs that remember the old address keep finding them."
                        ),
                    )
                )

        mounted = {
            line.split()[1]
            for line in read_text("/etc/fstab").splitlines()
            if line.strip() and not line.lstrip().startswith("#") and len(line.split()) > 1
        }
        for line in read_text(lists / "fstab-data.txt").splitlines():
            f = line.split()
            if len(f) < 4 or f[1] in mounted:
                continue
            state = _device_present(f[0])
            if state == 1:
                section.add(
                    Item(
                        f"fstab:{f[1]}",
                        _("Make the data disk available at {path} at every start").format(path=f[1]),
                        None,
                        Default.ON,
                        _(
                            "{line}: the same path as before, so game libraries and links keep working. 'nofail' is added."
                        ).format(line=line),
                    )
                )
            elif state == 0:
                section.add(
                    Item(
                        f"fstabinfo:{f[1]}",
                        _("Disk {path}: not connected").format(path=f[1]),
                        None,
                        Default.INFO,
                        _("When you connect it, mount it again at {path} ({spec}).").format(path=f[1], spec=f[0]),
                    )
                )
            else:
                section.add(
                    Item(
                        f"fstabinfo:{f[1]}",
                        _("Network share {path}").format(path=f[1]),
                        None,
                        Default.INFO,
                        _("{spec}: set it up again by hand, credentials are not copied.").format(spec=f[0]),
                    )
                )

        mine = set(ctx.runner.query(["id", "-nG"]).out.split())
        missing = [
            g for g in _json(lists / "groups.json", []) if g != ctx.system.user and g not in mine and _group_exists(g)
        ]
        if missing:
            section.add(
                Item(
                    "groups",
                    _("Add me to the groups: {groups}").format(groups=", ".join(missing)),
                    None,
                    Default.ON,
                    _("Groups you were in on the old system (for Docker, libvirt or devices, for example)."),
                )
            )

        old_shell, here_shell = Path(src.get("login_shell", "")).name, Path(ctx.system.login_shell).name
        if old_shell and old_shell != here_shell:
            # From bash to fish the Terminal section brings your settings over: staying on fish is the default.
            to_fish = old_shell == "bash" and here_shell == "fish"
            section.add(
                Item(
                    "shell",
                    _("Keep using {old} in the terminal (here it is {new})").format(old=old_shell, new=here_shell),
                    None,
                    Default.OFF if to_fish else Default.ON,
                    _(
                        "Left unticked, the terminal stays {new}: the Terminal section writes your {old} "
                        "settings for it."
                    ).format(old=old_shell, new=here_shell)
                    if to_fish
                    else _("Your terminal settings are written for {old}.").format(old=old_shell),
                )
            )

        skip = ctx.kb.regex("service_skip")
        units = services.unit_files(ctx.runner)
        for unit in _json(lists / "services.json", {}).get("system") or []:
            if skip.match(unit) or unit not in units or units[unit] == "enabled":
                continue
            section.add(
                Item(
                    f"service:{unit}",
                    _("Turn on the service {unit}").format(unit=unit),
                    None,
                    Default.ON,
                    _("It was on in the old system."),
                )
            )
        user_units = _json(lists / "services.json", {}).get("user") or []
        if user_units:
            section.add(
                Item(
                    "userservices",
                    _("Turn on your user services again ({n})").format(n=len(user_units)),
                    None,
                    Default.ON,
                    ", ".join(user_units[:12]),
                )
            )

        safe = tuple(ctx.kb.system("etc_safe_prefixes") or [])
        system_info = copy.categories().get("network") or {}
        protected = set(system_info.get("etc_files") or [])
        for entry in _json(lists / "etc.json", []):
            path = entry["path"]
            copied = lists / "etc" / path.lstrip("/")
            if not copied.is_file():
                if path in protected:
                    section.add(
                        Item(
                            f"etcsecure:{path}",
                            _("{path} (protected file)").format(path=path),
                            None,
                            Default.OFF,
                            _("Readable only by the administrator: saved with the system data."),
                            {PATH: path},
                        )
                    )
                else:
                    section.add(
                        Item(
                            f"etcinfo:{path}",
                            _("{path}: not saved").format(path=path),
                            None,
                            Default.INFO,
                            _(
                                "Readable only by the administrator: save the network and system data section too to include it."
                            ),
                            {PATH: path},
                        )
                    )
                continue
            here = Path(path)
            if here.is_file() and here.read_bytes() == copied.read_bytes():
                continue
            what = _("replaces the one of this system") if here.exists() else _("new file")
            section.add(
                Item(
                    f"etc:{path}",
                    f"{path} ({what})",
                    None,
                    Default.ON if path.startswith(safe) else Default.OFF,
                    _("Personal file on the old system."),
                    {PATH: path},
                )
            )

        hosts = self._personal_lines(lists / "hosts.txt", Path("/etc/hosts"), skip_localhost=True)
        if hosts:
            section.add(
                Item(
                    "hosts",
                    _("Personal lines of /etc/hosts ({n})").format(n=len(hosts)),
                    None,
                    Default.ON,
                    "; ".join(hosts),
                )
            )
        env_lines, env_left_out = self._environment_lines(ctx)
        if env_lines:
            note = "; ".join(env_lines)
            if env_left_out:
                note += "\n" + _("Left out, their program is not on this system: {lines}").format(
                    lines="; ".join(env_left_out)
                )
            section.add(
                Item(
                    "environment",
                    _("Variables of /etc/environment ({n})").format(n=len(env_lines)),
                    None,
                    Default.ON,
                    note,
                )
            )

        old = _json(lists / "settings.json", {})
        now = _settings(ctx)
        if old.get("hostname") and old["hostname"] != now.get("hostname"):
            section.add(
                Item(
                    f"hostname:{old['hostname']}",
                    _("Computer name: {old} (here it is {new})").format(old=old["hostname"], new=now.get("hostname")),
                    None,
                    Default.ON,
                    _("Useful for KDE Connect, Syncthing and whoever connects to this computer."),
                )
            )
        if old.get("timezone") and old["timezone"] != now.get("timezone"):
            section.add(
                Item(
                    f"timezone:{old['timezone']}",
                    _("Time zone: {old} (here it is {new})").format(
                        old=old["timezone"], new=now.get("timezone") or "?"
                    ),
                    None,
                )
            )
        if old.get("local_rtc") == "yes" and now.get("local_rtc") != "yes":
            section.add(
                Item(
                    "rtc",
                    _("Hardware clock in local time (dual boot with Windows)"),
                    None,
                    Default.ON,
                    _("As on the old system: Windows keeps showing the right time."),
                )
            )
        if old.get("locale") and old["locale"] != now.get("locale"):
            norm = old["locale"].lower().replace("utf-8", "utf8")
            if norm in ctx.runner.query(["locale", "-a"]).out.lower().split():
                section.add(
                    Item(
                        f"locale:{old['locale']}",
                        _("System language: {old} (here it is {new})").format(
                            old=old["locale"], new=now.get("locale") or "?"
                        ),
                        None,
                    )
                )
            else:
                section.add(
                    Item(
                        f"localeinfo:{old['locale']}",
                        _("Language {lang}: not installed here").format(lang=old["locale"]),
                        None,
                        Default.INFO,
                        _("Install it from the language settings of the distribution."),
                    )
                )
        if old.get("keymap") and old["keymap"] not in ("(unset)", "n/a") and old["keymap"] != now.get("keymap"):
            section.add(
                Item(
                    f"keymap:{old['keymap']}",
                    _("Console keyboard: {old} (here it is {new})").format(
                        old=old["keymap"], new=now.get("keymap") or "?"
                    ),
                    None,
                )
            )

        layout = old.get("x11_layout", "")
        if layout and layout not in ("(unset)", "n/a"):
            wanted = [old.get(k, "") for k in ("x11_layout", "x11_model", "x11_variant", "x11_options")]
            current = [now.get(k, "") for k in ("x11_layout", "x11_model", "x11_variant", "x11_options")]
            if [w if w not in ("(unset)", "n/a") else "" for w in wanted] != [
                c if c not in ("(unset)", "n/a") else "" for c in current
            ]:
                shown = layout + (
                    f" ({old['x11_variant']})" if old.get("x11_variant") not in ("", "(unset)", "n/a", None) else ""
                )
                section.add(
                    Item(
                        "x11keymap",
                        _("Keyboard layout of the desktop and of the login screen: {old} (here it is {new})").format(
                            old=shown, new=now.get("x11_layout") or "?"
                        ),
                        None,
                        Default.ON,
                        _(
                            "Your desktop may also keep its own layouts (KDE and GNOME do): they come back with the settings."
                        ),
                    )
                )
        desktop = _json(lists / "desktop.json", {})
        if desktop.get("avatar") and (lists / desktop["avatar"]).is_file():
            section.add(
                Item(
                    "avatar",
                    _("Your picture on the login screen"),
                    None,
                    Default.ON,
                    _("The same picture as on the old system, shown by the login screen and the user menu."),
                )
            )

        boxes = _json(lists / "distrobox.json", [])
        if (boxes or ctx.runner.which("podman")) and not any(
            line.startswith(f"{ctx.system.user}:") for line in read_text("/etc/subuid").splitlines()
        ):
            section.add(
                Item(
                    "subids",
                    _("User ranges for rootless containers"),
                    None,
                    Default.ON,
                    _("podman and distrobox need them."),
                )
            )

        crontab = read_text(lists / "crontab.txt")
        if crontab.strip():
            section.add(
                Item("crontab", _("Scheduled tasks (crontab)"), None, Default.ON, crontab[:200].replace("\n", "; "))
            )

        kskip = ctx.kb.regex("kernel_args_skip")
        here_args = set(read_text("/proc/cmdline").split())
        args = [a for a in read_text(lists / "cmdline.txt").split() if not kskip.match(a) and a not in here_args]
        if args:
            section.add(
                Item(
                    "kargsinfo",
                    _("Kernel parameters you had: {args}").format(args=" ".join(args)),
                    None,
                    Default.INFO,
                    kernel_args_hint(ctx, args),
                )
            )
        firewall = read_text(lists / "firewall.txt")
        if firewall:
            ports = "; ".join(line.strip() for line in firewall.splitlines() if re.match(r"\s*(services|ports):", line))
            section.add(
                Item("firewallinfo", _("Ports open in the firewall of the old system"), None, Default.INFO, ports)
            )
        vms = _json(lists / "vms.json", [])
        if vms:
            section.add(
                Item(
                    "vminfo",
                    _("System virtual machines: {names}").format(names=", ".join(vms)),
                    None,
                    Default.INFO,
                    _(
                        "They live in /var/lib/libvirt and are not copied: export them with virsh dumpxml and copy the disk images by hand."
                    ),
                )
            )
        if (lists / "nix.txt").is_file():
            section.add(
                Item(
                    "nixinfo",
                    _("You used Nix"),
                    None,
                    Default.INFO,
                    _("Install Nix again and rebuild the profile (or home-manager) from your configuration."),
                )
            )
        old_system = _json(lists / "system.json", {})
        if old_system.get("nvidia") and ctx.system.nvidia and not Path("/sys/module/nvidia").exists():
            hint = {
                "arch": _("Install the NVIDIA driver of the distribution (on CachyOS with CachyOS Hello or chwd)."),
                "fedora": _("Install akmod-nvidia from RPM Fusion."),
                "debian": _("Install the driver with ubuntu-drivers or the nvidia-driver package."),
            }.get(ctx.system.family, _("Install the NVIDIA driver of the distribution."))
            section.add(Item("nvidiainfo", _("NVIDIA driver not active"), None, Default.INFO, hint))
        return section if section.items else None

    def _environment_lines(self, ctx: RunContext) -> tuple[list[str], list[str]]:
        """(lines to add, lines left out) of /etc/environment: EDITOR=/usr/bin/msedit is left out without msedit."""
        here = fit.Here(ctx.home, ctx.runner.env)
        lines = self._personal_lines(ctx.lists / "environment.txt", Path("/etc/environment"))
        left_out = [line for line in lines if fit.missing_program(line, here)[0]]
        return [line for line in lines if line not in left_out], left_out

    @staticmethod
    def _personal_lines(saved: Path, here: Path, skip_localhost: bool = False) -> list[str]:
        current = {line.strip() for line in read_text(here).splitlines()}
        out = []
        for line in read_text(saved).splitlines():
            s = line.strip()
            if not s or s.startswith("#") or s in current:
                continue
            if skip_localhost and ("localhost" in s or "ip6-" in s):
                continue
            out.append(s)
        return out

    def restore_run(self, ctx: RunContext, items: list[str], copy: CopyReader) -> None:
        lists = ctx.lists
        settings: dict[str, Any] = {}
        for item in items:
            ctx.events.check_cancel()
            kind, _sep, value = item.partition(":")
            if kind == "link":
                if (
                    ctx.admin(
                        "home.link", _("The old address {old} leads to your new home").format(old=value), old=value
                    )
                    is not None
                ):
                    ctx.events.ok(_("The old address {old} now leads to {new}").format(old=value, new=ctx.system.home))
            elif kind == "fstab":
                line = next(
                    (
                        x
                        for x in read_text(lists / "fstab-data.txt").splitlines()
                        if len(x.split()) > 1 and x.split()[1] == value
                    ),
                    "",
                )
                res = ctx.admin("fstab.add", _("Data disk at {path}").format(path=value), lines=[line])
                if res is not None:
                    ctx.events.ok(
                        _("Data disk at {path} (the previous disk settings are kept next to the new ones)").format(
                            path=value
                        )
                    )
            elif kind == "groups":
                mine = set(ctx.runner.query(["id", "-nG"]).out.split())
                wanted = [g for g in _json(lists / "groups.json", []) if g not in mine and g != ctx.system.user]
                res = ctx.admin("user.groups", _("Groups"), groups=wanted)
                if res is not None:
                    ctx.events.ok(_("Groups: {groups}").format(groups=", ".join(res.get("groups", []))))
                    ctx.events.report.reboot_recommended = True
            elif kind == "shell":
                name = Path((copy.manifest.get("source") or {}).get("login_shell", "")).name
                full = (
                    next((s for s in read_text("/etc/shells").split() if s.endswith(f"/{name}")), "")
                    or ctx.runner.which(name)
                    or ""
                )
                if not full:
                    ctx.events.manual(
                        _("The {shell} shell is not installed: install it and set it with chsh.").format(shell=name)
                    )
                elif (
                    ctx.admin("user.shell", _("Use {shell} in the terminal").format(shell=name), shell=full) is not None
                ):
                    ctx.events.ok(_("The terminal uses {shell} from the next login").format(shell=name))
            elif kind == "service":
                res = ctx.admin("services.enable", _("Service {unit}").format(unit=value), units=[value])
                if res and res.get("enabled"):
                    ctx.events.ok(_("Service {unit} turned on").format(unit=value))
            elif kind == "userservices":
                self._user_services(ctx)
            elif kind == "etc":
                src = lists / "etc" / value.lstrip("/")
                stage = ctx.user_tmp("etc") / value.lstrip("/").replace("/", "_")
                stage.write_bytes(src.read_bytes())
                if (
                    ctx.admin("etc.install", value, path=value, source=str(stage), mode=src.stat().st_mode & 0o777)
                    is not None
                ):
                    ctx.events.ok(value)
            elif kind == "etcsecure":
                stage_dir = ctx.state.get("system_stage")
                if stage_dir is None:
                    from distrohopper.modules.secure import _extract, open_secure

                    archive = open_secure(ctx, copy, "system")
                    if archive is None:
                        ctx.events.warning(
                            _("{path}: skipped, the copy password is missing or wrong").format(path=value)
                        )
                        continue
                    stage_dir = ctx.user_tmp("system-restore")
                    _extract(archive, stage_dir)
                    ctx.state["system_stage"] = stage_dir
                src = Path(stage_dir) / value.lstrip("/")
                if (
                    src.is_file()
                    and ctx.admin("etc.install", value, path=value, source=str(src), mode=0o600) is not None
                ):
                    ctx.events.ok(value)
            elif kind == "hosts":
                lines = self._personal_lines(lists / "hosts.txt", Path("/etc/hosts"), skip_localhost=True)
                if ctx.admin("hosts.append", _("Personal lines of /etc/hosts"), lines=lines) is not None:
                    ctx.events.ok(_("Personal lines of /etc/hosts"))
            elif kind == "environment":
                lines = self._environment_lines(ctx)[0]
                if ctx.admin("environment.append", _("Variables of /etc/environment"), lines=lines) is not None:
                    ctx.events.ok(_("Variables of /etc/environment"))
            elif kind == "hostname":
                settings["hostname"] = value
            elif kind == "timezone":
                settings["timezone"] = value
            elif kind == "rtc":
                settings["local_rtc"] = True
            elif kind == "locale":
                settings["locale"] = value
            elif kind == "keymap":
                settings["keymap"] = value
            elif kind == "x11keymap":
                old = _json(lists / "settings.json", {})
                settings["x11_keymap"] = {
                    k: (old.get(f"x11_{k}", "") if old.get(f"x11_{k}", "") not in ("(unset)", "n/a") else "")
                    for k in ("layout", "model", "variant", "options")
                }
            elif kind == "avatar":
                src = lists / (_json(lists / "desktop.json", {}).get("avatar") or "avatar")
                stage = ctx.user_tmp("avatar") / "avatar"
                stage.write_bytes(src.read_bytes())
                if ctx.admin("user.avatar", _("Your picture on the login screen"), source=str(stage)) is not None:
                    ctx.events.ok(_("Your picture on the login screen"))
            elif kind == "subids":
                if ctx.admin("user.subids", _("User ranges for containers")) is not None:
                    ctx.events.ok(_("User ranges for rootless containers"))
            elif kind == "crontab":
                self._crontab(ctx, lists / "crontab.txt")
        if settings:
            res = ctx.admin("system.settings", _("Computer name, time zone and language"), **settings)
            if res is not None:
                ctx.events.ok(_("Computer name, time zone and language"))

    def _user_services(self, ctx: RunContext) -> None:
        skip = ctx.kb.regex("user_service_skip")
        units = services.unit_files(ctx.runner, user=True)
        turned, absent = [], []
        for unit in _json(ctx.lists / "services.json", {}).get("user") or []:
            if skip.match(unit) or units.get(unit) == "enabled":
                continue
            if unit not in units:
                absent.append(unit)
                continue
            if ctx.runner.run(["systemctl", "--user", "enable", unit]).ok:
                turned.append(unit)
        if turned:
            ctx.events.ok(_("User services turned on: {units}").format(units=", ".join(turned)))
        if absent:
            ctx.events.info(
                _("User services of the old system that do not exist here: {units}").format(units=", ".join(absent))
            )

    def _crontab(self, ctx: RunContext, saved: Path) -> None:
        if not ctx.runner.which("crontab"):
            ctx.events.manual(
                _(
                    "You had scheduled tasks (crontab): install cronie and restore them from lists/crontab.txt of the copy."
                )
            )
        elif ctx.runner.query(["crontab", "-l"]).out.strip():
            ctx.events.manual(_("This system already has a crontab: compare it with lists/crontab.txt of the copy."))
        elif ctx.runner.run(["crontab", str(saved)]).ok:
            ctx.events.ok(_("Scheduled tasks (crontab)"))


MODULES = [SystemModule()]
