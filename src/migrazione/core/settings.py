"""User settings and saved backup jobs, stored as TOML in ~/.config/migrazione-linux."""

from __future__ import annotations

import re
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from migrazione.core import tomlio
from migrazione.core.model import Plan
from migrazione.core.paths import AppPaths

FREQUENCIES = ("off", "daily", "weekly", "monthly")


@dataclass
class Settings:
    language: str = ""  # empty: follow the system
    theme: str = "system"  # system, light, dark
    restic_path: str = ""  # empty: search PATH, then the downloaded copy
    notifications: bool = True
    keep_logs_days: int = 90
    extra_excludes: list[str] = field(default_factory=list)

    @classmethod
    def load(cls, paths: AppPaths) -> Settings:
        try:
            data = tomlio.load(paths.settings_file)
        except (OSError, ValueError):
            return cls()
        s = cls()
        for key, value in data.items():
            if hasattr(s, key) and isinstance(value, type(getattr(s, key))):
                setattr(s, key, value)
        return s

    def save(self, paths: AppPaths) -> None:
        tomlio.save(paths.settings_file, self.__dict__, header="# Migrazione Linux settings")


@dataclass
class Retention:
    """How many versions a restic repository keeps (restic forget --keep-*)."""

    last: int = 3
    daily: int = 7
    weekly: int = 4
    monthly: int = 6

    def args(self) -> list[str]:
        out = []
        for name in ("last", "daily", "weekly", "monthly"):
            n = getattr(self, name)
            if n > 0:
                out += [f"--keep-{name}", str(n)]
        return out


@dataclass
class Job:
    """A saved backup: where, how and what. Scheduled copies run a job."""

    id: str
    name: str
    target: str  # a path, or ssh://user@host:port/path (see storage.target)
    backend: str = "auto"  # auto, mirror, restic
    plan: Plan = field(default_factory=lambda: Plan("export"))
    encrypt_secrets: bool = True
    snapshot: str = "auto"  # auto, always, never (btrfs read-only snapshot of the home)
    schedule: str = "off"
    secrets_in_scheduled: str = "skip"  # skip, include (only for restic: always encrypted)
    retention: Retention = field(default_factory=Retention)
    created: float = field(default_factory=time.time)
    last_run: float = 0.0
    last_status: str = ""

    @staticmethod
    def new_id(name: str) -> str:
        slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:24] or "copia"
        return f"{slug}-{uuid.uuid4().hex[:6]}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "target": self.target,
            "backend": self.backend,
            "encrypt_secrets": self.encrypt_secrets,
            "snapshot": self.snapshot,
            "schedule": self.schedule,
            "secrets_in_scheduled": self.secrets_in_scheduled,
            "created": self.created,
            "last_run": self.last_run,
            "last_status": self.last_status,
            "retention": dict(self.retention.__dict__),
            "plan": {"selected": self.plan.selected, "excluded": self.plan.excluded},
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Job:
        plan_d = d.get("plan") or {}
        ret = d.get("retention") or {}
        return cls(
            id=str(d["id"]),
            name=str(d.get("name", d["id"])),
            target=str(d.get("target", "")),
            backend=str(d.get("backend", "auto")),
            plan=Plan.from_dict({"action": "export", **plan_d}),
            encrypt_secrets=bool(d.get("encrypt_secrets", True)),
            snapshot=str(d.get("snapshot", "auto")),
            schedule=str(d.get("schedule", "off")) if d.get("schedule") in FREQUENCIES else "off",
            secrets_in_scheduled=str(d.get("secrets_in_scheduled", "skip")),
            retention=Retention(**{k: int(v) for k, v in ret.items() if k in Retention.__dataclass_fields__}),
            created=float(d.get("created", time.time())),
            last_run=float(d.get("last_run", 0.0)),
            last_status=str(d.get("last_status", "")),
        )


class JobStore:
    def __init__(self, paths: AppPaths):
        self.dir = paths.jobs

    def _file(self, job_id: str) -> Path:
        if not re.fullmatch(r"[a-z0-9-]+", job_id):
            raise ValueError(f"invalid job id: {job_id!r}")
        return self.dir / f"{job_id}.toml"

    def all(self) -> list[Job]:
        jobs = []
        for f in sorted(self.dir.glob("*.toml")):
            try:
                jobs.append(Job.from_dict(tomlio.load(f)))
            except (OSError, ValueError, KeyError, TypeError):
                continue
        return sorted(jobs, key=lambda j: j.created)

    def get(self, job_id: str) -> Job | None:
        try:
            return Job.from_dict(tomlio.load(self._file(job_id)))
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def save(self, job: Job) -> None:
        tomlio.save(self._file(job.id), job.to_dict(), header=f"# Migrazione Linux job: {job.name}")

    def delete(self, job_id: str) -> None:
        self._file(job_id).unlink(missing_ok=True)
