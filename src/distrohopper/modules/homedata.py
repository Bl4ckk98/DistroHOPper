"""Files from the home: settings, Flatpak app data, games, personal folders."""

from __future__ import annotations

import glob
import os
import re
from pathlib import Path
from typing import Any

from distrohopper.core import fmt
from distrohopper.core.i18n import _, ngettext
from distrohopper.core.model import Default, Item, Section
from distrohopper.core.patterns import Matcher
from distrohopper.engine.context import RunContext
from distrohopper.modules import fit, look, plasma
from distrohopper.modules.base import Module, record, report_tree
from distrohopper.modules.common import LARGE_ITEM, STEAM_BASES, matches_any, progress, sizes, steam_dirs
from distrohopper.modules.session import (
    close_flatpak_apps,
    close_steam,
    restart_plasma,
    stop_desktop_services,
    stop_plasma,
)
from distrohopper.modules.shell import shell_files_to_merge
from distrohopper.storage.base import CopyReader, CopyWriter
from distrohopper.system import flatpak


class TreeModule(Module):
    """A module whose data is a set of folders and files of the home."""

    def excludes(self, ctx: RunContext) -> list[str]:
        return [*ctx.kb.excludes("cache"), *ctx.own_excludes(), *ctx.settings.extra_excludes]

    def roots_for(self, ctx: RunContext, items: list[str]) -> tuple[list[str], list[str]]:
        """(roots, extra excludes) for the chosen items."""
        return [i for i in items if not i.startswith("_")], []

    def export_estimate(self, ctx: RunContext, items: list[str], writer: CopyWriter) -> int | None:
        roots, extra = self.roots_for(ctx, items)
        if not roots:
            return 0
        return writer.estimate(self.id, ctx.source_root, roots, [*self.excludes(ctx), *extra])

    def export_run(self, ctx: RunContext, items: list[str], writer: CopyWriter, manifest: dict[str, Any]) -> None:
        roots, extra = self.roots_for(ctx, items)
        excludes = [*self.excludes(ctx), *extra]
        matcher = Matcher(excludes)
        # A root left out whole (a large item the user deselected) is not in the copy: the restore must not offer it.
        roots = [
            r for r in roots if os.path.lexists(ctx.source_root / r) and not matcher.leaves_out(r, ctx.source_root)
        ]
        if not roots:
            ctx.events.info(_("Nothing to copy"))
            return
        res = writer.put_tree(self.id, ctx.source_root, roots, excludes, on_progress=progress(ctx))
        report_tree(ctx, self.title(), res)
        if res.ok:
            inv = ctx.state.get("export_inventory")
            section = inv.section(self.id) if inv else None
            labels = []
            for item_id in items:
                it = section.item(item_id) if section else None
                labels.append(
                    {
                        "id": item_id,
                        "label": it.label if it else self.label_for(item_id, ctx),
                        "size": it.size if it else None,
                    }
                )
            record(manifest, self.id, roots, labels, files=res.files, **self.extra_record(ctx))

    def extra_record(self, ctx: RunContext) -> dict[str, Any]:
        return {}

    def label_for(self, item_id: str, ctx: RunContext | None = None) -> str:
        """Label of an item chosen below the inventory level (a subfolder, a game)."""
        return item_id

    # ------------------------------------------------------------ restore

    def restore_excludes(self, ctx: RunContext) -> list[str]:
        return [*ctx.own_excludes()]

    def restore_roots(self, ctx: RunContext, items: list[str], copy: CopyReader) -> list[str]:
        return [i for i in items if not i.startswith("_")]

    def restore_item_excludes(self, ctx: RunContext, items: list[str], copy: CopyReader) -> list[str]:
        """Excludes that depend on the chosen items (parts of a chosen folder that were left out)."""
        return []

    def restore_inventory(self, ctx: RunContext, copy: CopyReader) -> Section | None:
        if not copy.has_tree(self.id):
            return None
        section = self.section()
        saved = copy.categories()[self.id]
        for entry in saved.get("items") or [{"id": r, "label": r} for r in copy.roots(self.id)]:
            section.add(Item(entry["id"], entry.get("label") or entry["id"], entry.get("size"), Default.ON))
        return section

    def before_restore(self, ctx: RunContext, items: list[str]) -> None:
        pass

    def restore_run(self, ctx: RunContext, items: list[str], copy: CopyReader) -> None:
        roots = self.restore_roots(ctx, items, copy)
        if not roots:
            return
        if not ctx.dry_run:
            self.before_restore(ctx, items)
        excludes = [*self.restore_excludes(ctx), *self.restore_item_excludes(ctx, items, copy)]
        res = copy.get_tree(self.id, roots, ctx.home, excludes, ctx.backup_dir, ctx.dry_run, progress(ctx))
        report_tree(ctx, self.title(), res, restore=True)
        if res.replaced and not ctx.dry_run:
            ctx.state["replaced_any"] = True


