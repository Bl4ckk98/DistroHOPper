"""The look of the desktop, kept apart from the other settings so that the new system can keep its own.

Theme, colors, icons, cursor and window borders live partly in files of their own (left out of
the restore) and partly as keys of files that hold other settings too: kdeglobals for KDE, dconf
for GNOME, Cinnamon and MATE, xfconf for Xfce, lxqt.conf for LXQt, qt5ct and qt6ct for Qt apps
outside KDE, settings.ini for GTK. For those, the values of this system are read before the
restore and written back after it; a key this system did not set is removed, so its default
applies again.
"""

from __future__ import annotations

import os
import re
import xml.etree.ElementTree as ET
from pathlib import Path

# Files and folders that hold only the look: the restore leaves those of this system.
LOOK_PATHS = (
    ".config/kdedefaults/",
    ".config/Kvantum/",
    ".config/ksplashrc",
    ".config/gtkrc",
    ".config/gtkrc-2.0",
    ".gtkrc-2.0",
    ".config/gtk-3.0/gtk.css",
    ".config/gtk-3.0/colors.css",
    ".config/gtk-4.0/gtk.css",
    ".config/gtk-4.0/gtk-dark.css",
    ".config/gtk-4.0/colors.css",
)

_GTK = [
    "gtk-theme-name",
    "gtk-icon-theme-name",
    "gtk-cursor-theme-name",
    "gtk-cursor-theme-size",
    "gtk-application-prefer-dark-theme",
]

# Keys of the look in files with other settings: file -> group -> keys.
LOOK_KEYS: dict[str, dict[str, list[str]]] = {
    ".config/kdeglobals": {
        "General": ["ColorScheme", "ColorSchemeHash", "AccentColor", "LastUsedCustomAccentColor", "shadeSortColumn"],
        "KDE": ["LookAndFeelPackage", "widgetStyle", "contrast"],
        "Icons": ["Theme"],
    },
    ".config/plasmarc": {"Theme": ["name"]},
    ".config/kcminputrc": {"Mouse": ["cursorTheme", "cursorSize"]},
    ".config/kwinrc": {"org.kde.kdecoration2": ["library", "theme"]},
    ".config/gtk-3.0/settings.ini": {"Settings": _GTK},
    ".config/gtk-4.0/settings.ini": {"Settings": _GTK},
    ".config/lxqt/lxqt.conf": {"General": ["theme", "icon_theme"], "Qt": ["style"]},
    ".config/lxqt/session.conf": {"Mouse": ["cursor_theme", "cursor_size"]},
    ".config/qt5ct/qt5ct.conf": {"Appearance": ["style", "icon_theme", "color_scheme_path", "custom_palette"]},
    ".config/qt6ct/qt6ct.conf": {"Appearance": ["style", "icon_theme", "color_scheme_path", "custom_palette"]},
    ".icons/default/index.theme": {"Icon Theme": ["Inherits"]},  # the cursor of X11 apps, on every desktop
    ".local/share/icons/default/index.theme": {"Icon Theme": ["Inherits"]},
}

# The same for Xfce, whose settings are XML files of xfconf: file -> property paths.
_XFCONF = ".config/xfce4/xfconf/xfce-perchannel-xml"
XFCONF_KEYS: dict[str, list[str]] = {
    f"{_XFCONF}/xsettings.xml": ["Net/ThemeName", "Net/IconThemeName", "Gtk/CursorThemeName", "Gtk/CursorThemeSize"],
    f"{_XFCONF}/xfwm4.xml": ["general/theme"],
}

# Whole groups that copy the colors of the scheme: kept together with the scheme.
LOOK_GROUPS = {".config/kdeglobals": re.compile(r"^(Colors:.*|ColorEffects:.*|WM)$")}

# The same for GNOME, in the settings loaded with "dconf load".
DCONF_KEYS = {
    "org/gnome/desktop/interface": {
        "gtk-theme",
        "icon-theme",
        "cursor-theme",
        "cursor-size",
        "color-scheme",
        "accent-color",
    },
    "org/gnome/desktop/wm/preferences": {"theme"},
    "org/gnome/shell/extensions/user-theme": {"name"},
    "org/cinnamon/desktop/interface": {"gtk-theme", "icon-theme", "cursor-theme", "cursor-size"},
    "org/cinnamon/desktop/wm/preferences": {"theme"},
    "org/cinnamon/theme": {"name"},
    "org/mate/interface": {"gtk-theme", "icon-theme", "gtk-color-scheme"},
    "org/mate/marco/general": {"theme"},
    "org/mate/peripherals-mouse": {"cursor-theme", "cursor-size"},
}

_HEADER = re.compile(r"^\[(.*)\]\s*$")


def key_name(line: str) -> str:
    """The name of the key on a line: Theme for Theme[$e]=breeze."""
    return re.split(r"[\[=]", line, maxsplit=1)[0].strip()


def groups_of(text: str) -> list[tuple[str, list[str]]]:
    """(group, lines) in file order; the lines before the first group belong to group ""."""
    out: list[tuple[str, list[str]]] = [("", [])]
    for line in text.splitlines():
        m = _HEADER.match(line)
        if m:
            out.append((m.group(1), [line]))
        else:
            out[-1][1].append(line)
    return out


