"""The Plasma panel after a restore: taskbar launchers and applet icons that exist on this system.

The layout comes from the old system. Its taskbar can point to apps that were not brought over,
or that are here in another form (steam.desktop and the Flatpak com.valvesoftware.Steam.desktop),
and its menu button can use the logo of the old distribution. Plasma silently drops launchers
it cannot find and saves the shorter list, so the layout is fixed before Plasma starts again.
"""

from __future__ import annotations

import os
import re
import urllib.parse
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

APPLETSRC = ".config/plasma-org.kde.plasma.desktop-appletsrc"
TASK_PLUGINS = ("org.kde.plasma.taskmanager", "org.kde.plasma.icontasks")
MENU_PLUGINS = ("org.kde.plasma.kickoff", "org.kde.plasma.kicker", "org.kde.plasma.kickerdash")
FLATPAK_SYSTEM = Path("/var/lib/flatpak/exports/share")
_ICON_EXT = (".svg", ".svgz", ".png", ".xpm")
_APPLET = re.compile(r"^((?:\[Containments\]\[\d+\])(?:\[Applets\]\[\d+\])+)")
_SPLIT = re.compile(r"(?<!\\),")
_ACTIVITIES = re.compile(r"^(\[[^\]]*\]\\n)(.*)$", re.S)


