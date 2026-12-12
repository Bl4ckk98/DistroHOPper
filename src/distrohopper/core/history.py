"""History of operations: one JSON record per run, used by the History page and for reports."""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from distrohopper.core.events import Report
from distrohopper.core.files import read_json, write_json
from distrohopper.core.paths import AppPaths

KINDS = ("backup", "restore", "preview", "send", "receive", "verify")


@dataclass
class RunRecord:
    id: str
    kind: str
    title: str
    started: float
    finished: float = 0.0
    status: str = "running"  # running, ok, warning, error, cancelled
    target: str = ""
    job_id: str = ""
    bytes: int = 0
    log: str = ""
    report: dict[str, Any] = field(default_factory=dict)
    details: dict[str, Any] = field(default_factory=dict)

    @property
    def seconds(self) -> float:
        return max(0.0, (self.finished or time.time()) - self.started)

    def report_obj(self) -> Report:
        return Report.from_dict(self.report)


class History:
    def __init__(self, paths: AppPaths):
        self.dir = paths.runs
        self.logs = paths.logs

    def start(self, kind: str, title: str, target: str = "", job_id: str = "") -> RunRecord:
        stamp = time.strftime("%Y%m%d-%H%M%S")
        rec = RunRecord(
            id=f"{stamp}-{uuid.uuid4().hex[:4]}",
            kind=kind,
            title=title,
            started=time.time(),
            target=target,
            job_id=job_id,
        )
        rec.log = str(self.logs / f"{rec.id}.log")
        self.save(rec)
        return rec

    def finish(self, rec: RunRecord, status: str, report: Report | None = None, **details: Any) -> None:
        rec.finished = time.time()
        rec.status = status
        if report is not None:
            rec.report = report.to_dict()
        rec.details.update(details)
        self.save(rec)

    def save(self, rec: RunRecord) -> None:
        write_json(self.dir / f"{rec.id}.json", rec.__dict__)

    def all(self, limit: int = 500) -> list[RunRecord]:
        out = []
        for f in sorted(self.dir.glob("*.json"), reverse=True)[:limit]:
            d = read_json(f)
            if not isinstance(d, dict) or "id" not in d:
                continue
            try:
                out.append(RunRecord(**{k: v for k, v in d.items() if k in RunRecord.__dataclass_fields__}))
            except TypeError:
                continue
        for rec in out:
            if rec.status == "running" and not _alive(rec):
                rec.status = "cancelled"
        return out

    def last(self, kind: str | None = None, job_id: str | None = None) -> RunRecord | None:
        for rec in self.all():
            if (
                (kind is None or rec.kind == kind)
                and (job_id is None or rec.job_id == job_id)
                and rec.status != "running"
            ):
                return rec
        return None

    def prune(self, keep_days: int) -> None:
        limit = time.time() - keep_days * 86400
        for f in list(self.dir.glob("*.json")) + list(self.logs.glob("*.log")):
            try:
                if f.stat().st_mtime < limit:
                    f.unlink()
            except OSError:
                continue


def _alive(rec: RunRecord) -> bool:
    """A record left as 'running' by a crash shows as cancelled once its log is quiet."""
    try:
        return time.time() - Path(rec.log).stat().st_mtime < 120
    except OSError:
        return False
