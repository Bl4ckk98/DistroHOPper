"""Where the program keeps its own files (XDG base directories)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from distrohopper import APP_ID, LEGACY_ID


@dataclass(frozen=True)
class AppPaths:
    home: Path
    config: Path
    state: Path
    data: Path
    cache: Path

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None, home: Path | None = None) -> AppPaths:
        env = os.environ if env is None else env
        home = Path(home or env.get("HOME") or Path.home())

        def xdg(var: str, default: str) -> Path:
            value = env.get(var, "")
            return Path(value) if value.startswith("/") else home / default

        return cls(
            home=home,
            config=xdg("XDG_CONFIG_HOME", ".config") / APP_ID,
            state=xdg("XDG_STATE_HOME", ".local/state") / APP_ID,
            data=xdg("XDG_DATA_HOME", ".local/share") / APP_ID,
            cache=xdg("XDG_CACHE_HOME", ".cache") / APP_ID,
        )

    @property
    def settings_file(self) -> Path:
        return self.config / "settings.toml"

    @property
    def jobs(self) -> Path:
        return self.config / "jobs"

    @property
    def user_knowledge(self) -> Path:
        return self.config / "knowledge"

    @property
    def runs(self) -> Path:
        return self.state / "runs"

    @property
    def logs(self) -> Path:
        return self.state / "logs"

    @property
    def replaced(self) -> Path:
        """Files that a restore replaced, one folder per run."""
        return self.state / "replaced"

    @property
    def lock(self) -> Path:
        return self.state / "lock"

    @property
    def bin(self) -> Path:
        """Helper programs downloaded on demand (restic)."""
        return self.data / "bin"

    @property
    def staging(self) -> Path:
        return self.cache / "staging"

    @property
    def received(self) -> Path:
        """Copies received from another computer."""
        return self.data / "received"

    def ensure(self) -> AppPaths:
        migrate_legacy(self)
        for p in (self.config, self.state, self.data, self.cache, self.runs, self.logs):
            p.mkdir(parents=True, exist_ok=True)
        return self


def migrate_legacy(paths: AppPaths) -> list[Path]:
    """Move the folders of the program's former name (Migrazione Linux) to the new ones, once.

    Saved jobs, settings and history keep working; the history records are
    updated to point at the moved logs.
    """
    moved = []
    for new in (paths.config, paths.state, paths.data, paths.cache):
        old = new.parent / LEGACY_ID
        if old.is_dir() and not old.is_symlink() and not new.exists():
            try:
                os.rename(old, new)
            except OSError:
                continue
            moved.append(new)
            if new == paths.state:
                for record in (new / "runs").glob("*.json"):
                    try:
                        text = record.read_text(encoding="utf-8")
                        record.write_text(text.replace(str(old), str(new)), encoding="utf-8")
                    except OSError:
                        continue
    return moved


def home_relative_excludes(paths: AppPaths) -> list[str]:
    """The program's own working folders, relative to the home, never copied or restored.

    The configuration folder is kept: saved jobs come back on the new system,
    with their schedules turned off (see the restore engine).
    """
    out = []
    for p in (paths.state, paths.data, paths.cache):
        try:
            out.append(str(p.relative_to(paths.home)))
        except ValueError:
            pass
    return out
