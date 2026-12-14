"""Final checks: paths of the old home, menu and autostart entries, wallpapers, themes, ~/.local/bin."""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
from collections.abc import Iterable
from pathlib import Path

from distrohopper.core.i18n import _, ngettext
from distrohopper.core.model import Default, Group, Item, Section
from distrohopper.core.runner import read_text
from distrohopper.engine.context import RunContext
from distrohopper.modules import plasma
from distrohopper.modules.base import Module
from distrohopper.modules.session import restart_plasma, stop_plasma
from distrohopper.modules.system import old_home_paths
from distrohopper.storage.base import CopyReader
from distrohopper.system import flatpak

_SKIP_DIRS = {
    "Cache",
    "cache",
    "CacheStorage",
    "Code Cache",
    "GPUCache",
    "node_modules",
    ".git",
    "steamapps",
    "compatdata",
    "containers",
    "flatpak",
    "Trash",
    "wineprefixes",
    "pfx",
    "drive_c",
    "__pycache__",
}
_SKIP_FILES = re.compile(r"(\.sqlite.*|\.db|\.ldb|\.log|Secure Preferences|\.png|\.jpg|\.webp|\.so|\.pak)$")
_MAX_FILE = 8 * 1000 * 1000

# After the old home path, a character that cannot continue a user name: so
# /home/bob is rewritten in /home/bob/x and "/home/bob" but not in /home/bobby.
_BOUNDARY = rb"(?=[/\"'\s:;,=)\]}>|]|$)"


def _text_files(roots: Iterable[Path]) -> Iterable[Path]:
    for root in roots:
        if root.is_file():
            yield root
            continue
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d not in _SKIP_DIRS]
            for name in filenames:
                if not _SKIP_FILES.search(name):
                    yield Path(dirpath) / name


def rewrite_paths(ctx: RunContext, roots: list[Path], old_prefixes: list[str] | None = None) -> int:
    """Replace the old home path with the new one in text files under ``roots``. Returns files changed."""
    if old_prefixes is None:
        old_prefixes = old_home_paths(ctx.copy, ctx.system.home) if ctx.copy else []
    if not old_prefixes:
        return 0
    new = ctx.system.home.encode()
    patterns = [(p.encode(), re.compile(re.escape(p.encode()) + _BOUNDARY)) for p in old_prefixes]
    changed = 0
    for f in _text_files(r for r in roots if r.exists()):
        try:
            st = f.lstat()
            if not f.is_file() or f.is_symlink() or st.st_size > _MAX_FILE or st.st_size == 0:
                continue
            data = f.read_bytes()
        except OSError:
            continue
        if b"\0" in data[:8192] or not any(p in data for p, _r in patterns):
            continue
        out = data
        for _p, regex in patterns:
            out = regex.sub(new, out)
        if out == data:
            continue
        changed += 1
        if ctx.dry_run:
            continue
        tmp = f.with_name(f".{f.name}.distrohopper")
        try:
            tmp.write_bytes(out)
            os.chmod(tmp, st.st_mode & 0o7777)
            os.replace(tmp, f)
        except OSError:
            tmp.unlink(missing_ok=True)
    return changed


def _exec_tokens(line: str) -> list[str]:
    try:
        return shlex.split(line)
    except ValueError:
        return line.split()