def share_dirs(home: Path, env: dict[str, str]) -> list[Path]:
    """Data folders in the order the desktop reads them: the user's, the Flatpak exports, the system's."""
    out = [Path(env.get("XDG_DATA_HOME") or home / ".local/share"), home / ".local/share/flatpak/exports/share"]
    out.append(FLATPAK_SYSTEM)
    out += [Path(p) for p in (env.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share").split(":") if p]
    seen: list[Path] = []
    for p in out:
        if p not in seen:
            seen.append(p)
    return seen


def desktop_ids(dirs: Iterable[Path]) -> dict[str, Path]:
    """Menu entries by desktop id: applications/wine/foo.desktop is wine-foo.desktop. The first folder wins."""
    out: dict[str, Path] = {}
    for d in dirs:
        apps = d / "applications"
        if not apps.is_dir():
            continue
        for f in sorted(apps.rglob("*.desktop")):
            if f.exists():  # Flatpak exports are links, broken once the app is gone
                out.setdefault("-".join(f.relative_to(apps).parts), f)
    return out


def _stem(desktop_id: str) -> str:
    return desktop_id.removesuffix(".desktop")


def equivalent(desktop_id: str, ids: Iterable[str]) -> str:
    """The same app under another id: firefox.desktop and org.mozilla.firefox.desktop, in either direction.

    Only a plain name against the last part of a reverse-domain id, and only when one entry matches:
    org.gnome.Settings must not become waydroid.com.android.settings.
    """
    stem = _stem(desktop_id)
    plain = "." not in stem
    tail = stem.rsplit(".", 1)[-1].lower()
    found = []
    for other in ids:
        o = _stem(other)
        if ("." not in o) == plain:
            continue
        if (plain and o.rsplit(".", 1)[-1].lower() == tail) or (not plain and o.lower() == tail):
            found.append(other)
    return found[0] if len(found) == 1 else ""


def readable_name(desktop_id: str) -> str:
    return _stem(desktop_id).rsplit(".", 1)[-1]


class Icons:
    """Whether an icon name exists in some installed theme, in the pixmaps or as a file."""

    def __init__(self, home: Path, dirs: Iterable[Path]):
        self.bases = [home / ".icons", *(d / "icons" for d in dirs)]
        self.pixmaps = [d / "pixmaps" for d in dirs]
        self._leaves: list[Path] | None = None

    def leaves(self) -> list[Path]:
        """Folders that hold icons: theme/size/context or theme/context/size."""
        if self._leaves is None:
            self._leaves = []
            for base in self.bases:
                for depth in ("*/*", "*/*/*"):
                    self._leaves += [p for p in base.glob(depth) if p.is_dir()]
        return self._leaves

    def found(self, name: str) -> bool:
        if not name:
            return False
        if name.startswith("file://"):
            name = urllib.parse.unquote(name[7:])
        if name.startswith("/"):
            return os.path.exists(name)
        if "/" in name:
            return False
        for folder in [*self.pixmaps, *self.bases, *self.leaves()]:
            if any((folder / f"{name}{ext}").exists() for ext in _ICON_EXT):
                return True
        return False


@dataclass
class Changes:
    kept: int = 0
    renamed: list[tuple[str, str]] = field(default_factory=list)
    dropped: list[str] = field(default_factory=list)
    icons: list[tuple[str, str, str]] = field(default_factory=list)  # (plugin, old, new or "")

    def any(self) -> bool:
        return bool(self.renamed or self.dropped or self.icons)


def _plugins(lines: list[str]) -> dict[str, str]:
    """Applet group ([Containments][2][Applets][5]) -> plugin."""
    out: dict[str, str] = {}
    group = ""
    for line in lines:
        s = line.strip()
        if s.startswith("["):
            group = s
        elif s.startswith("plugin=") and _APPLET.fullmatch(group):
            out[group] = s[7:]
    return out


def _applet_of(group: str) -> str:
    m = _APPLET.match(group)
    return m.group(1) if m else ""


def icons_in_layout(home: Path) -> dict[str, str]:
    """plugin -> icon of the applets that set one, as this system has them before the restore."""
    path = home / APPLETSRC
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return {}
    plugins = _plugins(lines)
    out: dict[str, str] = {}
    group = ""
    for line in lines:
        s = line.strip()
        if s.startswith("["):
            group = s
        elif s.startswith("icon=") and group.endswith("[Configuration][General]"):
            plugin = plugins.get(_applet_of(group), "")
            if plugin:
                out.setdefault(plugin, s[5:])
    return out


def _from_old_home(path: str, old_homes: list[str], home: str) -> str:
    for old in old_homes:
        if path == old or path.startswith(old.rstrip("/") + "/"):
            return home + path[len(old.rstrip("/")) :]
    return path


def map_launcher(url: str, ids: dict[str, Path], old_homes: list[str], home: str) -> tuple[str, str]:
    """(launcher to keep or "", name of the app) for one taskbar launcher of the old system."""
    if url.startswith("preferred://") or not url.startswith(("applications:", "file:")):
        return url, ""
    if url.startswith("applications:"):
        did = url[len("applications:") :]
    else:
        path = _from_old_home(urllib.parse.unquote(urllib.parse.urlparse(url).path), old_homes, home)
        if "/applications/" not in path or not path.endswith(".desktop"):
            # Another file or folder pinned to the taskbar: kept where it still is.
            return ("file://" + urllib.parse.quote(path) if os.path.exists(path) else ""), os.path.basename(path)
        if os.path.exists(path) and path.startswith(home + "/"):
            return "file://" + urllib.parse.quote(path), readable_name(os.path.basename(path))
        # An exported entry (Flatpak of the system or of the user): by id, wherever it is here.
        did = "-".join(path.split("/applications/", 1)[1].split("/"))
    if did in ids:
        return f"applications:{did}", readable_name(did)
    other = equivalent(did, ids)
    return (f"applications:{other}" if other else ""), readable_name(did)


def _split_list(value: str) -> list[str]:
    return [v for v in _SPLIT.split(value) if v]


def fit_layout(
    home: Path, env: dict[str, str], old_homes: list[str], icons_here: dict[str, str], dry_run: bool = False
) -> Changes:
    """Make the restored layout point to apps and icons of this system. Returns what changed."""
    path = home / APPLETSRC
    changes = Changes()
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return changes
    lines = text.splitlines(keepends=True)
    plugins = _plugins([line.rstrip("\n") for line in lines])
    dirs = share_dirs(home, env)
    ids = desktop_ids(dirs)
    icons = Icons(home, dirs)
    out: list[str] = []
    group = ""
    for line in lines:
        s = line.strip()
        if s.startswith("["):
            group = s
            out.append(line)
            continue
        general = group.endswith("[Configuration][General]")
        plugin = plugins.get(_applet_of(group), "") if general else ""
        if s.startswith("launchers=") and plugin in TASK_PLUGINS:
            kept = []
            for item in _split_list(s[len("launchers=") :]):
                m = _ACTIVITIES.match(item)
                prefix, url = (m.group(1), m.group(2)) if m else ("", item)
                new, name = map_launcher(url, ids, old_homes, str(home))
                if not new:
                    changes.dropped.append(name or url)
                    continue
                if new != url:
                    changes.renamed.append((url, new))
                changes.kept += 1
                kept.append(prefix + new)
            out.append("launchers=" + ",".join(kept) + "\n")
            continue
        if s.startswith("icon=") and plugin and not icons.found(s[5:]):
            here = icons_here.get(plugin, "")
            here = here if here != s[5:] and icons.found(here) else ""
            changes.icons.append((plugin, s[5:], here))
            if here:
                out.append(f"icon={here}\n")
            continue  # without the line the applet uses its own icon
        out.append(line)
    if changes.any() and not dry_run:
        tmp = path.with_name(f".{path.name}.distrohopper")
        tmp.write_text("".join(out), encoding="utf-8")
        os.replace(tmp, path)
    return changes


def drop_launchers(home: Path, gone: set[str], dry_run: bool = False) -> list[str]:
    """Take out of the taskbars the launchers of the menu entries in ``gone`` (desktop ids or files)."""
    path = home / APPLETSRC
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return []
    plugins = _plugins(text.splitlines())
    dropped: list[str] = []
    out: list[str] = []
    group = ""
    for line in text.splitlines(keepends=True):
        s = line.strip()
        if s.startswith("["):
            group = s
        elif s.startswith("launchers=") and plugins.get(_applet_of(group), "") in TASK_PLUGINS:
            kept = []
            for item in _split_list(s[len("launchers=") :]):
                m = _ACTIVITIES.match(item)
                url = m.group(2) if m else item
                target = url[len("applications:") :] if url.startswith("applications:") else ""
                if url.startswith("file:"):
                    target = urllib.parse.unquote(urllib.parse.urlparse(url).path)
                if target and target in gone:
                    dropped.append(readable_name(os.path.basename(target)))
                else:
                    kept.append(item)
            if len(kept) != len(_split_list(s[len("launchers=") :])):
                line = "launchers=" + ",".join(kept) + "\n"
        out.append(line)
    if dropped and not dry_run:
        tmp = path.with_name(f".{path.name}.distrohopper")
        tmp.write_text("".join(out), encoding="utf-8")
        os.replace(tmp, path)
    return dropped
