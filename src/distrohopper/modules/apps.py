"""Programs: system packages, Flatpak apps, Homebrew, developer tools, app profiles."""

from __future__ import annotations

import json
import os
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from distrohopper.core.i18n import _, ngettext
from distrohopper.core.model import ALT, Default, Group, Item, Section
from distrohopper.engine.context import BREW_PREFIX, RunContext
from distrohopper.modules.base import Module
from distrohopper.storage.base import CopyReader
from distrohopper.system import appimage, flatpak
from distrohopper.system.packages import AUTOMATIC, aur_available, can_install, needs_reboot_after_install


def _json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


@dataclass
class _Candidate:
    """A program of the old system that could be installed here."""

    origin: str  # shown to the user: "package htop", "command fzf"...
    command: str = ""  # its command, when the tool table knows it
    old_name: str = ""  # its package name on the old system
    package: bool = False  # it was a package installed on purpose on the old system


@dataclass
class BrewOffer:
    """A program that the Homebrew section offers, alone or as the alternative of a system package."""

    formula: str  # as Homebrew knows it, with the tap when it has one
    program: str  # the item of the same program in "System programs", or "" when there is none
    origin: str
    default: Default
    reason: str  # why Homebrew is offered


def brewfile_formulas(path: Path) -> dict[str, str]:
    """{formula name: name with its tap} of the formulas in a Brewfile."""
    out: dict[str, str] = {}
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return out
    for line in lines:
        parts = line.split(None, 1)
        if len(parts) == 2 and parts[0] == "brew":
            full = parts[1].split(",")[0].strip().strip('"')
            out.setdefault(full.rsplit("/", 1)[-1], full)
    return out


_APP_DIRS = ("/usr/share/applications", "/usr/local/share/applications")


def native_app(ctx: RunContext, app_id: str) -> str:
    """Where the program of the Flatpak ``app_id`` is already installed outside Flatpak ("" if nowhere).

    KDE and GNOME apps name their menu entry after the Flatpak id (org.kde.filelight.desktop) in
    their system package too; other apps are known by their commands (the profiles table).
    """
    for folder in _APP_DIRS:
        entry = Path(folder) / f"{app_id}.desktop"
        if entry.is_file():
            return str(entry)
    for p in ctx.kb.profiles:
        if p.flatpak == app_id:
            for command in p.commands:
                path = ctx.runner.which(command)
                if path and "/flatpak/" not in os.path.realpath(path):
                    return path
    return ""


def flatpak_names(app_ids: Any) -> set[str]:
    """The last part of Flatpak ids, in lower case (org.kde.filelight: filelight), to match package names."""
    return {i.rsplit(".", 1)[-1].lower() for i in app_ids}


def _plan_has(ctx: RunContext, category: str, item: str | None = None) -> bool:
    plan = ctx.state.get("plan")
    if plan is None:
        return False
    return plan.has(category, item) if item else plan.has_category(category)