# ---------------------------------------------------------------- settings


def config_roots(ctx: RunContext, home: Path) -> list[str]:
    """Top-level places that hold settings: .config, .local and the other hidden items of the home."""
    skip = set(ctx.kb.excludes("top_level"))
    prefixes = ctx.kb.excludes("top_level_prefixes")
    out = [".config", ".local"]
    try:
        names = sorted(os.listdir(home))
    except OSError:
        names = []
    for name in names:
        if not name.startswith(".") or name in (".config", ".local") or name in skip:
            continue
        if any(name.startswith(p) for p in prefixes):
            continue
        out.append(name)
    for p in ctx.kb.profiles:  # Snap profiles live in ~/snap, which is not hidden
        if p.snap and (home / p.snap).is_dir():
            out.append(p.snap)
    return out


def config_elements(ctx: RunContext, home: Path) -> list[str]:
    """The roots, with .config, .local and .local/share opened one level, minus the excluded ones."""
    anchored = {e.strip("/") for e in ctx.kb.excludes("config") if e.startswith("/")}
    out = []
    for root in config_roots(ctx, home):
        if root in (".config", ".local"):
            try:
                children = sorted(os.listdir(home / root))
            except OSError:
                continue
            for child in children:
                rel = f"{root}/{child}"
                if rel == ".local/share":
                    try:
                        grand = sorted(os.listdir(home / rel))
                    except OSError:
                        continue
                    out += [f"{rel}/{g}" for g in grand if f"{rel}/{g}" not in anchored]
                elif rel not in anchored:
                    out.append(rel)
        elif root not in anchored:
            out.append(root)
    own = {e.strip("/") for e in ctx.own_excludes()}
    return [e for e in out if e not in own]


