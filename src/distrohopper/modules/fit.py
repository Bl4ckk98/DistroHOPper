"""Settings of the old desktop that name an app, a program or an icon, made to fit this system.

Every desktop keeps them in its own place: KDE in kdeglobals, GNOME, Cinnamon, MATE and Budgie
in dconf, Xfce in helpers.rc and xfconf, LXQt in its .conf files, the Cinnamon applets in JSON.
The problem is the same everywhere: the old system can name a terminal, a browser, an editor,
a pinned app or a menu icon that is not here. Left as they are, the apps that run in a terminal
fail to start ("Terminal ptyxis not found"), pinned apps vanish and the menu button loses its
icon. Each one gives way to what this system has, or to the desktop's own default.

The Plasma panel has a format of its own: see plasma.py.
"""

from __future__ import annotations

import ast
import json
import os
import re
import shlex
import shutil
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

from distrohopper.modules import look, plasma


@dataclass(frozen=True)
class Change:
    kind: str  # "app", "pinned", "icon" or "variable"
    what: str  # app: terminal, browser, file manager, mail; variable: its name
    old: str
    new: str = ""  # what is used now; "" for the desktop's own default, or nothing


class Here:
    """What this system has: menu entries, programs on the PATH, icons."""

    def __init__(self, home: Path, env: dict[str, str]):
        self.home, self.env = home, env
        self.dirs = plasma.share_dirs(home, env)
        self.ids = plasma.desktop_ids(self.dirs)
        self.icons = plasma.Icons(home, self.dirs)

    def program(self, name: str) -> bool:
        if "/" in name:
            return os.access(name, os.X_OK) and not os.path.isdir(name)
        return bool(shutil.which(name, path=self.env.get("PATH") or os.defpath))

    def command(self, command: str) -> bool:
        """The command line can run here: its program exists and so does the Flatpak it runs, if any."""
        words = _words(command)
        if not words:
            return True
        if not self.program(words[0]):
            return False
        app = _flatpak_app(words)
        return not app or f"{app}.desktop" in self.ids

    def entry(self, value: str) -> bool:
        """A menu entry by desktop id (with or without .desktop) or by file."""
        if value.startswith("/"):
            return os.path.isfile(value)
        return (value if value.endswith(".desktop") else f"{value}.desktop") in self.ids

    def app_id(self, desktop_id: str) -> str:
        """The desktop id itself if the app is here, the id of the same app in another form, or ""."""
        return desktop_id if desktop_id in self.ids else plasma.equivalent(desktop_id, self.ids)

    def xfce_helper(self, name: str) -> bool:
        """An Xfce helper (helpers.rc) whose program is here."""
        for d in self.dirs:
            f = d / "xfce4/helpers" / f"{name}.desktop"
            if not f.is_file():
                continue
            keys = dict(line.split("=", 1) for line in f.read_text(errors="replace").splitlines() if "=" in line)
            binaries = [b for b in keys.get("X-XFCE-Binaries", "").split(";") if b]
            if binaries:
                return any(self.program(b) for b in binaries)
            commands = [c for c in keys.get("X-XFCE-Commands", "").split(";") if c]
            return any(self.command(c) for c in commands) if commands else True
        return False

    def icon(self, name: str) -> bool:
        return self.icons.found(name)


def _words(command: str) -> list[str]:
    try:
        return shlex.split(command)
    except ValueError:
        return command.split()


def _flatpak_app(words: list[str]) -> str:
    """The app of "flatpak run [options] org.example.App", or ""."""
    if not words or os.path.basename(words[0]) != "flatpak" or "run" not in words:
        return ""
    return next((w for w in words[words.index("run") + 1 :] if not w.startswith("-")), "")


def program_name(command: str) -> str:
    words = _words(command)
    if not words:
        return command
    return plasma.readable_name(_flatpak_app(words)) or os.path.basename(words[0])


def _atomic_write(path: Path, text: str) -> None:
    tmp = path.with_name(f".{path.name}.distrohopper")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


# ---------------------------------------------------------------- default apps in settings files


