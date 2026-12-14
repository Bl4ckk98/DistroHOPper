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


def test_transfer_send_while_waiting_to_receive(window, monkeypatch):
    from distrohopper.engine.runs import Outcome
    from distrohopper.transfer import client, session

    def receive(ctx, on_ready=None, **_kwargs):
        ctx.events.cancel_event.wait(10)
        return Outcome("cancelled", ctx.events.report), None

    monkeypatch.setattr(session, "receive", receive)
    monkeypatch.setattr(client, "discover", lambda _timeout: [])
    page = window.pages["transfer"]
    window.go("transfer")
    page.recv_choice.click()
    assert page.step == "waiting" and page.recv_choice.isChecked()
    receiving = page.task

    page.send_choice.click()
    assert page.step == "find"
    assert page.send_choice.isChecked() and not page.recv_choice.isChecked()
    until(receiving.isFinished)
    for _i in range(20):
        QApplication.processEvents()
    assert page.step == "find", "the stopped wait must not replace the sending page"

    page._show("done")
    page.next()
    assert page.step == "none"
    assert not page.send_choice.isChecked() and not page.recv_choice.isChecked()


def test_two_ways_to_install_a_program_untick_each_other(window):
    from PySide6.QtCore import Qt

    from distrohopper.core.model import ALT, Default, Inventory, Item, Plan, Section
    from distrohopper.gui.widgets.selection import SelectionView

    on, off = Qt.CheckState.Checked, Qt.CheckState.Unchecked
    programs = Section(
        "programs",
        "System programs",
        "",
        items=[
            Item("fastfetch", "fastfetch (or with Homebrew)", None, Default.OFF, "", {ALT: "brew/brew:fastfetch"}),
            Item("htop", "htop"),
        ],
    )
    brew = Section(
        "brew",
        "Homebrew",
        "",
        items=[Item("brew:fastfetch", "fastfetch", None, Default.ON, "", {ALT: "programs/fastfetch"})],
    )
    plan = Plan.from_inventory(Inventory("restore", sections=[programs, brew]))
    view = SelectionView()
    view.add_section(programs, plan)
    view.add_section(brew, plan)
    system, formula = view.nodes[("programs", "fastfetch")], view.nodes[("brew", "brew:fastfetch")]
    assert formula.checkState(0) == on and system.checkState(0) == off

    system.setCheckState(0, on)
    assert formula.checkState(0) == off

    view.tree.setCurrentItem(system)
    assert not view.inspector.alt_button.isHidden() and "Homebrew" in view.inspector.alt_button.text()
    view.inspector.alt_button.click()
    assert formula.checkState(0) == on and system.checkState(0) == off
    assert view.tree.currentItem() is formula

    view._all(True)  # everything, but one way for each program: the recommended one
    assert formula.checkState(0) == on and system.checkState(0) == off
    assert view.nodes[("programs", "htop")].checkState(0) == on

    view.sections["programs"][1].setCheckState(0, on)  # the whole section of system programs
    assert system.checkState(0) == on and formula.checkState(0) == off
    chosen = view.plan("restore")
    assert chosen.has("programs", "fastfetch") and not chosen.has("brew", "brew:fastfetch")


def test_reset_goes_back_to_the_defaults(window):
    from PySide6.QtCore import Qt

    from distrohopper.core.model import Default, Inventory, Item, Plan, Section
    from distrohopper.gui.widgets.selection import SelectionView

    on, off = Qt.CheckState.Checked, Qt.CheckState.Unchecked
    docs = Section("docs", "Docs", "", items=[Item("a", "A"), Item("b", "B", None, Default.OFF)])
    memory = Plan("export")
    memory.select("docs", "a", False)
    memory.select("docs", "b", True)
    view = SelectionView()
    view.add_section(docs, Plan.from_inventory(Inventory("export", sections=[docs]), memory))
    a, b = view.nodes[("docs", "a")], view.nodes[("docs", "b")]
    assert a.checkState(0) == off and b.checkState(0) == on
    forgotten = []
    view.reset.connect(lambda: forgotten.append(True))
    view.reset_choices()
    assert a.checkState(0) == on and b.checkState(0) == off and forgotten == [True]