class ConfigModule(TreeModule):
    id = "config"
    export_order = 10
    restore_order = 30

    def title(self) -> str:
        return _("Desktop and app settings")

    def description(self) -> str:
        return _(
            "Files in ~/.config, ~/.local and the hidden files of the home: desktop layout, themes, "
            "shortcuts, terminal and the settings of every program. Caches are left out."
        )

    def excludes(self, ctx: RunContext) -> list[str]:
        return [*ctx.kb.excludes("config"), *super().excludes(ctx)]

    def export_inventory(self, ctx: RunContext, sizes_wanted: bool) -> Section | None:
        section = self.section()
        home = ctx.source_root
        rest = 0
        big: list[tuple[str, int]] = []
        if sizes_wanted:
            elements = config_elements(ctx, home)
            for path, n in sizes(home / e for e in elements).items():
                rel = str(path.relative_to(home))
                if n >= LARGE_ITEM:
                    big.append((rel, n))
                else:
                    rest += n
        section.add(
            Item(
                "_rest",
                _("All the other settings (desktop, terminal, programs)"),
                rest if sizes_wanted else None,
                note=_(
                    "Settings of KDE, GNOME or any other desktop, of the terminal and of the programs, "
                    "plus the hidden files of the home."
                ),
            )
        )
        for rel, n in sorted(big, key=lambda x: -x[1]):
            section.add(
                Item(
                    rel,
                    f"~/{rel}",
                    n,
                    note=_(
                        "A large item inside the settings ({size}). Leave it out if "
                        "you do not need it on the new system."
                    ).format(size=fmt.size(n)),
                )
            )
        return section

    def roots_for(self, ctx: RunContext, items: list[str]) -> tuple[list[str], list[str]]:
        if "_rest" in items:
            inv = ctx.state.get("export_inventory")
            section = inv.section(self.id) if inv else None
            dropped = [
                f"/{i.id}/" if (ctx.source_root / i.id).is_dir() else f"/{i.id}"
                for i in (section.items if section else [])
                if i.id != "_rest" and i.id not in items
            ]
            return config_roots(ctx, ctx.source_root), dropped
        return [i for i in items if i != "_rest"], []

    def extra_record(self, ctx: RunContext) -> dict[str, Any]:
        """Which multi-packaging apps had a native or Snap profile (see the profiles module)."""
        home = ctx.source_root
        found = [
            p.name
            for p in ctx.kb.profiles
            if os.path.lexists(home / p.native) or (p.snap and os.path.lexists(home / p.snap))
        ]
        return {"profiles": found}

    # ------------------------------------------------------------ restore

    def restore_inventory(self, ctx: RunContext, copy: CopyReader) -> Section | None:
        if not copy.has_tree(self.id):
            return None
        section = self.section()
        roots = copy.roots(self.id)
        base_size = sum(
            x.get("size") or 0 for x in copy.categories()[self.id].get("items") or [] if x.get("id") == "_rest"
        )
        if ".config" in roots or ".local" in roots:
            section.add(
                Item(
                    "_base",
                    _("Desktop and app settings (~/.config, ~/.local)"),
                    base_size or None,
                    note=_("Some desktop settings apply at the next login: restart when the restore is done."),
                )
            )
            section.add(
                Item(
                    "_look",
                    _("Look of the old system: theme, colors, icons, cursor, window borders"),
                    None,
                    note=_(
                        "Without it this system keeps its own look, while panels, shortcuts and the other settings "
                        "come from the copy. The themes of the old system are copied anyway: you can choose them "
                        "later in the system settings."
                    ),
                )
            )
        merged_there = shell_files_to_merge(ctx, copy)  # offered by the "Terminal and shell" section instead
        missing = copy.missing_roots(self.id, [r for r in roots if r not in (".config", ".local")])
        for root in roots:
            if root in (".config", ".local") or root in merged_there or root in missing:
                continue
            section.add(Item(root, f"~/{root}", None))
        return section if section.items else None

    def restore_roots(self, ctx: RunContext, items: list[str], copy: CopyReader) -> list[str]:
        out = []
        for i in items:
            if i != "_look":
                out += [".config", ".local"] if i == "_base" else [i]
        return out

    def restore_item_excludes(self, ctx: RunContext, items: list[str], copy: CopyReader) -> list[str]:
        if "_base" in items and "_look" not in items:
            return [f"/{p}" for p in look.LOOK_PATHS]  # files that hold only the look: this system keeps its own
        return []

    def restore_excludes(self, ctx: RunContext) -> list[str]:
        out = super().restore_excludes(ctx)
        src = (ctx.copy.manifest.get("source") or {}) if ctx.copy else {}
        if (ctx.lists / "dconf.ini").is_file() and ctx.runner.which("dconf"):
            out.append("/.config/dconf/user")  # loaded with "dconf load" instead, see the shell module
        if src.get("distro_id") and src.get("distro_id") != ctx.system.distro_id:
            sid = src["distro_id"]
            out += [f"/.local/share/{sid}/", f"/.config/{sid}/", "/.config/containers/storage.conf"]
        if ctx.copy is not None:
            # .bashrc, config.fish and friends: the "Terminal and shell" section merges them or puts them back.
            out += [f"/{rel}" for rel in shell_files_to_merge(ctx, ctx.copy)]
        return out

    def before_restore(self, ctx: RunContext, items: list[str]) -> None:
        stop_plasma(ctx)
        stop_desktop_services(ctx)
        # The icons this system gives its menu button and other applets, before the old layout replaces them.
        ctx.state["plasma_icons_here"] = plasma.icons_in_layout(ctx.home)
        ctx.state["default_apps_here"] = fit.default_apps(ctx.home)
        if "_base" in items and "_look" not in items:
            ctx.state["look_here"] = look.snapshot(ctx.home)

    def restore_run(self, ctx: RunContext, items: list[str], copy: CopyReader) -> None:
        try:
            super().restore_run(ctx, items, copy)
            if "_base" in items and not ctx.dry_run:
                if "_look" not in items:
                    keep_look(ctx)
                fit_plasma_layout(ctx, copy)
                fit_desktop(ctx)
        finally:
            # Back right away, even after a failure: the rest of the restore can take long, with a black screen.
            restart_plasma(ctx)
        dconf = ctx.lists / "dconf.ini"
        if dconf.is_file() and ctx.runner.which("dconf") and "_base" in items:
            text = dconf.read_text(encoding="utf-8")
            if "_look" not in items:
                text = look.without_dconf_look(text)
            text, changes = fit.fit_dconf(text, fit.Here(ctx.home, ctx.runner.env))
            report_fit(ctx, changes)
            if ctx.dry_run or ctx.runner.run(["dconf", "load", "/"], input=text).ok:
                ctx.events.ok(_("GNOME and GTK app settings (dconf)"))
            else:
                ctx.events.warning(_("GNOME and GTK app settings (dconf) were not loaded"))


def keep_look(ctx: RunContext) -> None:
    """Theme, colors, icons and cursor of this system written back over the restored settings."""
    saved = ctx.state.pop("look_here", None)
    if saved is None:
        return
    try:
        look.put_back(ctx.home, saved)
    except OSError as e:
        ctx.events.warning(_("The look of this system was not kept: {error}").format(error=e))
        return
    ctx.events.ok(_("Look of this system kept: theme, colors, icons and cursor"))


