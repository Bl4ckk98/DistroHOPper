"""The look of the desktop, kept apart from the other settings so that the new system can keep its own.

Theme, colors, icons, cursor and window borders live partly in files of their own (left out of
the restore) and partly as keys of files that hold other settings too, such as kdeglobals. For
those, the values of this system are read before the restore and written back after it; a key
this system did not set is removed, so its default applies again.
"""

from __future__ import annotations

import os
import re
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
}

_HEADER = re.compile(r"^\[(.*)\]\s*$")


def _key(line: str) -> str:
    """The name of the key on a line: Theme for Theme[$e]=breeze."""
    return re.split(r"[\[=]", line, maxsplit=1)[0].strip()


def _blocks(text: str) -> list[tuple[str, list[str]]]:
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
        for group, lines in _blocks(text):
            if whole and whole.match(group):
                found[f"[{group}]"] = [line for line in lines if line.strip()]
            elif group in keys:
                kept = [line for line in lines[1:] if _key(line) in keys[group]]
                if kept:
                    found[group] = kept
        out[rel] = found
    return out


def put_back(home: Path, saved: dict[str, dict[str, list[str]]], dry_run: bool = False) -> list[str]:
    """Write the look of this system over the restored files. Returns the files changed."""
    changed = []
    for rel, groups in saved.items():
        path = home / rel
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue  # nothing came from the copy: the file of this system is untouched
        keys, whole = LOOK_KEYS.get(rel, {}), LOOK_GROUPS.get(rel)
        out: list[tuple[str, list[str]]] = []
        for group, lines in _blocks(text):
            if whole and whole.match(group):
                continue
            if group in keys:
                lines = [lines[0], *(line for line in lines[1:] if _key(line) not in keys[group])]
                lines = _insert(lines, groups.get(group, []))
            out.append((group, lines))
        present = {g for g, _lines in out}
        for group in keys:
            if group not in present and groups.get(group):
                out.append((group, [f"[{group}]", *groups[group]]))
        for name, lines in groups.items():
            if name.startswith("["):
                out.append((name, lines))
        new = "\n".join(_tidy(out)) + "\n"
        if new == text or new.strip() == text.strip():
            continue
        changed.append(rel)
        if dry_run:
            continue
        tmp = path.with_name(f".{path.name}.distrohopper")
        tmp.write_text(new, encoding="utf-8")
        os.replace(tmp, path)
    return changed


def _insert(lines: list[str], extra: list[str]) -> list[str]:
    """Add ``extra`` after the last key of the group, before its trailing blank lines."""
    end = len(lines)
    while end > 1 and not lines[end - 1].strip():
        end -= 1
    return [*lines[:end], *extra, *lines[end:]]


def _tidy(blocks: list[tuple[str, list[str]]]) -> list[str]:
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
