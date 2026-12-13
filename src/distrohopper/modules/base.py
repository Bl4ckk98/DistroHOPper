"""What a category module looks like.

A module handles one section of the selection, on one or both sides:

* export: ``export_inventory`` lists the items with their size,
  ``export_run`` saves the chosen ones into the copy;
* restore: ``restore_inventory`` compares the copy with this system and
  offers what makes sense here, ``restore_run`` does it.

Modules never ask the user anything: questions are items in the inventory,
answered before the run starts.
"""

from __future__ import annotations

from typing import Any, ClassVar

from distrohopper.core.model import Group, Section
from distrohopper.engine.context import RunContext
from distrohopper.storage.base import CopyReader, CopyWriter, TreeResult


class Module:
    id: ClassVar[str]
    group: ClassVar[str] = Group.DATA
    export_order: ClassVar[int] = 0  # 0: not exported
    restore_order: ClassVar[int] = 0  # 0: not restored
    default_on: ClassVar[bool] = True

    def title(self) -> str:
        raise NotImplementedError

    def description(self) -> str:
        raise NotImplementedError

    def section(self) -> Section:
        return Section(self.id, self.title(), self.description(), self.group, self.default_on)

    # ------------------------------------------------------------ export

    def export_inventory(self, ctx: RunContext, sizes: bool) -> Section | None:
        return None

    def export_estimate(self, ctx: RunContext, items: list[str], writer: CopyWriter) -> int | None:
        return 0

    def export_run(self, ctx: RunContext, items: list[str], writer: CopyWriter, manifest: dict[str, Any]) -> None:
        pass

    # ------------------------------------------------------------ restore

    def restore_inventory(self, ctx: RunContext, copy: CopyReader) -> Section | None:
        return None

    def restore_run(self, ctx: RunContext, items: list[str], copy: CopyReader) -> None:
        pass


def record(
    manifest: dict[str, Any], category: str, roots: list[str], items: list[dict[str, Any]], **extra: Any
) -> None:
    """Note in the manifest what a category saved in this run."""
    import time

    entry = manifest.setdefault("categories", {}).setdefault(category, {})
    entry.update({"updated": time.time(), "roots": roots, "items": items, **extra})


def report_tree(ctx: RunContext, title: str, res: TreeResult, restore: bool = False) -> None:
    from distrohopper.core import fmt
    from distrohopper.core.i18n import _

    if not res.ok:
        ctx.events.error(
            _("{what}: not completed ({error})").format(
                what=title, error=res.message.splitlines()[-1] if res.message else "?"
            )
        )
    elif res.partial and res.message:
        ctx.events.warning(
            _("{what}: some files could not be read or written, see the log ({error})").format(
                what=title, error=res.message.splitlines()[-1]
            )
        )
    elif res.partial:
        ctx.events.warning(_("{what}: some files could not be read or written, see the log").format(what=title))
    elif restore and ctx.dry_run:
        ctx.events.ok(
            _("{what}: {files} files ({size}), {replaced} of them replace files that exist here").format(
                what=title, files=res.files, size=fmt.size(res.bytes), replaced=res.replaced
            )
        )
    else:
        ctx.events.ok(title)
