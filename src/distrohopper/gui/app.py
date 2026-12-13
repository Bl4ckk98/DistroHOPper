"""The main window."""

from __future__ import annotations

import os
import shlex
import sys
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, Qt, QTimer
from PySide6.QtGui import QCloseEvent, QGuiApplication, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractScrollArea,
    QAbstractSpinBox,
    QApplication,
    QComboBox,
    QHBoxLayout,
    QInputDialog,
    QLineEdit,
    QMessageBox,
    QStackedWidget,
    QWidget,
)

from distrohopper import APP_ID, APP_NAME
from distrohopper.core import frozen, i18n
from distrohopper.core.files import write_atomic
from distrohopper.core.i18n import _
from distrohopper.core.paths import AppPaths
from distrohopper.core.settings import Settings
from distrohopper.gui import brand, theme
from distrohopper.gui.state import AppState
from distrohopper.gui.widgets.core import SignPanel


class MainWindow(QWidget):
    def __init__(self, state: AppState):
        super().__init__()
        from distrohopper.gui.pages.backup import BackupPage
        from distrohopper.gui.pages.history import HistoryPage
        from distrohopper.gui.pages.overview import OverviewPage
        from distrohopper.gui.pages.restore import RestorePage
        from distrohopper.gui.pages.schedule import SchedulePage
        from distrohopper.gui.pages.servers import ServersPage
        from distrohopper.gui.pages.settings import SettingsPage
        from distrohopper.gui.pages.transfer import TransferPage

        self.state = state
        self._closing = False
        self.setWindowTitle(APP_NAME)
        self.setWindowIcon(brand.app_icon())
        self.resize(1180, 780)
        self.setMinimumSize(900, 600)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        entries = [
            ("overview", _("Overview"), "overview"),
            ("backup", _("Back up"), "backup"),
            ("restore", _("Restore"), "restore"),
            ("transfer", _("Transfer"), "transfer"),
            ("schedule", _("Schedule"), "schedule"),
            ("servers", _("Servers"), "server"),
            ("history", _("History"), "history"),
        ]
        self.side = SignPanel(entries, [("settings", _("Settings"), "settings")])
        self.side.navigate.connect(self.go)
        lay.addWidget(self.side)
        self.stack = QStackedWidget()
        lay.addWidget(self.stack, 1)
        self.pages = {
            "overview": OverviewPage(state, self.go),
            "backup": BackupPage(state, self.go),
            "restore": RestorePage(state, self.go),
            "transfer": TransferPage(state, self.go),
            "schedule": SchedulePage(state, self.go),
            "servers": ServersPage(state, self.go),
            "history": HistoryPage(state, self.go),
            "settings": SettingsPage(state, self.go),
        }
        for page in self.pages.values():
            self.stack.addWidget(page)
        for i, key in enumerate(["overview", "backup", "restore", "transfer", "schedule", "servers", "history"], 1):
            QShortcut(QKeySequence(f"Ctrl+{i}"), self, activated=lambda k=key: self.go(k))
        state.system_ready.connect(self._identity)
        self.go("overview")
        if state.system is None:
            state.detect()
        else:
            self._identity()

    def _identity(self) -> None:
        s = self.state.system
        if s:
            self.side.set_identity(s.host, s.distro_name)

    def go(self, key: str, **kwargs) -> None:
        page = self.pages.get(key)
        if page is None:
            return
        if self._closing:
            return
        if kwargs and getattr(page, "busy", lambda: False)():
            return
        self.side.select(key)
        self.stack.setCurrentWidget(page)
        if kwargs and hasattr(page, "start_with"):
            page.start_with(**kwargs)
        page.entered()

    def closeEvent(self, event: QCloseEvent) -> None:
        running = [p for p in self.pages.values() if getattr(p, "busy", lambda: False)()]
        if running and not self._closing:
            answer = QMessageBox.question(
                self,
                APP_NAME,
                _("An operation is running. Closing the window stops it: what is done so far stays. Close anyway?"),
            )
            if answer != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
        self._closing = True
        self.setEnabled(False)
        for page in self.pages.values():
            if hasattr(page, "shutdown"):
                page.shutdown()
        if not self.state.tasks.stop_all():
            event.ignore()
            QTimer.singleShot(300, self.close)
            return
        event.accept()


