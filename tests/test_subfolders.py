"""Choosing only some subfolders of a personal folder."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from conftest import needs
from distrohopper.core.model import Inventory, Item, Plan, Section
from distrohopper.engine import runs
from distrohopper.modules.homedata import FoldersModule, folder_child_sizes, folder_children
from distrohopper.storage import scan_folder
from distrohopper.storage.target import Target


def _home(root: Path) -> Path:
    for rel, text in {
        "Documenti/Lavoro/2024/report.txt": "lavoro",
        "Documenti/Privato/diario.txt": "privato",
        "Documenti/lettera.odt": "lettera",
        "Documenti/.indice": "nascosto",
        "Musica/a.mp3": "mp3",
    }.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    return root


def test_children_of_a_folder(tmp_path):
    home = _home(tmp_path / "home")
    children = folder_children(home, "Documenti")
    # Folders first, then each file on its own, hidden ones last.
    assert [i.id for i in children] == [
        "Documenti/Lavoro",
        "Documenti/Privato",
        "Documenti/lettera.odt",
        "Documenti/.indice",
    ]
    items = {i.id: i for i in children}
    assert items["Documenti/Lavoro"].data["children"] and items["Documenti/Privato"].data["children"]
    assert items["Documenti/lettera.odt"].size == len("lettera") and not items["Documenti/lettera.odt"].data
    assert folder_child_sizes(home, ["Documenti/Privato"])["Documenti/Privato"] >= len("privato")


def test_a_folder_with_only_files_opens(tmp_path, make_context):
    home = tmp_path / "home"
    for name in ("Uno.AppImage", "Due.AppImage"):
        (home / "AppImages").mkdir(parents=True, exist_ok=True)
        (home / "AppImages" / name).write_text(name)
    ctx = make_context(home)
    section = FoldersModule().export_inventory(ctx, False)
    assert section.item("AppImages").data["children"] is True
    assert [i.label for i in folder_children(home, "AppImages")] == ["Due.AppImage", "Uno.AppImage"]


def test_roots_of_chosen_subfolders(tmp_path, make_context):
    home = _home(tmp_path / "home")
    ctx = make_context(home)
    roots, _extra = FoldersModule().roots_for(ctx, ["Documenti/Lavoro", "Documenti/lettera.odt", "Musica"])
    assert roots == ["Documenti/Lavoro", "Documenti/lettera.odt", "Musica"]
    # "<folder>/_files" from older plans: everything directly in the folder.
    roots, _extra = FoldersModule().roots_for(ctx, ["Documenti/_files"])
    assert roots == ["Documenti/.indice", "Documenti/lettera.odt"]


def test_plans_remember_subfolders():
    inv = Inventory(
        "export",
        sections=[Section("folders", "Folders", "", items=[Item("Documenti", "Documenti"), Item("Musica", "Musica")])],
    )
    previous = Plan("export")
    previous.select("folders", "Documenti", False)
    previous.select("folders", "Documenti/Lavoro", True)
    previous.select("folders", "Documenti/Privato", False)
    previous.select("folders", "Musica", True)
    plan = Plan.from_inventory(inv, previous)
    assert plan.items("folders") == ["Documenti/Lavoro", "Musica"]
    assert "Documenti/Privato" in plan.excluded["folders"] and not plan.has("folders", "Documenti")


def test_tree_in_the_interface(tmp_path):
    pytest.importorskip("PySide6")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication

    from distrohopper.gui.widgets.selection import SelectionView

    QApplication.instance() or QApplication([])
    home = _home(tmp_path / "home")
    section = Section(
        "folders",
        "Folders",
        "",
        items=[Item("Documenti", "Documenti", 100, data={"children": True}), Item("Musica", "Musica", 3)],
    )

    def make() -> SelectionView:
        view = SelectionView()
        view.children_provider = lambda sec, iid: folder_children(home, iid)
        view.sizes_provider = lambda sec, ids, done: done({i: 10 for i in ids})
        return view

    view = make()
    view.add_section(section)
    docs = view.nodes[("folders", "Documenti")]
    docs.setExpanded(True)
    view.nodes[("folders", "Documenti/Privato")].setCheckState(0, Qt.CheckState.Unchecked)
    assert docs.checkState(0) == Qt.CheckState.PartiallyChecked
    plan = view.plan("export")
    assert set(plan.items("folders")) == {"Documenti/Lavoro", "Documenti/lettera.odt", "Documenti/.indice", "Musica"}
    assert "Documenti" in plan.excluded["folders"] and "Documenti/Privato" in plan.excluded["folders"]
    # The chosen parts, not the whole folder: Lavoro (measured: 10), the two files, Musica.
    assert view.selected() == (4, 10 + len("lettera") + len("nascosto") + 3)

    again = make()
    again.add_section(section, Plan.from_inventory(Inventory("export", sections=[section]), plan))
    assert again.nodes[("folders", "Documenti")].checkState(0) == Qt.CheckState.PartiallyChecked
    assert again.nodes[("folders", "Documenti/Privato")].checkState(0) == Qt.CheckState.Unchecked
    assert set(again.plan("export").items("folders")) == set(plan.items("folders"))


@needs("rsync")
def test_copy_and_restore_only_some_subfolders(tmp_path, make_context):
    home = _home(tmp_path / "old" / "ada")
    disk = tmp_path / "disk"
    disk.mkdir()
    ctx = make_context(home, host="vecchio")
    inv = runs.export_inventory(ctx)
    plan = Plan("export")
    plan.select("folders", "Documenti", False)
    for sub, on in (("Documenti/Lavoro", True), ("Documenti/Privato", False), ("Documenti/_files", True)):
        plan.select("folders", sub, on)
    out = runs.run_export(
        ctx, runs.ExportRequest(target=Target(str(disk)), plan=plan, backend="mirror", secrets="plain", inventory=inv)
    )
    assert out.status in ("ok", "warning"), [n.text for n in out.report.errors]
    data = disk / "distrohopper-vecchio/data/folders/Documenti"
    assert (
        (data / "Lavoro/2024/report.txt").is_file()
        and (data / "lettera.odt").is_file()
        and (data / ".indice").is_file()
    )
    assert not (data / "Privato").exists() and not (disk / "distrohopper-vecchio/data/folders/Musica").exists()

    new = tmp_path / "new" / "ada"
    new.mkdir(parents=True)
    rctx = make_context(new, host="nuovo")
    reader = runs.open_copy(rctx, scan_folder(disk)[0])
    rinv = runs.restore_inventory(rctx, reader)
    labels = {i.id: i.label for i in rinv.section("folders").items}
    assert labels["Documenti/_files"] == "Files directly in Documenti"
    rout = runs.run_restore(rctx, reader, Plan.from_inventory(rinv))
    assert rout.status in ("ok", "warning"), [n.text for n in rout.report.errors]
    assert (new / "Documenti/Lavoro/2024/report.txt").read_text() == "lavoro"
    assert (new / "Documenti/lettera.odt").is_file() and (new / "Documenti/.indice").is_file()
    assert not (new / "Documenti/Privato").exists()