class ProgramsModule(Module):
    id = "programs"
    group = Group.APPS
    restore_order = 10

    def title(self) -> str:
        return _("System programs")

    def description(self) -> str:
        return _(
            "Programs you had installed on the old system and that this distribution offers, "
            "with their names translated for it."
        )

    def _candidates(self, ctx: RunContext, copy: CopyReader) -> dict[str, _Candidate]:
        """{package name here: where it comes from}."""
        lists = ctx.lists
        pkgs = _json(lists / "packages.json", {})
        src_family = pkgs.get("family") or (copy.manifest.get("source") or {}).get("family", "")
        here = ctx.system.family
        out: dict[str, _Candidate] = {}
        for name in pkgs.get("user_installed") or []:
            mapped = ctx.kb.map_package(src_family, here, name)
            command = ctx.kb.tool_for_package(src_family, name) or ctx.kb.tool_for_package(here, mapped)
            if command and ctx.runner.which(command):
                continue  # already here, whatever installed it (the image, Homebrew...)
            if mapped and mapped not in out:
                out[mapped] = _Candidate(_("package {name}").format(name=name), command, name, package=True)
        if pkgs.get("manager") == "pacman" and ctx.system.package_manager == "pacman":
            for name in pkgs.get("foreign") or []:
                out.setdefault(f"aur:{name}", _Candidate("AUR"))
        for command in _json(lists / "tools.json", []):
            if ctx.runner.which(command):
                continue
            mapped = ctx.kb.tool_package(command, here)
            if mapped:
                out.setdefault(mapped, _Candidate(_("command {name}").format(name=command), command))
        for svc in (copy.categories().get("network") or {}).get("vpn_types") or []:
            mapped = ctx.kb.map_package("fedora", here, f"NetworkManager-{svc}")
            out.setdefault(mapped, _Candidate(_("VPN {kind}").format(kind=svc)))
        return out

    def _brew_offer(
        self, ctx: RunContext, name: str, cand: _Candidate, brewfile: dict[str, str], here: bool
    ) -> BrewOffer | None:
        """How Homebrew could install candidate ``name`` instead, if it should be offered.

        ``here``: the system package exists in the repositories of this system and can be installed.
        """
        formula = ctx.kb.tool_brew(cand.command) if cand.command else ""
        before = next((brewfile[n] for n in (formula, name, cand.old_name) if n and n in brewfile), "")
        atomic = ctx.system.atomic
        if before:
            formula = before
        if not formula:
            return None
        if not here:
            if before:
                reason = _("Installed with Homebrew on the old system.")
            elif atomic:
                reason = _("This system does not accept new packages in its image: Homebrew installs it in your home.")
            else:
                reason = _("This distribution has no package for it: Homebrew can install it.")
            on = bool(before) or atomic or bool(ctx.runner.which("brew")) or bool(brewfile)
            return BrewOffer(formula, "", cand.origin, Default.ON if on else Default.OFF, reason)
        if before and cand.package and not atomic:
            reason = _("The old system had it twice, as a system package and with Homebrew: keep one.")
            return BrewOffer(formula, name, cand.origin, Default.OFF, reason)
        if before:
            reason = _("Installed with Homebrew on the old system.")
        elif atomic:
            reason = _("Homebrew installs it in your home and leaves the system image as it is.")
        else:
            return None
        return BrewOffer(formula, name, cand.origin, Default.ON, reason)

    def restore_inventory(self, ctx: RunContext, copy: CopyReader) -> Section | None:
        ctx.state["brew_offers"] = {}
        if not (ctx.lists / "packages.json").is_file() and not (ctx.lists / "snap.json").is_file():
            return None
        section = self.section()
        installable = can_install(ctx.system)
        candidates = self._candidates(ctx, copy)
        installed = ctx.pm.installed()
        as_flatpak = flatpak_names(a.id for a in flatpak.apps(ctx.runner)) if ctx.runner.which("flatpak") else set()
        available = ctx.pm.available()
        repo, aur, missing = [], [], []
        for name, cand in sorted(candidates.items()):
            if name.startswith("aur:"):
                if name[4:] not in installed:
                    aur.append((name[4:], cand))
                continue
            if name in installed or name.lower() in as_flatpak:
                continue  # installed here, as a package or as a Flatpak app
            if available is None or name in available:
                repo.append((name, cand))
            else:
                missing.append((name, cand))
        if missing and available is not None:
            provided = ctx.pm.provides([n for n, _c in missing])
            repo += [m for m in missing if m[0] in provided]
            missing = [m for m in missing if m[0] not in provided]
        if ctx.system.package_manager == "pacman" and ctx.system.aur_helper and installable and missing:
            found = aur_available([n for n, _c in missing]) or set()
            aur += [m for m in missing if m[0] in found]
            missing = [m for m in missing if m[0] not in found]
        if aur and ctx.system.aur_helper and installable:
            known = aur_available([n for n, _c in aur])
            if known is not None:
                missing += [a for a in aur if a[0] not in known]
                aur = [a for a in aur if a[0] in known]

        # Terminal tools that Homebrew can install: offered in the Homebrew section, as the only way
        # or as an alternative to the system package (the user ticks one of the two).
        brewfile = brewfile_formulas(ctx.lists / "Brewfile")
        offers: dict[str, BrewOffer] = {}
        offered: dict[str, BrewOffer] = {}  # package name here -> its Homebrew offer
        in_repo = {n for n, _c in repo}
        for name, cand in repo + missing:
            offer = self._brew_offer(ctx, name, cand, brewfile, installable and name in in_repo)
            if offer is not None and offer.formula not in offers:
                offers[offer.formula] = offered[name] = offer
        ctx.state["brew_offers"] = offers
        missing = [m for m in missing if m[0] not in offered]

        default = Default.ON
        atomic_note = ""
        if ctx.system.atomic:
            default = Default.OFF
            atomic_note = " " + _(
                "On an image-based system install only what you need: every package is added to the system image."
            )
        if not installable:
            locked = ctx.system.atomic and ctx.system.package_manager in AUTOMATIC
            for name, cand in repo:
                if name in offered:
                    continue  # Homebrew installs it: see that section
                note = _("From the old system: {origin}.").format(origin=cand.origin)
                if locked:
                    note += " " + _(
                        "This system does not accept new packages in its image: use Homebrew, Flatpak or a "
                        "distrobox container."
                    )
                section.add(Item(f"info:{name}", name, None, Default.INFO, note))
        else:
            for name, cand in repo:
                note = _("From the old system: {origin}.").format(origin=cand.origin) + atomic_note
                offer = offered.get(name)
                if offer is None or not offer.program:
                    section.add(Item(name, name, None, default, note))
                    continue
                section.add(
                    Item(
                        name,
                        _("{name} (or with Homebrew)").format(name=name),
                        None,
                        Default.OFF if offer.default == Default.ON else default,
                        note + " " + offer.reason,
                        {ALT: f"brew/brew:{offer.formula}", "via": _("system package")},
                    )
                )
        for name, cand in aur:
            if ctx.system.aur_helper and installable:
                section.add(
                    Item(
                        f"aur:{name}",
                        _("{name} (AUR)").format(name=name),
                        None,
                        default,
                        _("Built from the AUR with {helper}.").format(helper=ctx.system.aur_helper),
                    )
                )
            else:
                missing.append((name, cand))
        if missing:
            names = ", ".join(n for n, _c in missing[:40]) + (" …" if len(missing) > 40 else "")
            section.add(
                Item(
                    "info:missing",
                    ngettext(
                        "{n} program has no package with the same name here",
                        "{n} programs have no package with the same name here",
                        len(missing),
                    ).format(n=len(missing)),
                    None,
                    Default.INFO,
                    _("Look for an equivalent, or use Flatpak, Homebrew or a container: {names}").format(names=names),
                )
            )
        self._appimages(ctx, section, available)
        for snap in _json(ctx.lists / "snap.json", []):
            if ctx.runner.which("snap"):
                section.add(
                    Item(
                        f"snap:{snap['name']}",
                        _("{name} (Snap)").format(name=snap["name"]),
                        None,
                        Default.ON,
                        "classic" if snap.get("classic") else "",
                    )
                )
            else:
                section.add(
                    Item(
                        f"snapinfo:{snap['name']}",
                        _("{name}: it was a Snap").format(name=snap["name"]),
                        None,
                        Default.INFO,
                        _("Snap is not available here: look for the Flatpak version on Flathub."),
                    )
                )
        return section if section.items else None

    def _appimages(self, ctx: RunContext, section: Section, available: set[str] | None) -> None:
        """AppImages of the old system: they come back with their folders, but need the FUSE 2 library."""
        images = _json(ctx.lists / "appimages.json", [])
        if not images:
            return
        names = ", ".join(a.get("name", a.get("path", "")) for a in images[:12]) + (" …" if len(images) > 12 else "")
        if not appimage.has_library(appimage.FUSE2):
            candidates = ctx.kb.library_packages(appimage.FUSE2, ctx.system.family)
            package = next((c for c in candidates if available is None or c in available), "")
            if package and can_install(ctx.system):
                section.add(
                    Item(
                        f"lib:{package}",
                        _("FUSE 2 library for your AppImages ({package})").format(package=package),
                        None,
                        Default.ON,
                        _("Most AppImages do not start without it: {names}.").format(names=names),
                    )
                )
            else:
                section.add(
                    Item(
                        "info:fuse2",
                        _("Your AppImages need the FUSE 2 library"),
                        None,
                        Default.INFO,
                        _(
                            "Install the package that provides libfuse.so.2, or these AppImages will not start: {names}."
                        ).format(names=names),
                    )
                )
        section.add(
            Item(
                "info:appimages",
                ngettext(
                    "{n} AppImage comes back with your folders",
                    "{n} AppImages come back with your folders",
                    len(images),
                ).format(n=len(images)),
                None,
                Default.INFO,
                _(
                    "Each one returns with the folder that holds it; its settings come back with the settings and its "
                    "menu entry with ~/.local/share: {names}."
                ).format(names=names),
            )
        )

    def needed_tools(self, ctx: RunContext, copy: CopyReader) -> list[str]:
        """Programs the restore itself needs, depending on what was chosen."""
        need = []
        r = ctx.runner
        if copy.backend == "mirror" and not r.which("rsync") and copy.target.remote:
            need.append("rsync")
        if copy.encrypted_parts() and not r.which("gpg"):
            need.append("gpg")
        if (_plan_has(ctx, "flatpakapps") or _plan_has(ctx, "flatpak")) and not r.which("flatpak"):
            need.append("flatpak")
        if _plan_has(ctx, "containers"):
            if not r.which("distrobox"):
                need.append("distrobox")
            if not (r.which("podman") or r.which("docker")):
                need.append("podman")
        if _plan_has(ctx, "brew") and not r.which("brew"):
            need += [t for t in ("git", "curl") if not r.which(t)]
        if _plan_has(ctx, "devtools", "pipx") and not r.which("pipx"):
            need.append("pipx")
        return [ctx.kb.tool_package(t, ctx.system.family) for t in need]

    def restore_run(self, ctx: RunContext, items: list[str], copy: CopyReader) -> None:
        manager = ctx.system.package_manager
        repo = [i for i in items if ":" not in i] + [i[4:] for i in items if i.startswith("lib:")]
        repo = list(dict.fromkeys(self.needed_tools(ctx, copy) + repo))
        aur = [i[4:] for i in items if i.startswith("aur:")]
        snaps = [i[5:] for i in items if i.startswith("snap:")]
        if repo and not can_install(ctx.system):
            ctx.events.manual(
                _(
                    "This system does not accept new packages: install these programs another way "
                    "(Homebrew, Flatpak or a distrobox container): {names}"
                ).format(names=", ".join(repo))
            )
        elif repo:
            res = ctx.admin("packages.install", _("Installing programs"), manager=manager, names=repo)
            if res is not None:
                if res.get("installed"):
                    ctx.events.ok(
                        ngettext("{n} program installed", "{n} programs installed", len(res["installed"])).format(
                            n=len(res["installed"])
                        )
                    )
                for name in res.get("failed", []):
                    ctx.events.warning(_("{name}: not installed").format(name=name))
                if needs_reboot_after_install(
                    manager, {"transactional-update": ctx.runner.which("transactional-update")}
                ):
                    ctx.events.report.reboot_recommended = True
                    ctx.events.manual(_("The new programs become available after a restart."))
        snap_info = {s["name"]: s for s in _json(ctx.lists / "snap.json", [])}
        for name in snaps:
            ctx.admin(
                "snap.install",
                _("Snap {name}").format(name=name),
                name=name,
                classic=bool(snap_info.get(name, {}).get("classic")),
            )
        if aur and ctx.system.aur_helper:
            helper = ctx.system.aur_helper
            if ctx.dry_run:
                ctx.events.ok(_("From the AUR: {names}").format(names=", ".join(aur)))
            elif os.environ.get("SUDO_ASKPASS") or os.isatty(0):
                args = [helper, "-S", "--needed", "--noconfirm"]
                if os.environ.get("SUDO_ASKPASS"):
                    args += ["--sudoloop", "--sudoflags=-A"]
                if ctx.runner.run([*args, *aur]).ok:
                    ctx.events.ok(_("From the AUR: {names}").format(names=", ".join(aur)))
                else:
                    ctx.events.warning(_("AUR programs not installed: {names}").format(names=", ".join(aur)))
            else:
                ctx.events.manual(_("Install from the AUR: {cmd}").format(cmd=f"{helper} -S {' '.join(aur)}"))
        ctx.runner.forget()


