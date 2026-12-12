"""The main window."""

from __future__ import annotations

import os
import shlex
import sys
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QCloseEvent, QGuiApplication, QIcon, QKeySequence, QShortcut
from PySide6.QtWidgets import QApplication, QHBoxLayout, QInputDialog, QLineEdit, QMessageBox, QStackedWidget, QWidget

from migrazione import APP_ID, APP_NAME
from migrazione.core import i18n
from migrazione.core.files import write_atomic
from migrazione.core.i18n import _
from migrazione.core.paths import AppPaths
from migrazione.core.settings import Settings
from migrazione.gui import icons, theme
from migrazione.gui.state import AppState
from migrazione.gui.widgets.core import SignPanel


class MainWindow(QWidget):
    def __init__(self, state: AppState):
        super().__init__()
        from migrazione.gui.pages.backup import BackupPage
        from migrazione.gui.pages.history import HistoryPage
        from migrazione.gui.pages.overview import OverviewPage
        from migrazione.gui.pages.restore import RestorePage
        from migrazione.gui.pages.schedule import SchedulePage
        from migrazione.gui.pages.settings import SettingsPage
        from migrazione.gui.pages.transfer import TransferPage

        self.state = state
        self._closing = False
        self.setWindowTitle(APP_NAME)
        self.setWindowIcon(QIcon.fromTheme("drive-harddisk", icons.icon("backup", theme.tokens().sign, 64)))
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
            "history": HistoryPage(state, self.go),
            "settings": SettingsPage(state, self.go),
        }
        for page in self.pages.values():
            self.stack.addWidget(page)
        for i, key in enumerate(["overview", "backup", "restore", "transfer", "schedule", "history"], 1):
            QShortcut(QKeySequence(f"Ctrl+{i}"), self, activated=lambda k=key: self.go(k))
        state.system_ready.connect(self._identity)
        self.go("overview")
        state.detect()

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


def askpass(prompt: str) -> int:
    """Password prompt for ``sudo -A`` (used when building AUR packages)."""
    app = QApplication(sys.argv[:1])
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
    app.setApplicationName(APP_NAME)
    app.setOrganizationName(APP_ID)
    state = AppState()
    i18n.setup(state.settings.language or None)
    theme.load_fonts()
    theme.apply(app, state.settings.theme)
    configure_askpass(state)
    window = MainWindow(state)
    window.show()
    return app.exec()


def configure_askpass(state: AppState) -> None:
    command = [sys.executable] if getattr(sys, "frozen", False) else [sys.executable, "-m", "migrazione"]
    launcher = state.paths.bin / "askpass"
    source = str(Path(__file__).resolve().parents[2])
    script = "#!/bin/sh\n" + f"export PYTHONPATH={shlex.quote(source)}\n"
    script += f'exec {shlex.join(command)} --askpass "$@"\n'
    write_atomic(launcher, script, mode=0o700)
    os.environ["SUDO_ASKPASS"] = str(launcher)


def reload_settings(state: AppState) -> Settings:
    state.settings = Settings.load(state.paths)
    return state.settings
