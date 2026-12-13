"""The choices made on the "choose" step, remembered between runs (one plan per kind: "export", "restore")."""

from __future__ import annotations

from pathlib import Path

from distrohopper.core.files import read_json, write_json
from distrohopper.core.model import Plan
from distrohopper.core.paths import AppPaths


class Choices:
    def __init__(self, paths: AppPaths):
        self.file: Path = paths.state / "choices.json"

    def _all(self) -> dict[str, dict]:
        data = read_json(self.file, {})
        return data if isinstance(data, dict) else {}

    def load(self, kind: str) -> Plan | None:
        """What was chosen last time; None when nothing is remembered or the file is damaged."""
        entry = self._all().get(kind)
        if not isinstance(entry, dict):
            return None
        try:
            return Plan.from_dict({**entry, "action": kind})
        except (TypeError, ValueError, KeyError, AttributeError):
            return None

    def save(self, kind: str, plan: Plan) -> None:
        """Remember ``plan``. Sections it does not mention (not offered this time) keep what was remembered."""
        old = self.load(kind)
        merged = Plan(kind, options=dict(plan.options))
        if old is not None:
            for section in {*old.selected, *old.excluded} - {*plan.selected, *plan.excluded}:
                merged.selected[section] = list(old.selected.get(section, []))
                merged.excluded[section] = list(old.excluded.get(section, []))
        merged.selected.update({k: list(v) for k, v in plan.selected.items()})
        merged.excluded.update({k: list(v) for k, v in plan.excluded.items()})
        data = self._all()
        data[kind] = merged.to_dict()
        try:
            write_json(self.file, data)
        except OSError:  # a memory that cannot be written must not stop a backup
            pass

    def forget(self, kind: str) -> None:
        data = self._all()
        if data.pop(kind, None) is not None:
            try:
                write_json(self.file, data)
            except OSError:
                pass