class FlatpakAppsModule(Module):
    id = "flatpakapps"
    group = Group.APPS
    restore_order = 20

    def title(self) -> str:
        return _("Flatpak apps to install")

    def description(self) -> str:
        return _("Flatpak apps and extensions (themes, plugins) of the old system that are not installed here yet.")

    def restore_inventory(self, ctx: RunContext, copy: CopyReader) -> Section | None:
        data = _json(ctx.lists / "flatpak.json", {})
        if not data:
            return None
        here = flatpak.installed_refs(ctx.runner)
        installed_ids = {i for i, _inst in here}
        section = self.section()
        for app in data.get("apps") or []:
            if app["id"] in installed_ids or native_app(ctx, app["id"]):
                continue  # already here, as a Flatpak or as a system program
            label = app.get("name") or app["id"]
            if app.get("installation") == "user":
                label = _("{name} (for your user only)").format(name=label)
            section.add(
                Item(
                    app["id"],
                    label,
                    None,
                    Default.ON,
                    _("{id} from {origin}").format(id=app["id"], origin=app.get("origin", "")),
                )
            )
        for rt in data.get("runtimes") or []:
            ref_id = rt["ref"].removeprefix("runtime/").split("/")[0]
            if ref_id in installed_ids:
                continue
            section.add(
                Item(
                    f"rt:{rt['ref']}",
                    _("Flatpak add-on {id}").format(id=ref_id),
                    None,
                    Default.ON,
                    _("Installed by hand on the old system (themes, plugins, Vulkan layers)."),
                )
            )
        return section if section.items else None

    def restore_run(self, ctx: RunContext, items: list[str], copy: CopyReader) -> None:
        data = _json(ctx.lists / "flatpak.json", {})
        urls = {r["name"]: r.get("url", "") for r in data.get("remotes") or []}
        # (installation, remote, ref, name shown while it installs), one at a time: the step can take long,
        # and the window says which app is being installed and how many are left.
        todo: list[tuple[str, str, str, str]] = []
        for app in data.get("apps") or []:
            if app["id"] in items:
                todo.append(
                    (
                        app.get("installation", "system"),
                        app.get("origin", "flathub"),
                        f"{app['id']}//{app.get('branch') or 'stable'}",
                        app.get("name") or app["id"],
                    )
                )
        for rt in data.get("runtimes") or []:
            if f"rt:{rt['ref']}" in items:
                ref = rt["ref"].removeprefix("runtime/")
                todo.append((rt.get("installation", "system"), "flathub", ref, ref.split("/")[0]))
        todo.sort(key=lambda t: (t[0], t[1]))
        installed: list[str] = []
        failed: list[str] = []
        user_ready = False
        no_admin = False  # the administrator password was not given: one warning says it, for all of them
        for n, (installation, remote, ref, name) in enumerate(todo, 1):
            ctx.events.check_cancel()
            if installation == "system" and no_admin:
                continue
            ctx.events.progress(
                (n - 1) / len(todo),
                detail=_("Installing {name} ({n} of {total})").format(name=name, n=n, total=len(todo)),
            )
            if installation == "system":
                res = ctx.admin(
                    "flatpak.install",
                    _("Flatpak apps from {remote}").format(remote=remote),
                    remote=remote,
                    url=urls.get(remote, ""),
                    refs=[ref],
                )
                if res is None:
                    no_admin = True
                    continue
                ok = ref in (res.get("installed") or [])
            else:
                if not ctx.runner.which("flatpak") and not ctx.dry_run:
                    ctx.events.warning(_("Flatpak is not installed: apps for your user were not installed"))
                    break
                if not user_ready:
                    ctx.runner.run(
                        ["flatpak", "remote-add", "--user", "--if-not-exists", "flathub", flatpak.FLATHUB_URL]
                    )
                    user_ready = True
                base = ["flatpak", "install", "--user", "-y", "--noninteractive"]
                ok = (
                    ctx.runner.run([*base, remote, ref]).ok or ctx.runner.run([*base, "flathub", ref.split("//")[0]]).ok
                )
            if ok:
                installed.append(name)
            elif not ctx.dry_run:
                failed.append(name)
                ctx.events.warning(_("Flatpak app not installed: {id}").format(id=name))
        if todo:
            ctx.events.progress(1.0)
        if installed:
            ctx.events.ok(
                ngettext("{n} Flatpak app installed", "{n} Flatpak apps installed", len(installed)).format(
                    n=len(installed)
                )
            )
        self._overrides(ctx)

    def _overrides(self, ctx: RunContext) -> None:
        from distrohopper.modules.checks import rewrite_paths

        user = ctx.lists / "flatpak-overrides-user"
        if user.is_dir():
            dest = ctx.home / ".local/share/flatpak/overrides"
            stage = ctx.user_tmp("overrides-user")
            shutil.copytree(user, stage, dirs_exist_ok=True)
            rewrite_paths(ctx, [stage])
            if not ctx.dry_run:
                dest.mkdir(parents=True, exist_ok=True)
                for f in stage.iterdir():
                    if f.is_file():
                        shutil.copy2(f, dest / f.name)
            ctx.events.ok(_("Custom Flatpak permissions (your user)"))
        system = ctx.lists / "flatpak-overrides-system"
        if system.is_dir():
            stage = ctx.user_tmp("overrides-system")
            shutil.copytree(system, stage, dirs_exist_ok=True)
            rewrite_paths(ctx, [stage])
            for f in sorted(stage.iterdir()):
                if f.is_file():
                    ctx.admin(
                        "flatpak.override",
                        _("Custom Flatpak permissions for {app}").format(app=f.name),
                        app=f.name,
                        file=str(f),
                    )


