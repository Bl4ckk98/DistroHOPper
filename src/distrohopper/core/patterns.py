"""Exclusion patterns, written once in rsync syntax and used everywhere.

Syntax (relative to the home):

* ``/x/``  the folder ``x`` at the top (anchored); ``/x`` also a file
* ``x/``   any folder named ``x``
* ``x``    any file or folder named ``x``
* wildcards ``*`` and ``?`` inside a name, ``**`` across folders

The same list feeds rsync (``--exclude-from``), restic (``--exclude-file``,
translated to absolute patterns) and the Python tree walker.
"""

from __future__ import annotations

import fnmatch
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path


@dataclass(frozen=True)
class _Rule:
    regex: re.Pattern[str]
    dirs_only: bool


def _translate(pattern: str) -> _Rule:
    dirs_only = pattern.endswith("/")
    body = pattern.rstrip("/")
    anchored = body.startswith("/")
    body = body.lstrip("/")
    parts = []
    i = 0
    while i < len(body):
        if body.startswith("**", i):
            parts.append(".*")
            i += 2
        elif body[i] == "*":
            parts.append("[^/]*")
            i += 1
        elif body[i] == "?":
            parts.append("[^/]")
            i += 1
        elif body[i] == "[":
            end = body.find("]", i)
            if end < 0:
                parts.append(re.escape(body[i]))
                i += 1
            else:
                parts.append(fnmatch.translate(body[i : end + 1])[4:-3])
                i = end + 1
        else:
            parts.append(re.escape(body[i]))
            i += 1
    core = "".join(parts)
    prefix = "^" if anchored else "^(?:.*/)?"
    return _Rule(re.compile(prefix + core + "$"), dirs_only)


@lru_cache(maxsize=4096)
def _rule(pattern: str) -> _Rule:
    return _translate(pattern)


class Matcher:
    def __init__(self, patterns: list[str]):
        self.patterns = [p for p in (x.strip() for x in patterns) if p and not p.startswith("#")]
        self.rules = [_rule(p) for p in self.patterns]

    def excluded(self, relpath: str, is_dir: bool) -> bool:
        """``relpath`` is relative to the home, without a leading slash."""
        rel = relpath.strip("/")
        for rule in self.rules:
            if rule.dirs_only and not is_dir:
                continue
            if rule.regex.match(rel):
                return True
        return False

    def leaves_out(self, relpath: str, home: Path) -> bool:
        """True if nothing of ``relpath`` gets copied: it or a folder that holds it is excluded."""
        parts = relpath.strip("/").split("/")
        for n in range(1, len(parts) + 1):
            rel = "/".join(parts[:n])
            path = home / rel
            if self.excluded(rel, n < len(parts) or (path.is_dir() and not path.is_symlink())):
                return True
        return False


def to_restic(patterns: list[str], base: str) -> list[str]:
    """restic patterns for a tree whose home is at ``base`` (absolute path)."""
    out = []
    base = base.rstrip("/")
    for p in patterns:
        p = p.strip()
        if not p or p.startswith("#"):
            continue
        body = p.rstrip("/")
        if body.startswith("/"):
            out.append(base + body)
        else:
            # Match only below the selected home, never an ancestor such as
            # /mnt/cache/user-home, which would exclude the entire selection.
            out.append(f"{base}/**/{body}")
    return out


def rsync_rules(roots: list[str], excludes: list[str], extra_excludes: list[str] = ()) -> list[str]:
    """rsync filter rules that copy only ``roots`` (relative paths) from the home, minus ``excludes``.

    Everything else is excluded, so ``--delete-excluded`` also removes from the
    copy what the user deselected since the last run.
    """
    rules = [f"- {p}" for p in [*extra_excludes, *excludes] if p.strip()]
    parents: list[str] = []
    for root in roots:
        root = root.strip("/")
        if not root:
            continue
        rules.append(f"+ /{_escape(root)}")
        rules.append(f"+ /{_escape(root)}/***")
        parts = root.split("/")[:-1]
        for i in range(1, len(parts) + 1):
            parent = "/".join(parts[:i])
            if parent not in parents:
                parents.append(parent)
    for parent in parents:
        rules.append(f"+ /{_escape(parent)}/")
    for parent in sorted(parents, key=lambda p: -p.count("/")):
        rules.append(f"- /{_escape(parent)}/*")
    rules.append("- /*")
    return rules


def _escape(path: str) -> str:
    """Escape wildcard characters in a literal path for rsync."""
    return re.sub(r"([*?\[\]\\])", r"\\\1", path)