def fit_desktop(ctx: RunContext) -> None:
    """Default apps, pinned apps, menu icons and variables of the old desktop, fitted to this system.

    Every desktop: KDE, GNOME, Cinnamon, MATE, Xfce, LXQt, Budgie (see the fit module).
    """
    try:
        here = fit.Here(ctx.home, ctx.runner.env)
        changes = [
            *fit.fit_default_apps(here, ctx.state.get("default_apps_here") or {}),
            *fit.fit_panels(here),
            *fit.fit_environment_d(here),
        ]
    except OSError as e:
        ctx.events.warning(_("Default apps and panels not checked: {error}").format(error=e))
        return
    report_fit(ctx, changes)


def report_fit(ctx: RunContext, changes: list[fit.Change]) -> None:
    whats = {
        "terminal": _("Terminal"),
        "browser": _("Web browser"),
        "file manager": _("File manager"),
        "mail": _("Email program"),
    }
    renamed = [c for c in changes if c.kind == "pinned" and c.new]
    dropped = [c.old for c in changes if c.kind == "pinned" and not c.new]
    if renamed:
        ctx.events.info(
            ngettext(
                "Pinned apps: {n} app points to its version on this system",
                "Pinned apps: {n} apps point to their version on this system",
                len(renamed),
            ).format(n=len(renamed))
        )
    if dropped:
        ctx.events.info(
            _("Pinned apps: left out the apps that are not on this system: {names}").format(names=", ".join(dropped))
        )
    for c in changes:
        if c.kind == "app":
            text = (
                _("{what}: {old} is not on this system, the one of this system is used ({new})")
                if c.new
                else _("{what}: {old} is not on this system, the standard one of the desktop is used")
            )
            ctx.events.info(text.format(what=whats.get(c.what, c.what), old=c.old or "?", new=c.new))
        elif c.kind == "icon":
            ctx.events.info(
                _("{what}: the icon {old} is not on this system, it gets its standard icon").format(
                    what=_("Menu button"), old=c.old
                )
            )
        elif c.kind == "variable":
            ctx.events.info(
                _(
                    "{name}: {program} is not on this system, the line of ~/.config/environment.d is now a comment"
                ).format(name=c.what, program=c.old)
            )


def fit_plasma_layout(ctx: RunContext, copy: CopyReader) -> None:
    """Taskbar and menu button of the old layout, made to point to what this system has.

    Runs after the apps are installed and before Plasma starts again: Plasma would drop the
    launchers it cannot find and save the shorter list.
    """
    from distrohopper.modules.system import old_home_paths

    try:
        changes = plasma.fit_layout(
            ctx.home,
            ctx.runner.env,
            old_home_paths(copy, ctx.system.home),
            ctx.state.get("plasma_icons_here") or {},
            ctx.dry_run,
        )
    except OSError as e:
        ctx.events.warning(_("Taskbar and menu button not checked: {error}").format(error=e))
        return
    if changes.renamed:
        ctx.events.info(
            ngettext(
                "Taskbar: {n} app points to its version on this system",
                "Taskbar: {n} apps point to their version on this system",
                len(changes.renamed),
            ).format(n=len(changes.renamed))
        )
    if changes.dropped:
        ctx.events.info(
            _("Taskbar: left out the apps that are not on this system: {names}").format(
                names=", ".join(changes.dropped)
            )
        )
    for plugin, old, new in changes.icons:
        what = _("Menu button") if plugin in plasma.MENU_PLUGINS else plugin
        if new:
            ctx.events.info(
                _("{what}: the icon {old} is not on this system, it gets the one of this system ({new})").format(
                    what=what, old=old, new=new
                )
            )
        else:
            ctx.events.info(
                _("{what}: the icon {old} is not on this system, it gets its standard icon").format(what=what, old=old)
            )


# ---------------------------------------------------------------- Flatpak app data


class FlatpakDataModule(TreeModule):
    id = "flatpak"
    export_order = 20
    restore_order = 50

    def title(self) -> str:
        return _("Flatpak app data")

    def description(self) -> str:
        return _(
            "The content of ~/.var/app: for browsers this means tabs, sessions, extensions and logins. "
            "Caches are left out."
        )

    def excludes(self, ctx: RunContext) -> list[str]:
        return ["/.var/app/*/cache/", *ctx.kb.excludes("steam"), *super().excludes(ctx)]

    def export_inventory(self, ctx: RunContext, sizes_wanted: bool) -> Section | None:
        base = ctx.source_root / ".var/app"
        if not base.is_dir():
            return None
        section = self.section()
        installed = {a.id for a in flatpak.apps(ctx.runner)}
        ids = sorted(d.name for d in base.iterdir() if d.is_dir() and not d.is_symlink())
        measured = sizes(base / i for i in ids) if sizes_wanted else {}
        for app_id in ids:
            size = measured.get(base / app_id)
            if size is not None:
                steam_common = base / app_id / ".local/share/Steam/steamapps/common"
                if steam_common.is_dir():
                    size -= sizes([steam_common]).get(steam_common, 0)
            on = app_id in installed or not ctx.runner.which("flatpak")
            note = (
                app_id if on else _("{app}: the app is no longer installed, only its data is left.").format(app=app_id)
            )
            section.add(
                Item(
                    app_id,
                    flatpak.app_name(app_id, ctx.home),
                    max(size, 0) if size is not None else None,
                    Default.ON if on else Default.OFF,
                    note,
                )
            )
        return section if section.items else None

    def roots_for(self, ctx: RunContext, items: list[str]) -> tuple[list[str], list[str]]:
        return [f".var/app/{i}" for i in items], []

    def restore_roots(self, ctx: RunContext, items: list[str], copy: CopyReader) -> list[str]:
        return [f".var/app/{i}" for i in items]

    def before_restore(self, ctx: RunContext, items: list[str]) -> None:
        close_flatpak_apps(ctx, items)