class BrewModule(Module):
    id = "brew"
    group = Group.APPS
    export_order = 75
    restore_order = 100

    def title(self) -> str:
        return _("Homebrew")

    def description(self) -> str:
        return _(
            "Packages installed with Homebrew, and terminal tools that Homebrew installs better here. "
            "If Homebrew is missing, it is installed in its standard place."
        )

    def export_inventory(self, ctx: RunContext, sizes: bool) -> Section | None:
        """The packages installed on purpose with Homebrew: the copy keeps the chosen ones."""
        if not ctx.runner.which("brew"):
            return None
        section = self.section()
        for kind, args in (("brew", ["leaves", "--installed-on-request"]), ("cask", ["list", "--cask", "-1"])):
            for name in ctx.runner.query(["brew", *args], timeout=120).lines():
                name = name.strip()
                if name:
                    section.add(Item(f"{kind}:{name}", name + (" (cask)" if kind == "cask" else ""), None))
        return section if section.items else None

    def export_run(self, ctx: RunContext, items: list[str], writer: Any, manifest: dict[str, Any]) -> None:
        # The Brewfile in the lists keeps only these (see lists.keep_chosen_brew).
        from distrohopper.modules.base import record

        record(manifest, self.id, [], [{"id": i, "label": i.split(":", 1)[1]} for i in items])

    def _outside_brew(self, ctx: RunContext, formula: str) -> str:
        """Where the command of ``formula`` already is on this system, outside Homebrew ("" if nowhere)."""
        path = ctx.runner.which(ctx.kb.brew_command(formula)) or ""
        if not path or os.path.realpath(path).startswith((str(BREW_PREFIX) + "/", str(ctx.home / ".linuxbrew") + "/")):
            return ""
        return path

    def restore_inventory(self, ctx: RunContext, copy: CopyReader) -> Section | None:
        brewfile = ctx.lists / "Brewfile"
        offers: dict[str, BrewOffer] = ctx.state.get("brew_offers") or {}
        if not brewfile.is_file() and not offers:
            return None
        have = set(ctx.runner.query(["brew", "list", "-1"]).lines()) if ctx.runner.which("brew") else set()
        section = self.section()
        entries: list[tuple[str, str]] = []
        for line in brewfile.read_text(encoding="utf-8").splitlines() if brewfile.is_file() else []:
            parts = line.split(None, 1)
            if len(parts) == 2 and parts[0] in ("brew", "cask"):
                entries.append((parts[0], parts[1].split(",")[0].strip().strip('"')))
        listed = {name for kind, name in entries if kind == "brew"}
        entries += [("brew", formula) for formula in offers if formula not in listed]
        for kind, name in entries:
            if name.split("/")[-1] in have:
                continue
            item = Item(f"{kind}:{name}", name + (" (cask)" if kind == "cask" else ""), None)
            offer = offers.get(name) if kind == "brew" else None
            if offer is not None:
                item.default = offer.default
                item.note = _("From the old system: {origin}.").format(origin=offer.origin) + " " + offer.reason
                if offer.program:
                    item.label = _("{name} (or as a system package)").format(name=name)
                    item.data = {ALT: f"programs/{offer.program}", "via": "Homebrew"}
            elif kind == "brew" and (path := self._outside_brew(ctx, name)):
                item.default = Default.OFF
                item.note = _(
                    "Already on this system ({path}): installing it with Homebrew too would give you two copies."
                ).format(path=path)
            section.add(item)
        return section if section.items else None

    def restore_run(self, ctx: RunContext, items: list[str], copy: CopyReader) -> None:
        brewfile = ctx.lists / "Brewfile"
        lines = [
            line
            for line in (brewfile.read_text(encoding="utf-8").splitlines() if brewfile.is_file() else [])
            if line.startswith("tap ")
        ]
        lines += [f'{i.split(":", 1)[0]} "{i.split(":", 1)[1]}"' for i in items]
        if ctx.dry_run:
            ctx.events.ok(_("Homebrew packages: {n}").format(n=len(items)))
            return
        if not ctx.runner.which("brew"):
            if ctx.admin("brew.prefix", _("Folder for Homebrew ({path})").format(path=BREW_PREFIX)) is None:
                formulas = [i.split(":", 1)[1] for i in items if i.startswith("brew:")]
                casks = [i.split(":", 1)[1] for i in items if i.startswith("cask:")]
                cmd = " && ".join(
                    ["brew install " + " ".join(formulas)] * bool(formulas)
                    + ["brew install --cask " + " ".join(casks)] * bool(casks)
                )
                ctx.events.manual(_("Install Homebrew, then run: {cmd}").format(cmd=cmd))
                return
            if not ctx.runner.run(
                ["git", "clone", "--depth=1", "https://github.com/Homebrew/brew", str(BREW_PREFIX / "Homebrew")]
            ).ok:
                ctx.events.warning(_("Homebrew could not be installed"))
                return
            (BREW_PREFIX / "bin").mkdir(parents=True, exist_ok=True)
            link = BREW_PREFIX / "bin/brew"
            if not link.exists():
                link.symlink_to("../Homebrew/bin/brew")
            ctx.runner.env["PATH"] += f":{BREW_PREFIX / 'bin'}"
            ctx.runner.forget()
            from distrohopper.modules.shell import add_brew_to_shell

            add_brew_to_shell(ctx)
            ctx.events.ok(_("Homebrew installed in {path}").format(path=BREW_PREFIX))
        work = ctx.tmp / "Brewfile"
        work.write_text("\n".join(lines) + "\n", encoding="utf-8")
        if ctx.runner.run(["brew", "bundle", "install", "--no-upgrade", f"--file={work}"], timeout=None).ok:
            ctx.events.ok(_("Homebrew packages: {n}").format(n=len(items)))
        else:
            ctx.events.warning(_("Some Homebrew packages were not installed, see the log"))