@dataclass(frozen=True)
class Setting:
    """Keys of a settings file that together name one app.

    kind of a key: "command" (a command line), "entry" (a menu entry), "browser" (KDE: a menu
    entry, or a command after "!"), "helper" (an Xfce helper).
    """

    file: str
    group: str  # "" for the keys before the first group
    keys: tuple[tuple[str, str], ...]
    what: str


SETTINGS = (
    Setting(
        ".config/kdeglobals", "General", (("TerminalApplication", "command"), ("TerminalService", "entry")), "terminal"
    ),
    Setting(".config/kdeglobals", "General", (("BrowserApplication", "browser"),), "browser"),
    Setting(".config/xfce4/helpers.rc", "", (("TerminalEmulator", "helper"),), "terminal"),
    Setting(".config/xfce4/helpers.rc", "", (("WebBrowser", "helper"),), "browser"),
    Setting(".config/xfce4/helpers.rc", "", (("FileManager", "helper"),), "file manager"),
    Setting(".config/xfce4/helpers.rc", "", (("MailReader", "helper"),), "mail"),
    Setting(".config/lxqt/session.conf", "Environment", (("TERM", "command"),), "terminal"),
    Setting(".config/lxqt/session.conf", "Environment", (("BROWSER", "command"),), "browser"),
)


def _value(line: str) -> str:
    return line.split("=", 1)[1].strip()


def _usable(kind: str, value: str, here: Here) -> bool:
    if not value:
        return True
    if kind == "command":
        return here.command(value)
    if kind == "helper":
        return here.xfce_helper(value)
    if kind == "browser" and value.startswith("!"):
        return here.command(value[1:])
    return here.entry(value)


def _app_name(setting: Setting, lines: dict[str, str]) -> str:
    for key, kind in setting.keys:
        value = _value(lines[key]) if key in lines else ""
        if not value:
            continue
        if kind == "command" or value.startswith("!"):
            return program_name(value.lstrip("!"))
        return plasma.readable_name(os.path.basename(value))
    return ""


def _keys_in(path: Path) -> dict[str, dict[str, str]]:
    """group -> key -> line, for the keys SETTINGS names in this file."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return {}
    out: dict[str, dict[str, str]] = {}
    for group, lines in look.groups_of(text):
        for line in lines[1:] if group else lines:
            if "=" in line and not line.lstrip().startswith(("#", ";")):
                out.setdefault(group, {}).setdefault(look.key_name(line), line)
    return out


def default_apps(home: Path) -> dict[str, dict[str, dict[str, str]]]:
    """The lines that name the default apps, as this system has them: file -> group -> key -> line."""
    out: dict[str, dict[str, dict[str, str]]] = {}
    for s in SETTINGS:
        found = _keys_in(home / s.file).get(s.group, {})
        for key, _kind in s.keys:
            if key in found:
                out.setdefault(s.file, {}).setdefault(s.group, {})[key] = found[key]
    return out


def fit_default_apps(here: Here, saved: dict[str, dict[str, dict[str, str]]], dry_run: bool = False) -> list[Change]:
    """Default apps of the copy that are not here give way to the ones this system named before the
    restore (``saved``, from default_apps), or to the desktop's own default."""
    changes: list[Change] = []
    edits: dict[str, dict[str, tuple[set[str], list[str]]]] = {}  # file -> group -> (keys to drop, lines to add)
    for s in SETTINGS:
        restored = _keys_in(here.home / s.file).get(s.group, {})
        old = {k: restored[k] for k, _kind in s.keys if k in restored}
        if all(_usable(kind, _value(old[k]), here) for k, kind in s.keys if k in old):
            continue
        mine = saved.get(s.file, {}).get(s.group, {})
        mine = {k: mine[k] for k, _kind in s.keys if k in mine}
        if not all(_usable(kind, _value(mine[k]), here) for k, kind in s.keys if k in mine):
            mine = {}
        drop, add = edits.setdefault(s.file, {}).setdefault(s.group, (set(), []))
        drop.update(k for k, _kind in s.keys)
        add += mine.values()
        changes.append(Change("app", s.what, _app_name(s, old), _app_name(s, mine)))
    if not dry_run:
        for rel, groups in edits.items():
            _edit_ini(here.home / rel, groups)
    return changes