def _command_of(desktop: Path) -> tuple[str, list[str]]:
    """(executable, its arguments) of a .desktop file, past ``env`` and its variables."""
    exec_line = next((line[5:] for line in read_text(desktop).splitlines() if line.startswith("Exec=")), "")
    tokens = _exec_tokens(exec_line)
    i = 0
    while i < len(tokens) and (tokens[i] == "env" or re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", tokens[i])):
        i += 1
    if i >= len(tokens):
        return "", []
    return tokens[i], tokens[i + 1 :]


def flatpak_app(exe: str, args: list[str]) -> str:
    """The app of ``flatpak run [options] APP``."""
    if os.path.basename(exe) != "flatpak" or "run" not in args:
        return ""
    return next((t for t in args[args.index("run") + 1 :] if not t.startswith("-")), "")


_DISTROBOX_VALUE_FLAGS = ("-a", "--additional-flags", "-e", "--exec")


def distrobox_container(exe: str, args: list[str]) -> str | None:
    """The container of ``distrobox enter``: "" if the entry does not use distrobox, None if it cannot be told.

    Containers of the administrator (--root) are not listed by the user: their entries are left alone.
    """
    name = os.path.basename(exe)
    if name == "distrobox" and args[:1] == ["enter"]:
        args = args[1:]
    elif name != "distrobox-enter":
        return ""
    i = 0
    while i < len(args):
        t = args[i]
        if t == "--":
            break
        if t in ("-r", "--root"):
            return None
        if t in ("-n", "--name"):
            return args[i + 1] if i + 1 < len(args) else None
        if t.startswith("--name="):
            return t.split("=", 1)[1]
        if t in _DISTROBOX_VALUE_FLAGS:
            i += 2
            continue
        if not t.startswith("-"):
            return t
        i += 1
    return "my-distrobox"  # what distrobox uses without a name


def steam_game_id(args: list[str]) -> int | None:
    for a in args:
        m = re.match(r"^steam://(?:rungameid|run)/(\d+)", a)
        if m:
            return int(m.group(1))
    return None


STEAM_ROOTS = (
    ".local/share/Steam",
    ".steam/steam",
    ".steam/debian-installation",
    ".var/app/com.valvesoftware.Steam/.local/share/Steam",
    ".var/app/com.valvesoftware.Steam/data/Steam",
)


def steam_libraries(home: Path) -> list[Path]:
    """The steamapps folders of every Steam library known here."""
    out: list[Path] = []
    for root in STEAM_ROOTS:
        apps = home / root / "steamapps"
        if not apps.is_dir():
            continue
        for lib in [apps] + [
            Path(p) / "steamapps" for p in re.findall(r'"path"\s+"([^"]+)"', read_text(apps / "libraryfolders.vdf"))
        ]:
            if lib.is_dir() and lib.resolve() not in {x.resolve() for x in out}:
                out.append(lib)
    return out


WAYDROID_DATA = Path("/var/lib/waydroid")


class ChecksModule(Module):
    id = "checks"
    group = Group.SYSTEM
    restore_order = 140

    def title(self) -> str:
        return _("Final checks")

    def description(self) -> str:
        return _(
            "Fixes the menu and autostart entries, brings back the wallpapers, checks for missing themes "
            "and fonts, and fixes the settings that point to the old address of your files."
        )

    def restore_inventory(self, ctx: RunContext, copy: CopyReader) -> Section | None:
        section = self.section()
        section.add(
            Item(
                "entries",
                _("Turn off menu and autostart entries that point to missing programs"),
                None,
                Default.ON,
                _("The entries are moved to the folder of replaced files, not deleted."),
            )
        )
        walls = ctx.lists / "wallpapers.json"
        if walls.is_file() and json.loads(walls.read_text() or "[]"):
            section.add(
                Item(
                    "wallpapers",
                    _("Bring back the wallpapers that were outside the home"),
                    None,
                    Default.ON,
                    _("They are copied to ~/.local/share/wallpapers/distrohopper."),
                )
            )
        section.add(Item("themes", _("Check for missing themes, icons and fonts"), None))
        old = old_home_paths(copy, ctx.system.home)
        if old:
            section.add(
                Item(
                    "paths",
                    _("Fix the settings that still point to the old address of your files"),
                    None,
                    Default.ON,
                    _("{old} becomes {new}").format(old=", ".join(old), new=ctx.system.home),
                )
            )
        section.add(
            Item(
                "localbin",
                _("Check the commands in ~/.local/bin"),
                None,
                Default.ON,
                _("Finds scripts whose interpreter is missing here (for example tools installed with pip)."),
            )
        )
        return section

    def restore_run(self, ctx: RunContext, items: list[str], copy: CopyReader) -> None:
        plan = ctx.state.get("plan")
        if "paths" in items:
            roots = []
            if plan is not None and plan.has_category("config"):
                roots += [ctx.home / p for p in (".config", ".local/share", ".local/state", ".local/bin")]
                roots += [ctx.home / r for r in plan.items("config") if r != "_base"]
            if plan is not None and plan.has_category("flatpak"):
                roots.append(ctx.home / ".var/app")
            if plan is not None and plan.has_category("games"):
                roots += [ctx.home / r / "config" for r in plan.items("games")]
                roots += [ctx.home / r / "steamapps/libraryfolders.vdf" for r in plan.items("games")]
                roots.append(ctx.home / ".local/share/lutris")
            n = rewrite_paths(ctx, roots)
            ctx.events.ok(
                ngettext(
                    "Address of your files fixed in {n} settings file",
                    "Address of your files fixed in {n} settings files",
                    n,
                ).format(n=n)
            )
        if "entries" in items:
            self._entries(ctx)
        if "wallpapers" in items:
            self._wallpapers(ctx)
        if "themes" in items and not ctx.dry_run:
            self._themes(ctx)
        if "localbin" in items and not ctx.dry_run:
            self._local_bin(ctx)

    def _entries(self, ctx: RunContext) -> None:
        moved: list[Path] = []
        adapted = 0
        src_id = (ctx.copy.manifest.get("source") or {}).get("distro_id", "") if ctx.copy else ""
        has_flatpak = bool(ctx.runner.which("flatpak"))
        installed = {a for a, _i in flatpak.installed_refs(ctx.runner)} if has_flatpak else set()
        containers: set[str] | None = None
        libraries: list[Path] | None = None
        apps_dir = ctx.home / ".local/share/applications"
        for folder in (ctx.home / ".config/autostart", apps_dir):
            entries = sorted(folder.rglob("*.desktop") if folder == apps_dir else folder.glob("*.desktop"))
            for f in entries:
                if f.is_symlink() or not f.is_file():
                    continue
                exe, args = _command_of(f)
                if not exe:
                    continue
                base = os.path.basename(exe)
                substitute = ""
                if not (os.access(exe, os.X_OK) if exe.startswith("/") else ctx.runner.which(exe)):
                    # The same command elsewhere: /usr/bin/foo of the old system is /usr/local/bin/foo here.
                    substitute = next(
                        (c for c in (base, base.removeprefix(f"{src_id}-")) if c != exe and ctx.runner.which(c)), ""
                    )
                    if not substitute:
                        moved.append(f)
                        self._move_entry(ctx, f)
                        continue
                app = flatpak_app(exe, args)
                usable = not app or app in installed
                box = distrobox_container(exe, args)
                if usable and box:
                    if containers is None:
                        from distrohopper.modules.containers import list_containers

                        containers = {c["name"] for c in list_containers(ctx)}
                    usable = box in containers
                game = steam_game_id(args) if base in ("steam", "xdg-open") else None
                if usable and game is not None and game < 2**32:  # larger ids are games added to Steam by hand
                    if libraries is None:
                        libraries = steam_libraries(ctx.home)
                    usable = any((lib / f"appmanifest_{game}.acf").is_file() for lib in libraries)
                if usable and base == "waydroid":
                    usable = WAYDROID_DATA.is_dir()
                if not usable:
                    moved.append(f)
                    self._move_entry(ctx, f)
                    continue
                if substitute:
                    adapted += 1
                    if not ctx.dry_run:
                        lines = read_text(f).splitlines(keepends=True)
                        for n, line in enumerate(lines):
                            if line.startswith(("Exec=", "TryExec=")):
                                lines[n] = line.replace(exe, substitute, 1)
                        f.write_text("".join(lines), encoding="utf-8")
        if adapted:
            ctx.events.ok(
                ngettext(
                    "{n} entry adapted to the commands of this system",
                    "{n} entries adapted to the commands of this system",
                    adapted,
                ).format(n=adapted)
            )
        if moved:
            ctx.events.warning(
                ngettext(
                    "{n} menu or autostart entry pointed to a missing program, container or game: "
                    "it was moved to {path}",
                    "{n} menu or autostart entries pointed to missing programs, containers or games: "
                    "they were moved to {path}",
                    len(moved),
                ).format(n=len(moved), path=ctx.backup_dir / "disabled-entries")
            )
            self._entries_gone(ctx, [f for f in moved if f.is_relative_to(apps_dir)], apps_dir)
        if not moved and not adapted:
            ctx.events.info(_("No entry to fix"))

    @staticmethod
    def _move_entry(ctx: RunContext, f: Path) -> None:
        if ctx.dry_run:
            return
        dest = ctx.backup_dir / "disabled-entries" / f.parent.relative_to(ctx.home)
        dest.mkdir(parents=True, exist_ok=True)
        shutil.move(str(f), str(dest / f.name))

    def _entries_gone(self, ctx: RunContext, gone: list[Path], apps_dir: Path) -> None:
        """The menu forgets the moved entries; a taskbar launcher pointing to one goes too."""
        if not gone:
            return
        if not ctx.dry_run and ctx.runner.which("update-desktop-database"):
            ctx.runner.run(["update-desktop-database", "-q", str(apps_dir)])
        names = {"-".join(f.relative_to(apps_dir).parts) for f in gone} | {str(f) for f in gone}
        if not plasma.drop_launchers(ctx.home, names, dry_run=True):
            return
        stop_plasma(ctx)  # Plasma keeps the launchers in memory and would write them back
        try:
            dropped = plasma.drop_launchers(ctx.home, names, ctx.dry_run)
        finally:
            restart_plasma(ctx)
        ctx.events.info(
            _("Taskbar: left out the apps whose menu entry was moved: {names}").format(names=", ".join(dropped))
        )

    def _wallpapers(self, ctx: RunContext) -> None:
        try:
            walls = json.loads((ctx.lists / "wallpapers.json").read_text())
        except (OSError, ValueError):
            return
        n = 0
        dest_dir = ctx.home / ".local/share/wallpapers/distrohopper"
        for w in walls:
            orig, copy_name = w.get("path", ""), w.get("file", "")
            src = ctx.lists / "wallpapers" / copy_name
            if not orig or os.path.exists(orig) or not src.is_file():
                continue
            dest = dest_dir / copy_name.split("-", 1)[-1]
            n += 1
            if ctx.dry_run:
                continue
            dest_dir.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dest)
            for cfg in (
                ctx.home / ".config/plasma-org.kde.plasma.desktop-appletsrc",
                ctx.home / ".config/kscreenlockerrc",
            ):
                if cfg.is_file():
                    cfg.write_text(read_text(cfg).replace(orig, str(dest)), encoding="utf-8")
            if ctx.runner.which("gsettings"):
                for schema, key in (
                    ("org.gnome.desktop.background", "picture-uri"),
                    ("org.gnome.desktop.background", "picture-uri-dark"),
                    ("org.gnome.desktop.screensaver", "picture-uri"),
                ):
                    if orig in ctx.runner.query(["gsettings", "get", schema, key]).out:
                        ctx.runner.run(["gsettings", "set", schema, key, f"file://{dest}"])
        if n:
            ctx.events.ok(ngettext("{n} wallpaper brought back", "{n} wallpapers brought back", n).format(n=n))

    def _themes(self, ctx: RunContext) -> None:
        home = ctx.home

        def ini(path: Path, key: str) -> str:
            m = re.search(rf"^{re.escape(key)}=(.*)$", read_text(path), re.M)
            return m.group(1).strip() if m else ""

        def present(kind: str, name: str) -> bool:
            places = {
                "icons": [home / ".local/share/icons", home / ".icons", Path("/usr/share/icons")],
                "lookandfeel": [home / ".local/share/plasma/look-and-feel", Path("/usr/share/plasma/look-and-feel")],
                "colors": [home / ".local/share/color-schemes", Path("/usr/share/color-schemes")],
                "plasma": [home / ".local/share/plasma/desktoptheme", Path("/usr/share/plasma/desktoptheme")],
                "gtk": [home / ".themes", home / ".local/share/themes", Path("/usr/share/themes")],
            }[kind]
            suffix = ".colors" if kind == "colors" else ""
            return any((p / f"{name}{suffix}").exists() for p in places)

        missing = []
        kdeglobals = home / ".config/kdeglobals"
        checks = [
            ("lookandfeel", ini(kdeglobals, "LookAndFeelPackage"), _("Plasma global theme {name}")),
            ("icons", ini(kdeglobals, "Theme"), _("icon theme {name}")),
            ("colors", ini(kdeglobals, "ColorScheme"), _("color scheme {name}")),
            ("icons", ini(home / ".config/kcminputrc", "cursorTheme"), _("cursor theme {name}")),
        ]
        plasmarc = read_text(home / ".config/plasmarc")
        m = re.search(r"^\[Theme\][^\[]*?^name=(.*)$", plasmarc, re.M | re.S)
        if m and m.group(1).strip() != "default":
            checks.append(("plasma", m.group(1).strip(), _("Plasma theme {name}")))
        for gtk in (home / ".config/gtk-3.0/settings.ini", home / ".config/gtk-4.0/settings.ini"):
            checks.append(("gtk", ini(gtk, "gtk-theme-name"), _("GTK theme {name}")))
        for kind, name, label in checks:
            text = label.format(name=name)
            if name and not present(kind, name) and text not in missing:
                missing.append(text)
        if ctx.runner.which("fc-list"):
            fonts = set()
            for line in read_text(kdeglobals).splitlines():
                if re.match(r"^(font|fixed|smallestReadableFont|toolBarFont|menuFont|activeFont)=", line):
                    fonts.add(line.split("=", 1)[1].split(",")[0])
            for prof in (home / ".local/share/konsole").glob("*.profile"):
                f = ini(prof, "Font")
                if f:
                    fonts.add(f.split(",")[0])
            gtk_font = ini(home / ".config/gtk-3.0/settings.ini", "gtk-font-name")
            if gtk_font:
                fonts.add(re.sub(r"\s[\d.]+$", "", gtk_font))
            for font in sorted(fonts):
                if font and not ctx.runner.query(["fc-list", font, "family"]).out.strip():
                    missing.append(_("font {name}").format(name=font))
        if missing:
            ctx.events.warning(
                _(
                    "Not installed here: {list}. Install them with the package manager or from the "
                    "desktop settings; meanwhile the defaults are used."
                ).format(list=", ".join(missing))
            )
        else:
            ctx.events.ok(_("Themes, icons and fonts are all here"))

    def _local_bin(self, ctx: RunContext) -> None:
        broken = []
        for f in sorted((ctx.home / ".local/bin").glob("*")):
            if f.is_symlink() and not f.exists():
                broken.append(f.name)
                continue
            if not f.is_file() or not os.access(f, os.X_OK):
                continue
            try:
                first = f.open("rb").readline(200).decode("utf-8", "replace")
            except OSError:
                continue
            if not first.startswith("#!"):
                continue
            interp = first[2:].strip().split(" ")[0]
            if interp.endswith("/env"):
                continue
            if interp and not os.access(interp, os.X_OK):
                broken.append(f.name)
        if broken:
            ctx.events.warning(
                _(
                    "In ~/.local/bin these commands point to an interpreter or a file that is not here: {names}. "
                    "Install them again (for example with pipx or uv)."
                ).format(names=", ".join(broken))
            )


MODULES = [ChecksModule()]
