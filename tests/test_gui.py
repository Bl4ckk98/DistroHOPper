"""Exercise the real Qt window with fake homes and system commands."""

from __future__ import annotations

import os
import tempfile
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from conftest import system_for, write_stubs
from distrohopper.core.paths import AppPaths
from distrohopper.core.settings import Job
from distrohopper.gui import theme
from distrohopper.gui.app import MainWindow
from distrohopper.gui.state import AppState
from distrohopper.storage import scan_folder
from distrohopper.storage.target import Target

pytestmark = pytest.mark.gui


@pytest.fixture
def window(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    theme.load_fonts()
    theme.apply(app, "light")
    home = tmp_path / "home"
    home.mkdir()
    scratch = tmp_path / "tmp"
    scratch.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(scratch))
    monkeypatch.setenv("TMPDIR", str(scratch))
    monkeypatch.setenv("HOME", str(home))
    for key, value in (
        ("XDG_CONFIG_HOME", ".config"),
        ("XDG_DATA_HOME", ".local/share"),
        ("XDG_STATE_HOME", ".local/state"),
        ("XDG_CACHE_HOME", ".cache"),
    ):
        monkeypatch.setenv(key, str(home / value))
    stubs = write_stubs(tmp_path / "stubs")
    monkeypatch.setenv("PATH", f"{stubs}:{os.environ.get('PATH', '/usr/bin:/bin')}")
    monkeypatch.setenv("DISTROHOPPER_TEST_ROOT", str(tmp_path / "root"))
    paths = AppPaths.from_env({}, home=home)
    state = AppState(paths)
    state.system = system_for(home)
    state.detect = lambda: None
    from PySide6.QtWidgets import QMessageBox

    monkeypatch.setattr(QMessageBox, "question", lambda *_args, **_kwargs: QMessageBox.StandardButton.Yes)
    monkeypatch.setattr(QMessageBox, "information", lambda *_args, **_kwargs: QMessageBox.StandardButton.Ok)
    widget = MainWindow(state)
    widget.show()
    yield widget
    widget.pages["transfer"].shutdown()
    state.tasks.stop_all(5000)
    widget.close()
    app.processEvents()


def until(predicate, seconds=45):
    deadline = time.monotonic() + seconds
    while not predicate() and time.monotonic() < deadline:
        QApplication.processEvents()
        time.sleep(0.01)
    assert predicate(), "Qt operation did not finish in time"


def test_every_page_renders_at_normal_and_minimum_sizes(window):
    for mode in ("light", "dark"):
        theme.apply(QApplication.instance(), mode)
        for width, height in ((1180, 780), (900, 600)):
            window.resize(width, height)
            for key in window.pages:
                window.go(key)
                QTest.qWait(30)
                assert not window.grab().isNull()
                assert window.width() == width, (key, mode, window.minimumSizeHint())


def test_job_destination_survives_refresh(window, tmp_path):
    disk = tmp_path / "backup"
    disk.mkdir()
    page = window.pages["backup"]
    job = Job("test-copy", "Saved copy", str(disk), backend="mirror")
    window.go("backup", job=job)
    until(lambda: not window.state.tasks.busy())
    assert page.target.path == str(disk)
    assert page.picker.target.path == str(disk)
    assert page.next_btn.isEnabled()