def _edit_ini(path: Path, groups: dict[str, tuple[set[str], list[str]]]) -> None:
    text = path.read_text(encoding="utf-8", errors="replace")
    out: list[tuple[str, list[str]]] = []
    done = set()
    for group, lines in look.groups_of(text):
        if group in groups:
            drop, add = groups[group]
            head = lines[:1] if group else []
            body = lines[1:] if group else lines
            lines = look.insert_keys([*head, *(x for x in body if look.key_name(x) not in drop)], add)
            done.add(group)
        out.append((group, lines))
    for group, (_drop, add) in groups.items():
        if group not in done and add:
            out.append((group, [f"[{group}]", *add]))
    _atomic_write(path, "\n".join(look.join_groups(out)) + "\n")


# ---------------------------------------------------------------- dconf: GNOME, Cinnamon, MATE, Budgie

# Groups that name the terminal or the browser with a command: dropped whole when it is not here,
# so this system keeps its own.
DCONF_APPS = {
    "org/gnome/desktop/applications/terminal": "terminal",
    "org/cinnamon/desktop/applications/terminal": "terminal",
    "org/cinnamon/desktop/default-applications/terminal": "terminal",
    "org/mate/desktop/applications/terminal": "terminal",
    "org/mate/desktop/applications/browser": "browser",
}
# Lists of pinned apps by desktop id (the dash of GNOME, the favorites of Cinnamon, Budgie's dock).
DCONF_PINNED = (
    (re.compile(r"^org/gnome/shell$"), "favorite-apps"),
    (re.compile(r"^org/cinnamon$"), "favorite-apps"),
    (re.compile(r"^com/solus-project/budgie-panel/instance/icon-tasklist/.*$"), "pinned-launchers"),
)
# Icons of menu buttons.
DCONF_ICONS = ((re.compile(r"^com/solus-project/budgie-panel/instance/budgie-menu/.*$"), "menu-icon"),)


def _gvariant_strings(value: str) -> list[str] | None:
    """The strings of a dconf value ('a' or ['a', 'b']); None for any other value."""
    value = value.strip()
    if value.startswith("@as "):
        value = value[4:]
    try:
        parsed = ast.literal_eval(value)
    except (ValueError, SyntaxError):
        return None
    if isinstance(parsed, str):
        return [parsed]
    if isinstance(parsed, list) and all(isinstance(x, str) for x in parsed):
        return parsed
    return None


def _gvariant(strings: list[str]) -> str:
    quoted = ["'" + s.replace("\\", "\\\\").replace("'", "\\'") + "'" for s in strings]
    return "[" + ", ".join(quoted) + "]" if quoted else "@as []"


def fit_pinned(ids: list[str], here: Here) -> tuple[list[str], list[Change]]:
    """Pinned apps by desktop id: the same app in another form takes its place, a missing one goes."""
    kept: list[str] = []
    changes: list[Change] = []
    for did in ids:
        new = here.app_id(did)
        if new and new not in kept:
            kept.append(new)
        if new != did:
            changes.append(Change("pinned", "", plasma.readable_name(did), plasma.readable_name(new) if new else ""))
    return kept, changes


def fit_dconf(text: str, here: Here) -> tuple[str, list[Change]]:
    """The dconf settings of the old system, before "dconf load", fitted to this system."""
    blocks = look.groups_of(text)
    out: list[str] = []
    changes: list[Change] = []
    for group, lines in blocks:
        body = lines[1:] if group else lines
        what = DCONF_APPS.get(group)
        if what:
            values = {look.key_name(x): x.split("=", 1)[1] for x in body if "=" in x}
            command = (_gvariant_strings(values.get("exec", "")) or [""])[0]
            if command and not here.command(command):
                changes.append(Change("app", what, program_name(command)))
                continue  # this system keeps its own
        pinned = next((key for rx, key in DCONF_PINNED if rx.match(group)), "")
        icon_key = next((key for rx, key in DCONF_ICONS if rx.match(group)), "")
        new_body = []
        for line in body:
            key = look.key_name(line) if "=" in line else ""
            if key and key == pinned:
                ids = _gvariant_strings(line.split("=", 1)[1])
                kept, found = fit_pinned(ids, here) if ids is not None else ([], [])
                if found:
                    changes += found
                    line = f"{key}={_gvariant(kept)}"
            elif key and key == icon_key:
                names = _gvariant_strings(line.split("=", 1)[1]) or [""]
                if names[0] and not here.icon(names[0]):
                    changes.append(Change("icon", "", names[0]))
                    continue
            new_body.append(line)
        if out and group:
            out.append("")
        out += ([lines[0]] if group else []) + [x for x in new_body if x.strip()]
    return "\n".join(out) + "\n", changes