def test_files_are_shown_in_their_folders(window):
    from PySide6.QtCore import Qt

    from distrohopper.core.model import PATH, Default, Inventory, Item, Plan, Section
    from distrohopper.gui.widgets.selection import ROLE, SelectionView

    on, off = Qt.CheckState.Checked, Qt.CheckState.Unchecked
    paths = [
        "/etc/fonts/conf.d/10-a.conf",
        "/etc/fonts/conf.d/31-b.conf",
        "/etc/modprobe.d/x.conf",
        "/etc/modprobe.d/y.conf",
        "/etc/X11/xorg.conf.d/00-keyboard.conf",
    ]
    items = [Item("service:foo", "Turn on foo")]
    items += [Item(f"etc:{p}", f"{p} (new file)", None, Default.ON, "", {PATH: p}) for p in paths]
    items.append(Item("etcinfo:/etc/shadow", "/etc/shadow: not saved", None, Default.INFO, "", {PATH: "/etc/shadow"}))
    system = Section("system", "System settings", "", items=items)
    view = SelectionView()
    view.add_section(system, Plan.from_inventory(Inventory("restore", sections=[system])))
    top = view.sections["system"][1]
    folders = {g.data(0, ROLE)[2]: g for g in view.groups}
    assert set(folders) == {"/etc", "/etc/fonts/conf.d", "/etc/modprobe.d"}  # a folder with one file is no folder
    assert folders["/etc/fonts/conf.d"].parent() is folders["/etc"]
    assert folders["/etc/fonts/conf.d"].text(0).startswith("fonts/conf.d/")
    keyboard = view.nodes[("system", "etc:/etc/X11/xorg.conf.d/00-keyboard.conf")]
    assert keyboard.parent() is folders["/etc"] and keyboard.text(0) == "X11/xorg.conf.d/00-keyboard.conf (new file)"
    assert top.child(0).text(0) == "Turn on foo" and top.child(1) is folders["/etc"]
    assert top.checkState(0) == on  # the row to do by hand does not take the tick away from the section

    folders["/etc/fonts/conf.d"].setCheckState(0, off)  # the whole folder at once
    assert view.nodes[("system", "etc:/etc/fonts/conf.d/10-a.conf")].checkState(0) == off
    assert folders["/etc"].checkState(0) == Qt.CheckState.PartiallyChecked
    chosen = view.plan("restore")
    assert not chosen.has("system", "etc:/etc/fonts/conf.d/31-b.conf") and chosen.has(
        "system", "etc:/etc/modprobe.d/x.conf"
    )
    assert view.selected()[0] == 4

    view.tree.setCurrentItem(folders["/etc/modprobe.d"])
    assert view.inspector.title.text() == "/etc/modprobe.d/"

    view.search.setText("modprobe")  # a folder found shows all of its files
    assert not view.nodes[("system", "etc:/etc/modprobe.d/y.conf")].isHidden()
    assert folders["/etc/fonts/conf.d"].isHidden() and not folders["/etc"].isHidden()
    view.search.setText("")

    view.apply(Plan.from_inventory(Inventory("restore", sections=[system])))
    assert folders["/etc"].checkState(0) == on


def test_reset_button_forgets_the_remembered_choices(window):
    from distrohopper.core.model import Plan

    chosen = Plan("restore")
    chosen.select("docs", "a", False)
    other = Plan("export")
    other.select("docs", "a", False)
    window.state.choices.save("restore", chosen)
    window.state.choices.save("export", other)
    window.pages["restore"].selection.reset_choices()
    assert window.state.choices.load("restore") is None
    assert window.state.choices.load("export") is not None
    window.pages["backup"].selection.reset_choices()
    assert window.state.choices.load("export") is None


