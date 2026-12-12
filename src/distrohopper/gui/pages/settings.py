"""Settings: language, appearance, restic, exclusions, about."""

from __future__ import annotations

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from distrohopper import APP_NAME, TAGLINE, __version__
from distrohopper.core.i18n import _, available_languages
from distrohopper.gui.state import AppState
from distrohopper.gui.widgets.core import Page, button, label, panel

LANGUAGE_NAMES = {"en": "English", "it": "Italiano", "de": "Deutsch", "fr": "Français", "es": "Español"}


class SettingsPage(Page):
    def __init__(self, state: AppState, go):
        super().__init__(_("Settings"), _("How the program looks and works. Changes are saved at once."))
        self.state = state
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        inner = QWidget()
        lay = QVBoxLayout(inner)
        lay.setContentsMargins(0, 0, 8, 0)
        lay.setSpacing(16)
        scroll.setWidget(inner)
        self.body.addWidget(scroll, 1)
        s = state.settings

        general = self._section(lay, _("General"))
        form = QFormLayout()
        form.setVerticalSpacing(10)
        self.language = QComboBox()
        self.language.addItem(_("Same as the system"), "")
        for code in available_languages():
            self.language.addItem(LANGUAGE_NAMES.get(code, code), code)
        self.language.setCurrentIndex(max(0, self.language.findData(s.language)))
        self.language.currentIndexChanged.connect(self._save)
        form.addRow(_("Language"), self.language)
        self.theme = QComboBox()
        for value, text in (("system", _("Same as the system")), ("light", _("Light")), ("dark", _("Dark"))):
            self.theme.addItem(text, value)
        self.theme.setCurrentIndex(max(0, self.theme.findData(s.theme)))
        self.theme.currentIndexChanged.connect(self._save)
        form.addRow(_("Appearance"), self.theme)
        self.notify = QCheckBox(_("Show a notification when a scheduled copy ends"))
        self.notify.setChecked(s.notifications)
        self.notify.toggled.connect(self._save)
        form.addRow("", self.notify)
        self.keep_logs = QSpinBox()
        self.keep_logs.setRange(7, 3650)
        self.keep_logs.setSuffix(" " + _("days"))
        self.keep_logs.setValue(s.keep_logs_days)
        self.keep_logs.valueChanged.connect(self._save)
        form.addRow(_("Keep history and logs for"), self.keep_logs)
        general.addLayout(form)
        self.restart_note = label("", "caption")
        general.addWidget(self.restart_note)

        restic = self._section(lay, _("Encrypted repositories (restic)"))
        self.restic_state = label("", "")
        restic.addWidget(self.restic_state)
        row = QHBoxLayout()
        self.restic_btn = button(_("Download restic"), self._download, icon="restore")
        row.addWidget(self.restic_btn)
        row.addStretch(1)
        restic.addLayout(row)
        restic.addWidget(
            label(
                _(
                    "restic is the program that keeps encrypted repositories with versions. Your distribution's "
                    "package is used when installed; otherwise the official build is downloaded once and checked "
                    "against its published checksum."
                ),
                "caption",
            )
        )

        excl = self._section(lay, _("Never copy"))
        excl.addWidget(
            label(
                _(
                    "One pattern per line, relative to the home. '/Videos/Raw/' is that folder; 'node_modules/' is any "
                    "folder with that name; '*.iso' any file ending in .iso."
                ),
                "caption",
            )
        )
        self.excludes = QPlainTextEdit("\n".join(s.extra_excludes))
        self.excludes.setFixedHeight(120)
        self.excludes.textChanged.connect(self._save)
        excl.addWidget(self.excludes)

        kb = self._section(lay, _("Knowledge base"))
        kb.addWidget(
            label(
                _(
                    "The tables that translate package names between distributions, the apps with profiles in several "
                    "places and the exclusions are plain files. Add your own in this folder: they are read after the "
                    "built-in ones."
                ),
                "caption",
            )
        )
        row = QHBoxLayout()
        row.addWidget(label(str(state.paths.user_knowledge), "mono", selectable=True), 1)
        row.addWidget(button(_("Open the folder"), self._open_kb, icon="folder"))
        kb.addLayout(row)

        menu = self._section(lay, _("Applications menu"))
        menu.addWidget(
            label(
                _(
                    "Adds DistroHOPper to the menu of your desktop, for your user only. The entry starts this copy of "
                    "the program, also when it is the portable executable."
                ),
                "caption",
            )
        )
        row = QHBoxLayout()
        self.menu_state = label("", "")
        row.addWidget(self.menu_state, 1)
        self.menu_btn = button("", self._toggle_menu, icon="plus")
        row.addWidget(self.menu_btn)
        menu.addLayout(row)
        self._menu_state()

        about = self._section(lay, _("About"))
        head = QHBoxLayout()
        head.setSpacing(14)
        from distrohopper.gui import brand

        logo = QLabel()
        logo.setPixmap(brand.pixmap(56))
        logo.setFixedSize(56, 56)
        head.addWidget(logo, 0, Qt.AlignmentFlag.AlignTop)
        col = QVBoxLayout()
        col.setSpacing(4)
        col.addWidget(label(f"{APP_NAME} {__version__}", "section"))
        col.addWidget(label(_(TAGLINE), "muted"))
        head.addLayout(col, 1)
        about.addLayout(head)
        about.addWidget(
            label(
                _(
                    "Overpass and Overpass Mono typefaces by Delve Withrington and Red Hat, under the SIL Open Font License."
                ),
                "caption",
            )
        )
        lay.addStretch(1)
        state.system_ready.connect(self._restic_state)

    def _menu_state(self) -> None:
        from distrohopper.engine import desktop_entry

        on = desktop_entry.installed()
        self.menu_state.setText(_("In the applications menu.") if on else _("Not in the applications menu."))
        self.menu_btn.setText(_("Remove from the menu") if on else _("Add to the menu"))

    def _toggle_menu(self) -> None:
        from distrohopper.engine import desktop_entry

        try:
            if desktop_entry.installed():
                desktop_entry.uninstall()
            else:
                desktop_entry.install()
        except OSError as exc:
            self.menu_state.setText(_("The menu entry could not be written: {error}").format(error=exc))
            return
        self._menu_state()

    def _section(self, parent: QVBoxLayout, title: str) -> QVBoxLayout:
        box = panel()
        lay = QVBoxLayout(box)
        lay.setContentsMargins(20, 16, 20, 16)
        lay.setSpacing(10)
        lay.addWidget(label(title, "section"))
        parent.addWidget(box)
        return lay

    def entered(self) -> None:
        self._restic_state()

    def _restic_state(self) -> None:
        path = self.state.restic
        self.restic_state.setText(_("Ready: {path}").format(path=path) if path else _("Not installed."))
        self.restic_btn.setVisible(not path)

    def _save(self) -> None:
        s = self.state.settings
        old_lang, old_theme = s.language, s.theme
        s.language = self.language.currentData()
        s.theme = self.theme.currentData()
        s.notifications = self.notify.isChecked()
        s.keep_logs_days = self.keep_logs.value()
        s.extra_excludes = [line.strip() for line in self.excludes.toPlainText().splitlines() if line.strip()]
        s.save(self.state.paths)
        if s.theme != old_theme or s.language != old_lang:
            if self.state.tasks.busy():
                self.restart_note.setText(_("The change is applied when the operation in progress ends."))
            self.state.appearance_changed.emit()

    def _download(self) -> None:
        from distrohopper.storage import restic_bin

        self.restic_btn.setEnabled(False)
        self.restic_state.setText(_("Downloading..."))

        def work(_e):
            return str(restic_bin.download(self.state.paths))

        def done(path: str) -> None:
            self.state.restic = path
            self.restic_btn.setEnabled(True)
            self._restic_state()

        def failed(err: str) -> None:
            self.restic_btn.setEnabled(True)
            self.restic_state.setText(_("The download failed: {error}").format(error=err))

        self.state.tasks.start(work, done, failed)

    def _open_kb(self) -> None:
        self.state.paths.user_knowledge.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.state.paths.user_knowledge)))
