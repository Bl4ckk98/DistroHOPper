"""The category modules, in the order they run."""

from __future__ import annotations

from distrohopper.modules import apps, checks, containers, homedata, secure, shell, system
from distrohopper.modules.base import Module

ALL: list[Module] = [
    *homedata.MODULES,
    *secure.MODULES,
    *containers.MODULES,
    *apps.MODULES,
    *shell.MODULES,
    *system.MODULES,
    *checks.MODULES,
]


def export_modules() -> list[Module]:
    return sorted((m for m in ALL if m.export_order), key=lambda m: m.export_order)


def restore_modules() -> list[Module]:
    return sorted((m for m in ALL if m.restore_order), key=lambda m: m.restore_order)


def by_id(module_id: str) -> Module | None:
    return next((m for m in ALL if m.id == module_id), None)