# ---------------------------------------------------------------- games


# Parts of a Steam folder that are chosen on their own, as patterns relative to it.
# What is left is the account with its settings. The program's patterns are in the
# knowledge base (excludes: steam_program).
STEAM_PARTS = ("steam-prefixes", "steam-proton", "steam-program")
_STEAM_PART_PATTERNS = {"steam-prefixes": ["steamapps/compatdata/"], "steam-proton": ["compatibilitytools.d/"]}
# The account Steam opens by itself; it lives outside the Steam folder.
STEAM_LOGIN = ".steam/registry.vdf"


def steam_part_patterns(ctx: RunContext, kind: str) -> list[str]:
    return ctx.kb.excludes("steam_program") if kind == "steam-program" else _STEAM_PART_PATTERNS[kind]


def steam_part(item_id: str) -> tuple[str, str] | None:
    """(kind, Steam folder) when the item is a part of a Steam folder."""
    kind, sep, base = item_id.partition(":")
    return (kind, base) if sep and kind in STEAM_PARTS else None


def steam_part_paths(home: Path, base: str, patterns: list[str]) -> list[str]:
    """What the patterns of a part name inside the Steam folder ``base`` (paths relative to the home)."""
    out: list[str] = []
    for pattern in patterns:
        for rel in sorted(glob.glob(pattern.rstrip("/"), root_dir=home / base)):
            if pattern.endswith("/") and not (home / base / rel).is_dir():
                continue
            if f"{base}/{rel}" not in out:
                out.append(f"{base}/{rel}")
    return out


def steam_left_out(ctx: RunContext, items: list[str], offered: set[str]) -> list[str]:
    """Anchored excludes for the parts of a chosen Steam folder that were offered and not chosen."""
    chosen = set(items)
    return [
        f"/{base}/{pattern}"
        for base in STEAM_BASES
        if base in chosen
        for kind in STEAM_PARTS
        if f"{kind}:{base}" in offered and f"{kind}:{base}" not in chosen
        for pattern in steam_part_patterns(ctx, kind)
    ]


def kept_size(home: Path, root: str, excludes: list[str]) -> int:
    """Apparent size of what a copy of ``root`` keeps with ``excludes``."""
    matcher = Matcher(excludes)
    total = 0
    for folder, dirs, files in os.walk(home / root):
        rel = os.path.relpath(folder, home)
        dirs[:] = [d for d in dirs if not matcher.excluded(f"{rel}/{d}", not os.path.islink(os.path.join(folder, d)))]
        for f in files:
            if not matcher.excluded(f"{rel}/{f}", False):
                try:
                    total += os.lstat(os.path.join(folder, f)).st_size
                except OSError:
                    pass
    return total