def snapshot(home: Path) -> dict[str, dict[str, list[str]]]:
    """The lines of the look as this system has them: file -> group -> lines (a whole group: header too)."""
    out: dict[str, dict[str, list[str]]] = {}
    for rel in sorted(set(LOOK_KEYS) | set(LOOK_GROUPS)):
        try:
            text = (home / rel).read_text(encoding="utf-8", errors="replace")
        except OSError:
            out[rel] = {}
            continue
        keys, whole = LOOK_KEYS.get(rel, {}), LOOK_GROUPS.get(rel)
        found: dict[str, list[str]] = {}
        for group, lines in groups_of(text):
            if whole and whole.match(group):
                found[f"[{group}]"] = [line for line in lines if line.strip()]
            elif group in keys:
                kept = [line for line in lines[1:] if key_name(line) in keys[group]]
                if kept:
                    found[group] = kept
        out[rel] = found
    for rel, props in XFCONF_KEYS.items():
        out[rel] = _xfconf_values(home / rel, props)
    return out


def _xfconf_find(root: ET.Element, path: str) -> ET.Element | None:
    node: ET.Element | None = root
    for name in path.split("/"):
        node = (
            next((p for p in node if p.tag == "property" and p.get("name") == name), None) if node is not None else None
        )
    return node


def _xfconf_values(path: Path, props: list[str]) -> dict[str, list[str]]:
    """property path -> [type, value], for the properties this file sets."""
    try:
        root = ET.parse(path).getroot()
    except (OSError, ET.ParseError):
        return {}
    out = {}
    for prop in props:
        node = _xfconf_find(root, prop)
        if node is not None and node.get("value") is not None:
            out[prop] = [node.get("type") or "string", node.get("value") or ""]
    return out


def _xfconf_put_back(path: Path, props: list[str], saved: dict[str, list[str]], dry_run: bool) -> bool:
    """Set the properties this system had in a restored xfconf file and remove the others. True if it changed."""
    try:
        tree = ET.parse(path)
    except (OSError, ET.ParseError):
        return False  # nothing came from the copy: the file of this system is untouched
    root = tree.getroot()
    changed = False
    for prop in props:
        node = _xfconf_find(root, prop)
        parent_path, _sep, name = prop.rpartition("/")
        value = saved.get(prop)
        if value is None:
            parent = _xfconf_find(root, parent_path) if parent_path else root
            if node is not None and parent is not None:
                parent.remove(node)
                changed = True
            continue
        if node is None:
            parent = root
            for part in parent_path.split("/") if parent_path else []:
                child = _xfconf_find(parent, part)
                parent = (
                    child if child is not None else ET.SubElement(parent, "property", {"name": part, "type": "empty"})
                )
            node = ET.SubElement(parent, "property", {"name": name})
        if [node.get("type"), node.get("value")] != value:
            node.set("type", value[0])
            node.set("value", value[1])
            changed = True
    if changed and not dry_run:
        ET.indent(tree)
        tmp = path.with_name(f".{path.name}.distrohopper")
        text = '<?xml version="1.0" encoding="UTF-8"?>\n\n' + ET.tostring(root, "unicode") + "\n"
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, path)
    return changed


def put_back(home: Path, saved: dict[str, dict[str, list[str]]], dry_run: bool = False) -> list[str]:
    """Write the look of this system over the restored files. Returns the files changed."""
    changed = []
    for rel, groups in saved.items():
        path = home / rel
        if rel in XFCONF_KEYS:
            if _xfconf_put_back(path, XFCONF_KEYS[rel], groups, dry_run):
                changed.append(rel)
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue  # nothing came from the copy: the file of this system is untouched
        keys, whole = LOOK_KEYS.get(rel, {}), LOOK_GROUPS.get(rel)
        out: list[tuple[str, list[str]]] = []
        for group, lines in groups_of(text):
            if whole and whole.match(group):
                continue
            if group in keys:
                lines = [lines[0], *(line for line in lines[1:] if key_name(line) not in keys[group])]
                lines = insert_keys(lines, groups.get(group, []))
            out.append((group, lines))
        present = {g for g, _lines in out}
        for group in keys:
            if group not in present and groups.get(group):
                out.append((group, [f"[{group}]", *groups[group]]))
        for name, lines in groups.items():
            if name.startswith("["):
                out.append((name, lines))
        new = "\n".join(join_groups(out)) + "\n"
        if new == text or new.strip() == text.strip():
            continue
        changed.append(rel)
        if dry_run:
            continue
        tmp = path.with_name(f".{path.name}.distrohopper")
        tmp.write_text(new, encoding="utf-8")
        os.replace(tmp, path)
    return changed


def insert_keys(lines: list[str], extra: list[str]) -> list[str]:
    """Add ``extra`` after the last key of the group, before its trailing blank lines."""
    end = len(lines)
    while end > 1 and not lines[end - 1].strip():
        end -= 1
    return [*lines[:end], *extra, *lines[end:]]


def join_groups(blocks: list[tuple[str, list[str]]]) -> list[str]:
    """Join the groups with one blank line between them; a group left without keys goes."""
    out: list[str] = []
    for group, lines in blocks:
        body = [line for line in lines if line.strip()]
        if group and len(body) <= 1:
            continue
        if not group and not body:
            continue
        if out:
            out.append("")
        out += body
    return out


def without_dconf_look(text: str) -> str:
    """The dconf settings of the old system without its theme, icons and cursor."""
    out, keys = [], set()
    for line in text.splitlines():
        m = _HEADER.match(line)
        if m:
            keys = DCONF_KEYS.get(m.group(1), set())
        elif keys and line.split("=", 1)[0].strip() in keys:
            continue
        out.append(line)
    return "\n".join(out) + "\n"
