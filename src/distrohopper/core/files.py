"""Small file helpers used everywhere: atomic writes, JSON, safe key=value parsing."""

from __future__ import annotations

import json
import os
import shlex
import tempfile
from pathlib import Path
from typing import Any


def write_atomic(path: Path, data: bytes | str, mode: int | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data.encode("utf-8") if isinstance(data, str) else data)
        if mode is not None:
            os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def write_json(path: Path, data: Any, mode: int | None = None) -> None:
    write_atomic(path, json.dumps(data, indent=2, ensure_ascii=False, sort_keys=False) + "\n", mode)


def read_json(path: Path, default: Any = None) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def parse_env_file(text: str) -> dict[str, str]:
    """Parse KEY=value lines (os-release, the old manifest.env) WITHOUT executing anything.

    Values may be quoted the way ``printf %q`` and os-release quote them.
    """
    out: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        if not key.replace("_", "").isalnum():
            continue
        value = value.strip()
        if value.startswith("$'") and value.endswith("'"):
            value = value[2:-1].encode("latin-1", "backslashreplace").decode("unicode_escape")
        else:
            try:
                parts = shlex.split(value, posix=True)
                value = " ".join(parts) if parts else ""
            except ValueError:
                value = value.strip("'\"")
        out[key] = value
    return out


def dir_size(path: Path, exclude_names: frozenset[str] = frozenset()) -> int:
    """Apparent size of a tree (like ``du -sb``), skipping directories named in ``exclude_names``.

    Symlinks are not followed; hard links are counted once.
    """
    total = 0
    seen: set[tuple[int, int]] = set()
    stack = [path]
    while stack:
        current = stack.pop()
        try:
            st = current.lstat()
        except OSError:
            continue
        if current.is_symlink() or not current.is_dir():
            if st.st_nlink > 1:
                key = (st.st_dev, st.st_ino)
                if key in seen:
                    continue
                seen.add(key)
            total += st.st_size
            continue
        total += st.st_size
        try:
            with os.scandir(current) as it:
                for entry in it:
                    if entry.name in exclude_names and entry.is_dir(follow_symlinks=False):
                        continue
                    stack.append(Path(entry.path))
        except OSError:
            continue
    return total