class GamesModule(TreeModule):
    id = "games"
    export_order = 50
    restore_order = 70

    def title(self) -> str:
        return _("Games: saves and settings")

    def description(self) -> str:
        return _(
            "Steam (its account, the Proton prefixes, the added Proton versions and the program, each on its own), "
            "Lutris, Heroic, Wine and umu. Installed Steam games are a separate section."
        )

    def excludes(self, ctx: RunContext) -> list[str]:
        return [*ctx.kb.excludes("steam"), *super().excludes(ctx)]

    def export_inventory(self, ctx: RunContext, sizes_wanted: bool) -> Section | None:
        home = ctx.source_root
        section = self.section()
        every_part = {f"{kind}:{base}" for base in STEAM_BASES for kind in STEAM_PARTS}
        for d in steam_dirs(home):
            parts = {kind: steam_part_paths(home, d, steam_part_patterns(ctx, kind)) for kind in STEAM_PARTS}
            measured: dict[str, int] = {}
            size = None
            if sizes_wanted:
                measured = {kind: sum(sizes(home / p for p in paths).values()) for kind, paths in parts.items()}
                size = kept_size(home, d, [*self.excludes(ctx), *steam_left_out(ctx, [d], every_part)])
            section.add(
                Item(
                    d,
                    _("Steam: the account and the settings (~/{path})").format(path=d),
                    size,
                    note=_(
                        "The login, the settings of Steam, of the games and of the controllers, the screenshots. "
                        "Proton prefixes, added Proton versions and the Steam program are separate items, "
                        "installed games a separate section."
                    ),
                )
            )
            notes = {
                "steam-prefixes": (
                    _("Steam: Proton prefixes"),
                    _(
                        "~/{path}: the Windows folders of the games played with Proton. "
                        "They hold the saves of the games without Steam Cloud."
                    ).format(path=f"{d}/steamapps/compatdata"),
                ),
                "steam-proton": (
                    _("Steam: added Proton versions"),
                    _(
                        "~/{path}: Proton GE and similar, needed by the games set to use them. "
                        "ProtonPlus or ProtonUp can also download them again."
                    ).format(path=f"{d}/compatibilitytools.d"),
                ),
                "steam-program": (
                    _("Steam: the program"),
                    _(
                        "Steam itself, its runtime and the artwork of the games, in ~/{path}. Steam downloads them "
                        "again at the first start: keeping them saves time and data."
                    ).format(path=d),
                ),
            }
            for kind in STEAM_PARTS:
                if parts[kind]:
                    title, note = notes[kind]
                    section.add(Item(f"{kind}:{d}", title, measured.get(kind), note=note))
        others = [
            ".local/share/lutris",
            ".local/share/heroic",
            ".local/share/wineprefixes",
            ".local/share/umu",
            ".wine",
            ".config/heroic",
        ]
        present = [o for o in others if (home / o).exists()]
        measured_others = sizes(home / o for o in present) if sizes_wanted else {}
        for o in present:
            section.add(Item(o, f"~/{o}", measured_others.get(home / o)))
        return section if section.items else None

    def roots_for(self, ctx: RunContext, items: list[str]) -> tuple[list[str], list[str]]:
        home = ctx.source_root
        chosen = set(items)
        roots: list[str] = []
        parts: dict[str, list[str]] = {}
        for item in items:
            part = steam_part(item)
            if part is None:
                roots.append(item)
                if item in STEAM_BASES and (home / STEAM_LOGIN).is_file() and STEAM_LOGIN not in roots:
                    roots.append(STEAM_LOGIN)
                continue
            kind, base = part
            parts[item] = steam_part_paths(home, base, steam_part_patterns(ctx, kind))
            if base not in chosen:
                roots += parts[item]
        ctx.state["steam_parts"] = parts  # recorded with the copy: each part can be restored on its own
        every_part = {f"{kind}:{base}" for base in STEAM_BASES for kind in STEAM_PARTS}
        return roots, steam_left_out(ctx, items, every_part)

    def extra_record(self, ctx: RunContext) -> dict[str, Any]:
        return {"steam_parts": ctx.state.get("steam_parts", {})}

    def restore_roots(self, ctx: RunContext, items: list[str], copy: CopyReader) -> list[str]:
        saved = copy.categories().get(self.id) or {}
        recorded = saved.get("steam_parts") or {}
        chosen = set(items)
        roots: list[str] = []
        for item in items:
            part = steam_part(item)
            if part is None:
                roots.append(item)
                if item in STEAM_BASES and STEAM_LOGIN in (saved.get("roots") or []) and STEAM_LOGIN not in roots:
                    roots.append(STEAM_LOGIN)
            elif part[1] not in chosen:
                roots += recorded.get(item) or []
        return roots

    def restore_item_excludes(self, ctx: RunContext, items: list[str], copy: CopyReader) -> list[str]:
        # Older copies saved each Steam folder whole: nothing to leave out there.
        offered = {x.get("id") for x in copy.categories().get(self.id, {}).get("items") or []}
        return steam_left_out(ctx, items, offered)

    def before_restore(self, ctx: RunContext, items: list[str]) -> None:
        close_steam(ctx)


_ACF = re.compile(r'^\s*"(appid|name|installdir|SizeOnDisk)"\s+"([^"]*)"', re.MULTILINE)