class DevToolsModule(Module):
    id = "devtools"
    group = Group.APPS
    restore_order = 110

    def title(self) -> str:
        return _("Developer tools")

    def description(self) -> str:
        return _("Tools installed with pipx or uv are installed again with the Python of this system.")

    def restore_inventory(self, ctx: RunContext, copy: CopyReader) -> Section | None:
        dev = _json(ctx.lists / "devtools.json", {})
        if not dev:
            return None
        src_py = (copy.manifest.get("source") or {}).get("python", "")
        section = self.section()
        if dev.get("pipx"):
            section.add(
                Item(
                    "pipx",
                    _("Reinstall the pipx tools ({n})").format(n=len(dev["pipx"])),
                    None,
                    Default.ON,
                    _("Their environments are rebuilt with the Python of this system ({version}).").format(
                        version=ctx.system.python
                    ),
                )
            )
        if dev.get("uv"):
            section.add(
                Item(
                    "uv",
                    _("Reinstall the uv tools: {names}").format(names=", ".join(dev["uv"])),
                    None,
                    Default.ON if src_py != ctx.system.python else Default.OFF,
                    _("Useful when the Python version changed ({old} to {new}).").format(
                        old=src_py or "?", new=ctx.system.python
                    ),
                )
            )
        if dev.get("pip_user"):
            section.add(
                Item(
                    "pipinfo",
                    _("Packages installed with pip --user: {n}").format(n=len(dev["pip_user"])),
                    None,
                    Default.INFO,
                    _(
                        "Listed in lists/devtools.json of the copy: reinstall them with pipx or in a virtual environment."
                    ),
                )
            )
        if dev.get("npm"):
            section.add(
                Item(
                    "npminfo",
                    _("Global npm packages: {names}").format(names=", ".join(dev["npm"])),
                    None,
                    Default.INFO,
                    _("If you used nvm they come back with the settings, otherwise reinstall them with npm -g."),
                )
            )
        if dev.get("cargo"):
            section.add(
                Item(
                    "cargoinfo",
                    _("Programs installed with cargo: {names}").format(names=", ".join(dev["cargo"])),
                    None,
                    Default.INFO,
                    _("They come back with ~/.cargo; if they do not start, reinstall them with cargo install."),
                )
            )
        return section if section.items else None

    def restore_run(self, ctx: RunContext, items: list[str], copy: CopyReader) -> None:
        dev = _json(ctx.lists / "devtools.json", {})
        if "pipx" in items:
            if ctx.runner.which("pipx") or ctx.dry_run:
                ok = ctx.runner.run(["pipx", "reinstall-all"], timeout=None).ok
                (ctx.events.ok if ok else ctx.events.warning)(
                    _("pipx tools reinstalled") if ok else _("Some pipx tools were not reinstalled")
                )
            else:
                ctx.events.warning(_("pipx is not available: pipx tools were not reinstalled"))
        if "uv" in items:
            if ctx.runner.which("uv") or ctx.dry_run:
                for tool in dev.get("uv") or []:
                    if not ctx.runner.run(["uv", "tool", "install", "--force", "--reinstall", tool], timeout=None).ok:
                        ctx.events.warning(_("uv tool {name} not reinstalled").format(name=tool))
                ctx.events.ok(_("uv tools reinstalled"))
            else:
                ctx.events.warning(_("uv is not available: uv tools were not reinstalled"))


