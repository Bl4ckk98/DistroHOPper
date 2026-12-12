"""Files from the home: settings, Flatpak app data, games, personal folders."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from distrohopper.core import fmt
from distrohopper.core.i18n import _
from distrohopper.core.model import Default, Item, Section
from distrohopper.engine.context import RunContext
from distrohopper.modules.base import Module, record, report_tree
from distrohopper.modules.common import LARGE_ITEM, matches_any, progress, sizes, steam_dirs
from distrohopper.modules.session import close_flatpak_apps, close_steam, stop_desktop_services, stop_plasma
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
        roots = [r for r in roots if os.path.lexists(ctx.source_root / r)]
        if not roots:
            ctx.events.info(_("Nothing to copy"))
            return
        res = writer.put_tree(self.id, ctx.source_root, roots, [*self.excludes(ctx), *extra], on_progress=progress(ctx))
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
                        "label": it.label if it else self.label_for(item_id),
                        "size": it.size if it else None,
                    }
                )
            record(manifest, self.id, roots, labels, files=res.files, **self.extra_record(ctx))

    def extra_record(self, ctx: RunContext) -> dict[str, Any]:
        return {}

    def label_for(self, item_id: str) -> str:
        """Label of an item chosen below the inventory level (a subfolder)."""
        return item_id

    # ------------------------------------------------------------ restore

    def restore_excludes(self, ctx: RunContext) -> list[str]:
        return [*ctx.own_excludes()]

    def restore_roots(self, ctx: RunContext, items: list[str], copy: CopyReader) -> list[str]:
        return [i for i in items if not i.startswith("_")]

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
        res = copy.get_tree(
            self.id, roots, ctx.home, self.restore_excludes(ctx), ctx.backup_dir, ctx.dry_run, progress(ctx)
        )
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
        for root in roots:
            if root in (".config", ".local"):
                continue
            section.add(Item(root, f"~/{root}", None))
        return section

    def restore_roots(self, ctx: RunContext, items: list[str], copy: CopyReader) -> list[str]:
        out = []
        for i in items:
            out += [".config", ".local"] if i == "_base" else [i]
        return out

    def restore_excludes(self, ctx: RunContext) -> list[str]:
        out = super().restore_excludes(ctx)
        src = (ctx.copy.manifest.get("source") or {}) if ctx.copy else {}
        if (ctx.lists / "dconf.ini").is_file() and ctx.runner.which("dconf"):
            out.append("/.config/dconf/user")  # loaded with "dconf load" instead, see the shell module
        if src.get("distro_id") and src.get("distro_id") != ctx.system.distro_id:
            sid = src["distro_id"]
            out += [f"/.local/share/{sid}/", f"/.config/{sid}/", "/.config/containers/storage.conf"]
        return out

    def before_restore(self, ctx: RunContext, items: list[str]) -> None:
        stop_plasma(ctx)
        stop_desktop_services(ctx)

    def restore_run(self, ctx: RunContext, items: list[str], copy: CopyReader) -> None:
        super().restore_run(ctx, items, copy)
        dconf = ctx.lists / "dconf.ini"
        if dconf.is_file() and ctx.runner.which("dconf") and "_base" in items:
            if ctx.dry_run or ctx.runner.run(["dconf", "load", "/"], input=dconf.read_text(encoding="utf-8")).ok:
                ctx.events.ok(_("GNOME and GTK app settings (dconf)"))
            else:
                ctx.events.warning(_("GNOME and GTK app settings (dconf) were not loaded"))


# ---------------------------------------------------------------- Flatpak app data


class FlatpakDataModule(TreeModule):
    id = "flatpak"
    export_order = 20
    restore_order = 50

    def title(self) -> str:
        return _("Flatpak app data (browsers included)")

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


class GamesModule(TreeModule):
    id = "games"
    export_order = 50
    restore_order = 70

    def title(self) -> str:
        return _("Games: saves and settings")

    def description(self) -> str:
        return _(
            "Steam (settings, saves, Proton prefixes), Lutris, Heroic, Wine and umu. "
            "Installed Steam games are a separate section."
        )

    def excludes(self, ctx: RunContext) -> list[str]:
        return [*ctx.kb.excludes("steam"), *super().excludes(ctx)]

    def export_inventory(self, ctx: RunContext, sizes_wanted: bool) -> Section | None:
        home = ctx.source_root
        section = self.section()
        for d in steam_dirs(home):
            size = None
            if sizes_wanted:
                total = sizes([home / d])[home / d]
                heavy = [home / d / "steamapps" / x for x in ("common", "shadercache", "workshop")]
                size = max(0, total - sum(sizes([p for p in heavy if p.is_dir()]).values()))
            section.add(
                Item(
                    d,
                    _("Steam: settings, saves, Proton prefixes (~/{path})").format(path=d),
                    size,
                    note=_("Without the installed games, which are a separate section."),
                )
            )
        others = [
            ".local/share/lutris",
            ".local/share/heroic",
            ".local/share/wineprefixes",
            ".local/share/umu",
            ".wine",
            ".config/heroic",
        ]
        present = [o for o in others if (home / o).exists()]
        measured = sizes(home / o for o in present) if sizes_wanted else {}
        for o in present:
            section.add(Item(o, f"~/{o}", measured.get(home / o)))
        return section if section.items else None

    def before_restore(self, ctx: RunContext, items: list[str]) -> None:
        close_steam(ctx)


class SteamGamesModule(TreeModule):
    id = "steamgames"
    export_order = 60
    restore_order = 80
    default_on = False

    def title(self) -> str:
        return _("Installed Steam games")

    def description(self) -> str:
        return _("Games installed in the home. They take a lot of space, but save downloading them again.")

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
                )
            )
        return section if section.items else None

    def before_restore(self, ctx: RunContext, items: list[str]) -> None:
        close_steam(ctx)


# ---------------------------------------------------------------- folders


FILES = "_files"  # "<folder>/_files": the files and hidden items directly in <folder>, without its subfolders


def _has_subfolders(path: Path) -> bool:
    try:
        with os.scandir(path) as it:
            return any(e.is_dir(follow_symlinks=False) and not e.name.startswith(".") for e in it)
    except OSError:
        return False


def folder_children(home: Path, rel: str) -> list[Item]:
    """The subfolders of ``home/rel``, plus one item for the files directly in it. Sizes come later."""
    base = home / rel
    dirs, others = [], 0
    try:
        entries = sorted(os.scandir(base), key=lambda e: e.name.lower())
    except OSError:
        return []
    for e in entries:
        if e.is_dir(follow_symlinks=False) and not e.name.startswith("."):
            dirs.append(e.name)
        else:
            others += 1
    items = [Item(f"{rel}/{d}", d, None, Default.ON, data={"children": _has_subfolders(base / d)}) for d in dirs]
    if others:
        items.append(
            Item(
                f"{rel}/{FILES}",
                _("Files directly in {folder} ({n})").format(folder=rel.rsplit("/", 1)[-1], n=others),
                None,
                Default.ON,
                _("The files and hidden items of this folder, without its subfolders."),
            )
        )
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
            section.add(Item(f, f, measured.get(home / f), note=note, data={"children": _has_subfolders(home / f)}))
        if loose:
            section.add(Item("_loose", _("Loose files in the home ({n})").format(n=loose), None))
        return section if section.items else None

    def label_for(self, item_id: str) -> str:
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