# ---------------------------------------------------------------- panels: Cinnamon, LXQt, Xfce

# Cinnamon applets keep their settings in JSON, one file per instance: key -> what it holds.
CINNAMON_SPICES = (".config/cinnamon/spices", ".cinnamon/configs")
CINNAMON_KEYS = {
    "panel-launchers@cinnamon.org": ("launcherList", "pinned"),
    "grouped-window-list@cinnamon.org": ("pinned-apps", "pinned"),
    "menu@cinnamon.org": ("menu-icon", "icon"),
}
LXQT_PANEL = ".config/lxqt/panel.conf"
XFCE_PANEL = ".config/xfce4/xfconf/xfce-perchannel-xml/xfce4-panel.xml"
XFCE_MENUS = ("whiskermenu", "applicationsmenu")


def _fit_cinnamon(here: Here, dry_run: bool) -> list[Change]:
    changes: list[Change] = []
    for root in CINNAMON_SPICES:
        for applet, (key, kind) in CINNAMON_KEYS.items():
            for f in sorted((here.home / root / applet).glob("*.json")):
                try:
                    data = json.loads(f.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                entry = data.get(key) if isinstance(data, dict) else None
                if not isinstance(entry, dict):
                    continue
                value = entry.get("value")
                if kind == "pinned" and isinstance(value, list) and all(isinstance(x, str) for x in value):
                    kept, found = fit_pinned(value, here)
                    if not found:
                        continue
                    changes += found
                    entry["value"] = kept
                elif (
                    kind == "icon"
                    and isinstance(value, str)
                    and value not in ("", entry.get("default"))
                    and not here.icon(value)
                ):
                    changes.append(Change("icon", "", value))
                    entry["value"] = entry.get("default", "")
                else:
                    continue
                if not dry_run:
                    _atomic_write(f, json.dumps(data, indent=4) + "\n")
    return changes


def _lxqt_desktop_file(path: str, here: Here) -> tuple[str, str]:
    """(file to keep or "", name of the app) for a quick launch button."""
    if os.path.exists(path):
        return path, ""
    did = (
        "-".join(path.split("/applications/", 1)[1].split("/")) if "/applications/" in path else os.path.basename(path)
    )
    new = here.app_id(did)
    return (str(here.ids[new]) if new else ""), plasma.readable_name(did)


def _fit_lxqt(here: Here, dry_run: bool) -> list[Change]:
    path = here.home / LXQT_PANEL
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    changes: list[Change] = []
    out: list[tuple[str, list[str]]] = []
    app_line = re.compile(r"^apps\\(\d+)\\desktop=(.*)$")
    for group, lines in look.groups_of(text):
        body = lines[1:] if group else lines
        kind = next((_value(x) for x in body if look.key_name(x) == "type"), "")
        if kind == "quicklaunch":
            apps = [m.group(2).strip() for x in body if (m := app_line.match(x.strip()))]
            kept = []
            for app in apps:
                new, name = _lxqt_desktop_file(app, here)
                if new and new not in kept:
                    kept.append(new)
                if new != app:
                    changes.append(
                        Change("pinned", "", name, plasma.readable_name(os.path.basename(new)) if new else "")
                    )
            if kept != apps:
                rest = [x for x in body if not x.strip().startswith("apps\\")]
                numbered = [f"apps\\{i}\\desktop={p}" for i, p in enumerate(kept, 1)]
                body = [*rest, *numbered, f"apps\\size={len(kept)}"]
        elif kind == "mainmenu":
            icon = next((_value(x) for x in body if look.key_name(x) == "icon"), "")
            if icon and not here.icon(icon):
                changes.append(Change("icon", "", icon))
                body = [x for x in body if look.key_name(x) not in ("icon", "ownIcon")] + ["ownIcon=false"]
        out.append((group, ([lines[0]] if group else []) + body))
    if changes and not dry_run:
        _atomic_write(path, "\n".join(look.join_groups(out)) + "\n")
    return changes


def _fit_xfce(here: Here, dry_run: bool) -> list[Change]:
    changes: list[Change] = []
    path = here.home / XFCE_PANEL
    try:
        tree = ET.parse(path)
    except (OSError, ET.ParseError):
        tree = None
    if tree is not None:
        plugins = next((p for p in tree.getroot() if p.get("name") == "plugins"), None)
        for plugin in list(plugins) if plugins is not None else []:
            if plugin.get("value") not in XFCE_MENUS:
                continue
            for prop in list(plugin):
                if prop.get("name") == "button-icon" and not here.icon(prop.get("value") or ""):
                    changes.append(Change("icon", "", prop.get("value") or ""))
                    plugin.remove(prop)
        if changes and not dry_run:
            ET.indent(tree)
            _atomic_write(
                path, '<?xml version="1.0" encoding="UTF-8"?>\n\n' + ET.tostring(tree.getroot(), "unicode") + "\n"
            )
    # Older Whisker Menu versions keep their settings in a file of their own.
    for rc in sorted((here.home / ".config/xfce4/panel").glob("whiskermenu-*.rc")):
        text = rc.read_text(encoding="utf-8", errors="replace")
        lines = text.splitlines()
        icon = next((_value(x) for x in lines if look.key_name(x) == "button-icon"), "")
        if icon and not here.icon(icon):
            changes.append(Change("icon", "", icon))
            if not dry_run:
                _atomic_write(rc, "\n".join(x for x in lines if look.key_name(x) != "button-icon") + "\n")
    return changes


def fit_panels(here: Here, dry_run: bool = False) -> list[Change]:
    """Pinned apps and menu icons of the Cinnamon, LXQt and Xfce panels."""
    return [*_fit_cinnamon(here, dry_run), *_fit_lxqt(here, dry_run), *_fit_xfce(here, dry_run)]


# ---------------------------------------------------------------- variables that name a program

# Variables whose value is a program to run: with a program that is not here, git, sudoedit,
# man and the apps that open a terminal or a browser fail.
PROGRAM_VARIABLES = ("EDITOR", "VISUAL", "SUDO_EDITOR", "GIT_EDITOR", "PAGER", "MANPAGER", "TERMINAL", "BROWSER")
_ASSIGN = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$")


def missing_program(line: str, here: Here) -> tuple[str, str]:
    """(variable, program) when the line sets a program variable to a program that is not here."""
    m = _ASSIGN.match(line)
    if not m or m.group(1) not in PROGRAM_VARIABLES:
        return "", ""
    value = m.group(2).strip("\"'")
    if not value or "$" in value or "`" in value:
        return "", ""
    first = value.split(":")[0] if m.group(1) == "BROWSER" else value  # BROWSER may list several
    if here.command(first):
        return "", ""
    return m.group(1), program_name(first)


def fit_environment_d(here: Here, dry_run: bool = False) -> list[Change]:
    """~/.config/environment.d: lines that set a program variable to a missing program are turned into comments."""
    changes: list[Change] = []
    for f in sorted((here.home / ".config/environment.d").glob("*.conf")):
        try:
            lines = f.read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeDecodeError):
            continue
        out = []
        for line in lines:
            var, program = missing_program(line, here)
            if var:
                changes.append(Change("variable", var, program))
                line = f"# {line}  # DistroHOPper: {program} is not on this system"
            out.append(line)
        if out != lines and not dry_run:
            _atomic_write(f, "\n".join(out) + "\n")
    return changes
