"""The knowledge base: data that describes the Linux world, kept out of the code.

Every table is a TOML file in this package. Users extend them with files of
the same name in ``~/.config/distrohopper/knowledge``: lists are joined,
single values are replaced, and package entries from the user win.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import cached_property
from importlib import resources
from pathlib import Path
from typing import Any

from distrohopper.core import tomlio

_FILES = ("packages", "tools", "profiles", "excludes", "system")


@dataclass
class Profile:
    name: str
    commands: list[str]
    flatpak: str
    native: str
    flatpak_path: str
    snap: str = ""


@dataclass
class KnowledgeBase:
    data: dict[str, dict[str, Any]] = field(default_factory=dict)

    @classmethod
    def load(cls, user_dir: Path | None = None) -> KnowledgeBase:
        data: dict[str, dict[str, Any]] = {}
        for name in _FILES:
            text = (resources.files("distrohopper.knowledge") / f"{name}.toml").read_text(encoding="utf-8")
            data[name] = tomlio.loads(text)
            if user_dir is not None:
                extra = user_dir / f"{name}.toml"
                if extra.is_file():
                    try:
                        _merge(data[name], tomlio.load(extra))
                    except (OSError, ValueError):
                        pass
        return cls(data)

    # ------------------------------------------------------------ packages

    def map_package(self, src_family: str, dst_family: str, name: str) -> str:
        """Name of ``name`` (a package of ``src_family``) in ``dst_family``.

        Unknown names keep their spelling: most packages are called the same
        everywhere. An "aur:" prefix means the package exists only in the AUR.
        """
        if src_family == dst_family:
            return name
        for entry in reversed(self.data["packages"].get("package", [])):
            if entry.get(src_family) == name:
                return entry.get(dst_family, name)
        return name

    def tool_commands(self) -> list[str]:
        return [t["command"] for t in self.data["tools"].get("tool", []) if t.get("command")]

    def tool_package(self, command: str, family: str) -> str:
        for entry in reversed(self.data["tools"].get("tool", [])):
            if entry.get("command") == command:
                return _tool_package(entry, family)
        return command

    def tool_for_package(self, family: str, name: str) -> str:
        """The command of the tool that package ``name`` of ``family`` provides, or ""."""
        for entry in reversed(self.data["tools"].get("tool", [])):
            if entry.get("command") and _tool_package(entry, family) == name:
                return entry["command"]
        return ""

    def tool_brew(self, command: str) -> str:
        """The Homebrew formula of a terminal tool, or "" when the tool is not meant to come from Homebrew."""
        for entry in reversed(self.data["tools"].get("tool", [])):
            if entry.get("command") == command:
                return str(entry.get("brew", ""))
        return ""

    def brew_command(self, formula: str) -> str:
        """The command a Homebrew formula provides (the formula name when the table does not say)."""
        short = formula.rsplit("/", 1)[-1]
        for entry in reversed(self.data["tools"].get("tool", [])):
            if entry.get("brew") == short and entry.get("command"):
                return entry["command"]
        return short

    def library_packages(self, soname: str, family: str) -> list[str]:
        """Packages that provide the library ``soname`` in ``family``, in order of preference."""
        for entry in reversed(self.data["tools"].get("library", [])):
            if entry.get("soname") == soname:
                value = entry.get(family, [])
                return [value] if isinstance(value, str) else list(value)
        return []

    # ------------------------------------------------------------ profiles

    @cached_property
    def profiles(self) -> list[Profile]:
        out = []
        for p in self.data["profiles"].get("profile", []):
            try:
                out.append(
                    Profile(
                        p["name"],
                        list(p.get("commands", [])),
                        p["flatpak"],
                        p["native"],
                        p["flatpak_path"],
                        p.get("snap", ""),
                    )
                )
            except KeyError:
                continue
        return out

    # ------------------------------------------------------------ excludes and system

    def excludes(self, name: str) -> list[str]:
        return list(self.data["excludes"].get(name, []))

    def system(self, name: str) -> Any:
        return self.data["system"].get(name)

    def regex(self, name: str) -> re.Pattern[str]:
        return re.compile(self.data["system"].get(name) or "^$")


def _tool_package(entry: dict[str, Any], family: str) -> str:
    return str(entry.get(family) or entry.get("package") or entry.get("command", ""))


def _merge(base: dict[str, Any], extra: dict[str, Any]) -> None:
    for key, value in extra.items():
        if isinstance(value, list) and isinstance(base.get(key), list):
            base[key] = base[key] + value
        elif isinstance(value, dict) and isinstance(base.get(key), dict):
            _merge(base[key], value)
        else:
            base[key] = value