def test_choices_are_remembered_when_leaving_the_step_backwards(window):
    from distrohopper.core.model import Default, Inventory, Item, Section

    for name, kind, step, back_to in (
        ("backup", "export", "content", "destination"),
        ("restore", "restore", "choose", "source"),
    ):
        page = window.pages[name]
        docs = Section("docs", "Docs", "", items=[Item("a", "A"), Item("b", "B", None, Default.OFF)])
        page.selection.clear()
        page.selection.add_section(docs)
        page.inventory = Inventory(kind, sections=[docs])
        page.step = step
        page.selection.nodes[("docs", "b")].setCheckState(0, page.selection.nodes[("docs", "a")].checkState(0))
        page._show(back_to)
        remembered = window.state.choices.load(kind)
        assert remembered is not None and remembered.has("docs", "a") and remembered.has("docs", "b")


def test_ssh_fields_give_port_and_password(window):
    fields = window.pages["backup"].picker.ssh
    fields.address.setText("ada@nas:/srv/copie")
    fields.port.setValue(2222)
    fields.password.setText("segreta")
    target = fields.target()
    assert (target.host, target.port, target.path) == ("nas", 2222, "/srv/copie")
    assert target.ssh_program and "segreta" not in str(target)
    fields.address.setText("ssh://ada@nas:2200/srv")
    fields.password.clear()
    target = fields.target()
    assert target.port == 2200 and not target.ssh_program  # the port written in the address wins


def test_password_rules_are_explained_while_typing(window):
    from distrohopper.gui.pages.backup import password_strength

    fields = window.pages["backup"].password
    fields.first.setText("corta")
    assert "8" in fields.problem() and "(now 5)" in fields.checks.text() and not fields.valid()
    fields.first.setText("una frase lunga")
    fields.second.setText("una frase")
    assert fields.problem() and not fields.valid()
    fields.second.setText("una frase lunga")
    assert fields.problem() == "" and fields.valid() and "Strength" in fields.checks.text()
    assert [password_strength(p) for p in ("abc", "abcdefgh", "Abcdefgh1234", "una frase lunga e facile")] == [
        "short",
        "fair",
        "good",
        "strong",
    ]


def test_servers_are_saved_only_after_a_check(window, monkeypatch):
    from distrohopper.gui.pages import servers
    from distrohopper.storage.target import ServerCheck

    results = iter([ServerCheck("ok", rsync=False, sftp=True), ServerCheck("ok", rsync=True, sftp=True)])
    monkeypatch.setattr(servers, "check_server", lambda _runner, _target: next(results))
    window.go("servers")
    page = window.pages["servers"]
    page.name.setText("NAS")
    page.ssh.address.setText("ada@nas:/srv/copie")
    page.ssh.port.setValue(2222)
    assert not page.save_btn.isEnabled()

    page._check()  # no rsync on the server: it cannot be saved
    until(lambda: page.result is not None and page.spin.isHidden())
    assert not page.save_btn.isEnabled() and "rsync" in page.result_text.text()
    page._check()
    until(lambda: page.save_btn.isEnabled())
    page.ssh.port.setValue(2200)  # changed after the check
    assert not page.save_btn.isEnabled()
    page.ssh.port.setValue(2222)
    assert page.save_btn.isEnabled()

    page._save()
    until(lambda: window.state.hosts.all())
    host = window.state.hosts.all()[0]
    assert (host.name, host.address, host.password, host.rsync, host.sftp) == (
        "NAS",
        "ssh://ada@nas:2222/srv/copie",
        False,
        True,
        True,
    )
    fields = window.pages["backup"].picker.ssh
    until(lambda: fields.saved.count() == 2)
    assert not fields.saved_row.isHidden()
    fields.submitted.disconnect()  # do not try to reach the server
    fields._use_saved(1)
    assert (fields.address.text(), fields.port.value()) == ("ada@nas:/srv/copie", 2222)