class ProfilesModule(Module):
    id = "profiles"
    group = Group.APPS
    restore_order = 95

    def title(self) -> str:
        return _("Your data in apps installed another way")

    def description(self) -> str:
        return _(
            "Firefox, Discord and other apps can be installed as Flatpak, as Snap or as a system program, and "
            "each way keeps your data (bookmarks, logins, settings) in a different folder. If an app is installed "
            "here in another way than before, your data is moved where it looks for it."
        )

    def restore_inventory(self, ctx: RunContext, copy: CopyReader) -> Section | None:
        cats = copy.categories()
        flatpak_items = {x.get("id") for x in (cats.get("flatpak") or {}).get("items") or []}
        native_profiles = set((cats.get("config") or {}).get("profiles") or [])
        apps = {a.get("id") for a in _json(ctx.lists / "flatpak.json", {}).get("apps") or []}
        section = self.section()
        for p in ctx.kb.profiles:
            if p.name in native_profiles or p.flatpak in flatpak_items or p.flatpak in apps:
                section.add(
                    Item(
                        p.name,
                        _("{name}: find your data even if it is installed differently here").format(name=p.name),
                        None,
                        Default.ON,
                        _("Folders: ~/{native} for the system program, ~/{flatpak} for the Flatpak.").format(
                            native=p.native, flatpak=p.flatpak_path
                        ),
                    )
                )
        return section if section.items else None

    def restore_run(self, ctx: RunContext, items: list[str], copy: CopyReader) -> None:
        home = ctx.home
        moved = False
        for p in ctx.kb.profiles:
            if p.name not in items:
                continue
            native = any(ctx.runner.which(c) for c in p.commands)
            flat = bool(ctx.runner.which("flatpak")) and ctx.runner.query(["flatpak", "info", p.flatpak]).ok
            has = {
                "native": _non_empty(home / p.native),
                "flatpak": _non_empty(home / p.flatpak_path),
                "snap": bool(p.snap) and _non_empty(home / p.snap),
            }
            if not any(has.values()) or (native and has["native"]) or (flat and has["flatpak"]):
                continue
            if native:
                dest = p.native
            elif flat:
                dest = p.flatpak_path
            else:
                continue
            src = p.native if has["native"] else p.flatpak_path if has["flatpak"] else p.snap
            if src == dest:
                continue
            moved = True
            if ctx.dry_run:
                ctx.events.ok(
                    _("{name}: the profile would move from ~/{src} to ~/{dest}").format(name=p.name, src=src, dest=dest)
                )
                continue
            target = home / dest
            if target.exists():
                aside = ctx.backup_dir / "profiles" / dest
                aside.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(target), str(aside))
            target.parent.mkdir(parents=True, exist_ok=True)
            try:
                shutil.move(str(home / src), str(target))
                ctx.events.ok(
                    _(
                        "{name}: profile moved from ~/{src} to ~/{dest}, where the version installed here looks for it"
                    ).format(name=p.name, src=src, dest=dest)
                )
            except OSError as exc:
                ctx.events.warning(_("{name}: profile not moved ({error})").format(name=p.name, error=exc))
        if not moved:
            ctx.events.info(_("Every app finds its profile already"))


def _non_empty(path: Path) -> bool:
    try:
        return path.is_dir() and any(path.iterdir())
    except OSError:
        return False


MODULES = [ProgramsModule(), FlatpakAppsModule(), BrewModule(), DevToolsModule(), ProfilesModule()]