def test_backup_preview_restore_and_undo_through_gui(window, tmp_path):
    import shutil

    if not shutil.which("rsync"):
        pytest.skip("needs rsync")
    home = window.state.paths.home
    (home / "Documents").mkdir()
    (home / "Documents/note.txt").write_text("saved note")
    disk = tmp_path / "disk"
    disk.mkdir()
    backup = window.pages["backup"]
    window.go("backup")
    backup.picker.target = Target(str(disk))
    backup._target_chosen(Target(str(disk)))
    backup.backend.setCurrentIndex(backup.backend.findData("mirror"))
    backup.next()
    until(lambda: backup.inventory is not None)
    backup.selection._all(False)
    _section, top = backup.selection.sections["folders"]
    from PySide6.QtCore import Qt

    for i in range(top.childCount()):
        child = top.child(i)
        if "Documents" in child.data(0, Qt.ItemDataRole.UserRole)[2]:
            child.setCheckState(0, Qt.CheckState.Checked)
    backup.selection._refresh()
    assert backup.next_btn.isEnabled()
    backup.next()
    assert backup.step == "review"
    # The fake systemd session refuses the timer: the successful copy and its
    # last-run date must survive, with a warning recorded in History.
    backup.frequency.setCurrentIndex(backup.frequency.findData("weekly"))
    backup.next()
    until(lambda: backup.step == "done")
    assert backup.outcome.status in ("ok", "warning")
    saved_job = window.state.jobs.all()[0]
    assert saved_job.schedule == "off" and saved_job.last_run > 0 and saved_job.last_status == "warning"
    assert window.state.history.last("backup").status == "warning"
    found = scan_folder(disk)[0]
    (home / "Documents/note.txt").write_text("replacement has different length")
    restore = window.pages["restore"]
    window.go("restore", copy=found)
    restore.next()
    until(lambda: restore.inventory is not None)
    restore.next()
    assert restore.step == "review"
    restore._start(preview=True)
    until(lambda: restore.step == "done")
    assert (home / "Documents/note.txt").read_text() == "replacement has different length"
    restore.next()
    until(lambda: restore.step == "done" and not restore.preview)
    assert restore.outcome.status in ("ok", "warning")
    assert (home / "Documents/note.txt").read_text() == "saved note"
    # The reader created by the preview now follows the actual restore's runner.
    assert not restore.reader.runner.dry_run
    window.go("history")
    history = window.pages["history"]
    for row, record in enumerate(history.records):
        if record.id == restore.outcome.record.id:
            history.table.selectRow(row)
            break
    history._undo()
    until(lambda: not history.busy())
    assert (home / "Documents/note.txt").read_text() == "replacement has different length"


def test_close_waits_for_cancelled_worker(window):
    def work(events):
        events.cancel_event.wait(5)
        events.check_cancel()

    window.state.tasks.start(work)
    window.close()
    until(lambda: not window.state.tasks.busy())
    until(lambda: not window.isVisible())


def test_language_and_theme_change_rebuild_the_window(window):
    from distrohopper.core import i18n
    from distrohopper.gui.app import Shell

    app = QApplication.instance()
    shell = Shell(app, window.state)
    shell.window.show()
    first = shell.window
    first.go("settings")
    page = first.pages["settings"]
    try:
        page.language.setCurrentIndex(page.language.findData("it"))
        QTest.qWait(50)
        rebuilt = shell.window
        assert rebuilt is not first
        assert rebuilt.pages["settings"].header.title.text() == "Impostazioni"
        assert rebuilt.side.buttons["restore"].text() == "Ripristina"
        assert rebuilt.stack.currentWidget() is rebuilt.pages["settings"]
        assert window.state.settings.language == "it"
        page2 = rebuilt.pages["settings"]
        page2.theme.setCurrentIndex(page2.theme.findData("dark"))
        QTest.qWait(50)
        assert theme.tokens().dark
        assert shell.window.pages["settings"].header.title.text() == "Impostazioni"
    finally:
        window.state.settings.language, window.state.settings.theme = "", "system"
        window.state.settings.save(window.state.paths)
        i18n.setup("en")
        theme.apply(app, "light")
        window.state.appearance_changed.disconnect(shell.rebuild)
        shell.window.close()


def test_wheel_over_an_unfocused_list_scrolls_the_page(window):
    from PySide6.QtCore import QPoint, QPointF, Qt
    from PySide6.QtGui import QWheelEvent

    from distrohopper.gui.app import InputGuard

    app = QApplication.instance()
    guard = InputGuard(app)
    app.installEventFilter(guard)
    other = MainWindow(window.state)
    try:
        other.resize(900, 600)
        other.show()
        other.go("settings")
        page = other.pages["settings"]
        QTest.qWait(30)
        combo = page.theme
        before = combo.currentIndex()
        assert combo.focusPolicy() == Qt.FocusPolicy.StrongFocus
        assert combo.maxVisibleItems() == 12
        event = QWheelEvent(
            QPointF(5, 5),
            QPointF(combo.mapToGlobal(QPoint(5, 5))),
            QPoint(0, 0),
            QPoint(0, -120),
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
            Qt.ScrollPhase.NoScrollPhase,
            False,
        )
        QApplication.sendEvent(combo, event)
        assert combo.currentIndex() == before
        combo.setFocus()
        QApplication.sendEvent(
            combo,
            QWheelEvent(
                QPointF(5, 5),
                QPointF(combo.mapToGlobal(QPoint(5, 5))),
                QPoint(0, 0),
                QPoint(0, -120),
                Qt.MouseButton.NoButton,
                Qt.KeyboardModifier.NoModifier,
                Qt.ScrollPhase.NoScrollPhase,
                False,
            ),
        )
    finally:
        app.removeEventFilter(guard)
        other.pages["transfer"].shutdown()
        other.close()