def _app_manifest(path: Path) -> dict[str, str]:
    """appid, name, installdir and SizeOnDisk of a Steam app manifest (appmanifest_<appid>.acf)."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return {}
    out: dict[str, str] = {}
    for key, value in _ACF.findall(text):
        out.setdefault(key, value)
    return out


def steam_game(item_id: str) -> tuple[str, str] | None:
    """(library, app id) for one game of a library: "<Steam folder>/steamapps/<app id>"."""
    library, _sep, appid = item_id.rpartition("/")
    return (library, appid) if appid.isdigit() and library.endswith("/steamapps") else None


def steam_games(home: Path, library: str) -> list[Item]:
    """The games installed in a Steam library (``<Steam folder>/steamapps``), by name."""
    out = []
    for manifest in (home / library).glob("appmanifest_*.acf"):
        info = _app_manifest(manifest)
        appid = info.get("appid") or manifest.stem.removeprefix("appmanifest_")
        folder = info.get("installdir", "")
        if not appid.isdigit() or not folder or not (home / library / "common" / folder).is_dir():
            continue
        size = int(info["SizeOnDisk"]) if info.get("SizeOnDisk", "").isdigit() else None
        out.append(Item(f"{library}/{appid}", info.get("name") or folder, size, note=f"~/{library}/common/{folder}"))
    return sorted(out, key=lambda i: i.label.casefold())


def steam_game_roots(home: Path, library: str, appid: str) -> list[str]:
    """The game folder, its manifest and its Workshop content."""
    folder = _app_manifest(home / library / f"appmanifest_{appid}.acf").get("installdir", "")
    rels = [f"appmanifest_{appid}.acf", f"workshop/content/{appid}", f"workshop/appworkshop_{appid}.acf"]
    if folder:
        rels.insert(1, f"common/{folder}")
    return [f"{library}/{r}" for r in rels if os.path.lexists(home / library / r)]


def steam_game_sizes(home: Path, ids: list[str]) -> dict[str, int]:
    out = {}
    for item_id in ids:
        game = steam_game(item_id)
        if game:
            out[item_id] = sum(sizes(home / r for r in steam_game_roots(home, *game)).values())
    return out


class SteamGamesModule(TreeModule):
    id = "steamgames"
    export_order = 60
    restore_order = 80
    default_on = False

    def title(self) -> str:
        return _("Installed Steam games")

    def description(self) -> str:
        return _(
            "Games installed in the home. They take a lot of space, but save downloading them again. "
            "Open a library to choose the games one by one."
        )

    def excludes(self, ctx: RunContext) -> list[str]:
        return [*ctx.kb.excludes("steam_games"), *super().excludes(ctx)]

    def export_inventory(self, ctx: RunContext, sizes_wanted: bool) -> Section | None:
        home = ctx.source_root
        bases = steam_dirs(home)
        flat = ".var/app/com.valvesoftware.Steam/.local/share/Steam"
        if (home / flat).is_dir():
            bases.append(flat)
        section = self.section()
        for d in bases:
            common = home / d / "steamapps/common"
            if not common.is_dir():
                continue
            size = (
                sum(sizes([p for p in (common, home / d / "steamapps/workshop") if p.is_dir()]).values())
                if sizes_wanted
                else None
            )
            section.add(
                Item(
                    f"{d}/steamapps",
                    _("Games installed in ~/{path}").format(path=d),
                    size,
                    Default.OFF,
                    _("Saves downloading them again, but takes a lot of space."),
                    data={"children": any((home / d / "steamapps").glob("appmanifest_*.acf"))},
                )
            )
        return section if section.items else None

    def roots_for(self, ctx: RunContext, items: list[str]) -> tuple[list[str], list[str]]:
        roots: list[str] = []
        games: dict[str, list[str]] = {}
        for item in items:
            game = steam_game(item)
            if game is None:
                roots.append(item)
                continue
            games[item] = steam_game_roots(ctx.source_root, *game)
            roots += games[item]
        ctx.state["steam_games"] = games  # recorded with the copy: each game can be restored on its own
        return roots, []

    def label_for(self, item_id: str, ctx: RunContext | None = None) -> str:
        game = steam_game(item_id)
        if game and ctx is not None:
            return _app_manifest(ctx.source_root / game[0] / f"appmanifest_{game[1]}.acf").get("name") or item_id
        return item_id

    def extra_record(self, ctx: RunContext) -> dict[str, Any]:
        return {"games": ctx.state.get("steam_games", {})}

    def restore_roots(self, ctx: RunContext, items: list[str], copy: CopyReader) -> list[str]:
        games = (copy.categories().get(self.id) or {}).get("games") or {}
        return [r for item in items for r in games.get(item, [item])]

    def before_restore(self, ctx: RunContext, items: list[str]) -> None:
        close_steam(ctx)


# ---------------------------------------------------------------- folders


# "<folder>/_files": the files and hidden items directly in <folder>, without its subfolders. Older
# versions offered them as one item; plans and copies that have it still work.
FILES = "_files"


def _has_children(path: Path) -> bool:
    try:
        with os.scandir(path) as it:
            return any(True for _e in it)
    except OSError:
        return False


def folder_children(home: Path, rel: str) -> list[Item]:
    """What ``home/rel`` holds, one item each: its folders (they open in turn; sizes come later), then its files."""
    base = home / rel
    try:
        entries = sorted(
            os.scandir(base),
            key=lambda e: (not e.is_dir(follow_symlinks=False), e.name.startswith("."), e.name.lower()),
        )
    except OSError:
        return []
    items = []
    for e in entries:
        if e.is_dir(follow_symlinks=False):
            items.append(Item(f"{rel}/{e.name}", e.name, None, data={"children": _has_children(base / e.name)}))
            continue
        try:
            size = e.stat(follow_symlinks=False).st_size
        except OSError:
            size = 0
        items.append(Item(f"{rel}/{e.name}", e.name, size))
    return items


def _direct_files(home: Path, rel: str) -> list[str]:
    """Everything directly in ``home/rel`` that is not a visible subfolder."""
    try:
        return sorted(
            f"{rel}/{e.name}"
            for e in os.scandir(home / rel)
            if not (e.is_dir(follow_symlinks=False) and not e.name.startswith("."))
        )
    except OSError:
        return []


def folder_child_sizes(home: Path, ids: list[str]) -> dict[str, int]:
    folders = [i for i in ids if not i.endswith(f"/{FILES}")]
    measured = sizes((home / i for i in folders), frozenset())
    out = {str(p.relative_to(home)): n for p, n in measured.items()}
    for i in ids:
        if i.endswith(f"/{FILES}"):
            out[i] = sum(sizes((home / f for f in _direct_files(home, i[: -len(FILES) - 1])), frozenset()).values())
    return out


class FoldersModule(TreeModule):
    id = "folders"
    export_order = 70
    restore_order = 90

    def title(self) -> str:
        return _("Personal folders")

    def description(self) -> str:
        return _(
            "The visible folders of the home, one by one, and the loose files. Open a folder to choose only some "
            "of its subfolders."
        )

    def excludes(self, ctx: RunContext) -> list[str]:
        return [".Trash-*/", *ctx.own_excludes(), *ctx.settings.extra_excludes]

    def export_inventory(self, ctx: RunContext, sizes_wanted: bool) -> Section | None:
        home = ctx.source_root
        section = self.section()
        skip = set(ctx.kb.excludes("skip_folders"))
        cloud = ctx.kb.excludes("cloud_folders")
        folders, loose = [], 0
        try:
            entries = sorted(os.scandir(home), key=lambda e: e.name.lower())
        except OSError:
            entries = []
        for e in entries:
            if e.name.startswith("."):
                continue
            if e.is_dir(follow_symlinks=False):
                if e.name not in skip:
                    folders.append(e.name)
            else:
                loose += 1
        measured = sizes((home / f for f in folders), frozenset()) if sizes_wanted else {}
        for f in folders:
            note = (
                _("Probably synchronised online already: you can also download it again.")
                if matches_any(f, cloud)
                else ""
            )
            section.add(Item(f, f, measured.get(home / f), note=note, data={"children": _has_children(home / f)}))
        if loose:
            section.add(Item("_loose", _("Loose files in the home ({n})").format(n=loose), None))
        return section if section.items else None

    def label_for(self, item_id: str, ctx: RunContext | None = None) -> str:
        if item_id.endswith(f"/{FILES}"):
            folder = item_id[: -len(FILES) - 1]
            return _("Files directly in {folder}").format(folder=folder)
        return item_id

    def roots_for(self, ctx: RunContext, items: list[str]) -> tuple[list[str], list[str]]:
        roots: list[str] = []
        for i in items:
            if i == "_loose":
                try:
                    roots += sorted(
                        e.name
                        for e in os.scandir(ctx.source_root)
                        if not e.name.startswith(".") and not e.is_dir(follow_symlinks=False)
                    )
                except OSError:
                    pass
            elif i.endswith(f"/{FILES}"):
                roots += _direct_files(ctx.source_root, i[: -len(FILES) - 1])
            else:
                roots.append(i)
        return roots, []

    def restore_roots(self, ctx: RunContext, items: list[str], copy: CopyReader) -> list[str]:
        known = {x.get("id") for x in copy.categories().get(self.id, {}).get("items") or []}
        saved = copy.roots(self.id)
        roots: list[str] = []
        for i in items:
            if i == "_loose":
                roots += [r for r in saved if "/" not in r and r not in known]
            elif i.endswith(f"/{FILES}"):
                folder = i[: -len(FILES) - 1]
                roots += [
                    r
                    for r in saved
                    if r.startswith(folder + "/") and "/" not in r[len(folder) + 1 :] and r not in known
                ]
            else:
                roots.append(i)
        return roots


MODULES = [ConfigModule(), FlatpakDataModule(), GamesModule(), SteamGamesModule(), FoldersModule()]