class InputGuard(QObject):
    """Drop-down lists and number fields change only when the user means it.

    The mouse wheel over a list or a number that does not have the focus
    scrolls the page instead of silently changing a setting, and lists open
    as a plain scrollable list under the field.
    """

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        kind = event.type()
        if kind == QEvent.Type.Polish and isinstance(obj, QComboBox | QAbstractSpinBox):
            obj.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            if isinstance(obj, QComboBox):
                obj.setMaxVisibleItems(12)
        elif kind == QEvent.Type.Wheel and isinstance(obj, QComboBox | QAbstractSpinBox) and not obj.hasFocus():
            area = obj.parentWidget()
            while area is not None and not isinstance(area, QAbstractScrollArea):
                area = area.parentWidget()
            if area is not None:
                bar = area.verticalScrollBar()
                steps = event.angleDelta().y() / 120
                bar.setValue(int(bar.value() - steps * bar.singleStep() * 3))
            return True
        return False


class Shell(QObject):
    """Owns the main window and rebuilds it when the language or the theme changes."""

    def __init__(self, app: QApplication, state: AppState):
        super().__init__()
        self.app = app
        self.state = state
        self.window = MainWindow(state)
        self.pending = False
        state.appearance_changed.connect(self.rebuild)

    def rebuild(self) -> None:
        if self.state.tasks.busy():
            if not self.pending:
                self.pending = True
                QTimer.singleShot(1000, self._retry)
            return
        self.pending = False
        s = self.state.settings
        i18n.setup(s.language or None)
        theme.apply(self.app, s.theme)
        old = self.window
        geometry = old.saveGeometry()
        self.window = MainWindow(self.state)
        self.window.restoreGeometry(geometry)
        self.window.go("settings")
        self.window.show()
        old._closing = True
        for page in old.pages.values():
            if hasattr(page, "shutdown"):
                page.shutdown()
        old.hide()
        old.deleteLater()

    def _retry(self) -> None:
        self.pending = False
        self.rebuild()


def askpass(prompt: str) -> int:
    """Password prompt for ``sudo -A`` (used when building AUR packages)."""
    app = QApplication(sys.argv[:1])
    frozen.drop_qt_paths()
    i18n.setup(Settings.load(AppPaths.from_env()).language or None)
    theme.load_fonts()
    theme.apply(app)
    text, ok = QInputDialog.getText(None, APP_NAME, prompt or _("Administrator password"), QLineEdit.EchoMode.Password)
    if ok:
        print(text)
        return 0
    return 1


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["--askpass"]:
        return askpass(" ".join(argv[1:]))
    QGuiApplication.setDesktopFileName(APP_ID)
    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(sys.argv[:1])
    frozen.drop_qt_paths()
    app.setApplicationName(APP_NAME)
    app.setOrganizationName(APP_ID)
    app.setWindowIcon(brand.app_icon())
    state = AppState()
    i18n.setup(state.settings.language or None)
    theme.load_fonts()
    theme.apply(app, state.settings.theme)
    configure_askpass(state)
    guard = InputGuard(app)
    app.installEventFilter(guard)
    shell = Shell(app, state)
    shell.window.show()
    return app.exec()


def configure_askpass(state: AppState) -> None:
    command = [sys.executable] if getattr(sys, "frozen", False) else [sys.executable, "-m", "distrohopper"]
    launcher = state.paths.bin / "askpass"
    source = str(Path(__file__).resolve().parents[2])
    script = "#!/bin/sh\n" + f"export PYTHONPATH={shlex.quote(source)}\n"
    script += f'exec {shlex.join(command)} --askpass "$@"\n'
    write_atomic(launcher, script, mode=0o700)
    os.environ["SUDO_ASKPASS"] = str(launcher)


def reload_settings(state: AppState) -> Settings:
    state.settings = Settings.load(state.paths)
    return state.settings
