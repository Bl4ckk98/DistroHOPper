"""Render the real window with fictitious data, without detecting the host."""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from migrazione.core import i18n
from migrazione.core.events import Report
from migrazione.core.history import History
from migrazione.core.model import Default, Inventory, Item, Section
from migrazione.core.paths import AppPaths
from migrazione.core.settings import Job
from migrazione.gui import theme
from migrazione.gui.app import MainWindow
from migrazione.gui.state import AppState
from migrazione.system.info import SystemInfo


def main():
    lang = sys.argv[1] if len(sys.argv) > 1 else "en"
    app = QApplication([])
    i18n.setup(lang)
    theme.load_fonts()
    output = Path(__file__).resolve().parents[1] / "screenshots"
    output.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="migrazione-preview-") as name:
        paths = AppPaths.from_env({}, home=Path(name))
        state = AppState(paths)
        state.detect = lambda: None
        state.system = SystemInfo(
            host="workstation",
            distro_id="fedora",
            distro_name="Fedora Workstation",
            family="fedora",
            package_manager="dnf",
            desktop="GNOME",
            home="/home/example",
            home_real="/home/example",
        )
        state.extra["snapshot"] = True
        job = Job("external-disk", "External disk", "/media/example/Backup", schedule="weekly")
        state.jobs.save(job)
        history = History(paths)
        record = history.start("backup", "Copy of workstation", job.target)
        history.finish(
            record, "ok", Report(), backend="mirror", copy="/media/example/Backup/migrazione-linux-workstation"
        )
        # Preview only: no disk scans or network discovery, before any page exists.
        from migrazione.gui.widgets import places

        places.DestinationPicker.refresh = lambda self: None
        places.CopyPicker.refresh = lambda self, *args, **kwargs: None
        for mode in ("light", "dark"):
            # The theme comes first: widgets take fonts and icon colours when they are built.
            theme.apply(app, mode)
            window = MainWindow(state)
            window.show()
            for size, dimensions in [("normal", (1180, 780)), ("minimum", (900, 600))]:
                window.resize(*dimensions)
                for key in window.pages:
                    window.go(key)
                    QTest.qWait(60)
                    window.grab().save(str(output / f"{lang}-{mode}-{size}-{key}.png"))
                page = window.pages["backup"]
                section = Section("folders", "Personal folders", description="Choose which personal folders to carry.")
                section.items = [
                    Item("Documents", "Documents", 4_000_000_000, Default.ON),
                    Item("Pictures", "Pictures", 12_000_000_000, Default.ON),
                    Item("Videos", "Videos", 70_000_000_000, Default.OFF),
                ]
                page.selection.clear()
                page.selection.add_section(section)
                page.inventory = Inventory("export", sections=[section])
                window.go("backup")
                page._show("content")
                QTest.qWait(80)
                window.grab().save(str(output / f"{lang}-{mode}-{size}-selection.png"))
                page._show("destination")
            window.close()
            window.deleteLater()
        app.processEvents()
    print(output)


if __name__ == "__main__":
    main()
