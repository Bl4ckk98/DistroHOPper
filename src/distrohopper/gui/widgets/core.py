"""Building blocks shared by all pages."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from distrohopper.core import fmt
from distrohopper.core.i18n import _
from distrohopper.gui import icons, theme


def label(text: str = "", role: str = "", wrap: bool = True, selectable: bool = False) -> QLabel:
    lab = QLabel(text)
    lab.setWordWrap(wrap)
    lab.setTextFormat(Qt.TextFormat.PlainText)
    if role:
        lab.setProperty("role", role)
    if selectable:
        lab.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    return lab


def button(text: str, on_click: Callable[[], None] | None = None, role: str = "", icon: str = "") -> QPushButton:
    b = QPushButton(text)
    if role:
        b.setProperty("role", role)
    if icon:
        t = theme.tokens()
        color = t.accent_ink if role == "primary" else t.stop if role == "danger" else t.ink
        b.setIcon(icons.icon(icon, color, 16, disabled_color=t.muted))
        b.setIconSize(QSize(16, 16))
    if on_click:
        b.clicked.connect(lambda _checked=False: on_click())
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    return b


def rule() -> QFrame:
    f = QFrame()
    f.setProperty("role", "rule")
    return f


def panel(role: str = "panel") -> QFrame:
    f = QFrame()
    f.setProperty("role", role)
    return f


class IconLabel(QLabel):
    def __init__(self, name: str, color: str | None = None, size: int = 18):
        super().__init__()
        self.size_px = size
        self.set(name, color)
        self.setFixedSize(size, size)

    def set(self, name: str, color: str | None = None) -> None:
        self.setPixmap(icons.pixmap(name, color or theme.tokens().ink, self.size_px))


STATUS_ICON = {
    "ok": "ok",
    "warning": "warning",
    "error": "error",
    "manual": "todo",
    "info": "info",
    "running": "pending",
    "pending": "pending",
    "skipped": "skipped",
    "cancelled": "skipped",
    "postponed": "schedule",
}


def status_color(status: str) -> str:
    t = theme.tokens()
    return {
        "ok": t.done,
        "warning": t.caution,
        "error": t.stop,
        "manual": t.accent,
        "running": t.accent,
        "cancelled": t.muted,
        "skipped": t.muted,
        "pending": t.rule,
        "postponed": t.muted,
    }.get(status, t.muted)


# ---------------------------------------------------------------- side panel


class SignPanel(QWidget):
    """The side panel, drawn as a guide sign: green field, white inset border."""

    navigate = Signal(str)

    def __init__(self, entries: list[tuple[str, str, str]], footer: list[tuple[str, str, str]]):
        super().__init__()
        self.setObjectName("sidebar")
        self.setFixedWidth(236)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 26, 22, 22)
        lay.setSpacing(2)
        from distrohopper.gui import brand

        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(10)
        logo = QLabel()
        logo.setPixmap(brand.pixmap(34))
        logo.setFixedSize(34, 34)
        logo.setAccessibleName("DistroHOPper")
        head.addWidget(logo)
        name = QLabel("DistroHOPper")
        f = theme.font(19, QFont.Weight.Bold)
        f.setLetterSpacing(QFont.SpacingType.PercentageSpacing, 97)
        name.setFont(f)
        name.setAccessibleName("DistroHOPper")
        head.addWidget(name, 1)
        lay.addLayout(head)
        lay.addSpacing(28)
        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        self.buttons: dict[str, QPushButton] = {}
        for key, text, icon_name in entries:
            lay.addWidget(self._entry(key, text, icon_name))
        lay.addStretch(1)
        for key, text, icon_name in footer:
            lay.addWidget(self._entry(key, text, icon_name))
        lay.addSpacing(14)
        self.host = label("", "")
        self.host.setFont(theme.font(13, QFont.Weight.DemiBold))
        self.distro = label("", "caption")
        lay.addWidget(self.host)
        lay.addWidget(self.distro)

    def _entry(self, key: str, text: str, icon_name: str) -> QPushButton:
        t = theme.tokens()
        b = QPushButton(text)
        b.setCheckable(True)
        b.setIcon(icons.icon(icon_name, t.sign_ink, 18, checked_color=t.sign))
        b.setIconSize(QSize(18, 18))
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        b.clicked.connect(lambda _c=False, k=key: self.navigate.emit(k))
        self.group.addButton(b)
        self.buttons[key] = b
        return b

    def select(self, key: str) -> None:
        if key in self.buttons:
            self.buttons[key].setChecked(True)

    def set_identity(self, host: str, distro: str) -> None:
        self.host.setText(host)
        self.distro.setText(distro)

    def paintEvent(self, _event) -> None:
        t = theme.tokens()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), QColor(t.sign))
        pen = QPen(QColor(t.sign_ink))
        pen.setWidthF(2.0)
        p.setPen(pen)
        p.drawRoundedRect(QRectF(self.rect()).adjusted(9, 9, -9, -9), 12, 12)
        p.end()


# ---------------------------------------------------------------- page header


class PageHeader(QWidget):
    def __init__(self, title: str, subtitle: str = ""):
        super().__init__()
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(12)
        col = QVBoxLayout()
        col.setSpacing(4)
        self.title = label(title, "title", wrap=False)
        self.subtitle = label(subtitle, "muted")
        self.subtitle.setVisible(bool(subtitle))
        self.subtitle.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        col.addWidget(self.title)
        col.addWidget(self.subtitle)
        lay.addLayout(col, 1)
        self.actions = QHBoxLayout()
        self.actions.setSpacing(8)
        lay.addLayout(self.actions)

    def set(self, title: str, subtitle: str = "") -> None:
        self.title.setText(title)
        self.subtitle.setText(subtitle)
        self.subtitle.setVisible(bool(subtitle))

    def add_action(self, widget: QWidget) -> QWidget:
        self.actions.addWidget(widget, 0, Qt.AlignmentFlag.AlignTop)
        return widget


class Page(QWidget):
    """A page with a header, a body and a bar of buttons at the bottom."""

    def __init__(self, title: str, subtitle: str = ""):
        super().__init__()
        self.outer = QVBoxLayout(self)
        self.outer.setContentsMargins(32, 28, 32, 22)
        self.outer.setSpacing(18)
        self.header = PageHeader(title, subtitle)
        self.outer.addWidget(self.header)
        self.body = QVBoxLayout()
        self.body.setSpacing(14)
        self.outer.addLayout(self.body, 1)
        self.bar = QHBoxLayout()
        self.bar.setSpacing(8)
        self.outer.addLayout(self.bar)

    def entered(self) -> None:
        """Called each time the page is shown."""


class AdaptiveSplit(QSplitter):
    """Keep lists and details usable when the window is narrow."""

    def __init__(self):
        super().__init__(Qt.Orientation.Horizontal)
        self.setChildrenCollapsible(False)

    def add_detail(self, detail: QWidget) -> QScrollArea:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setMinimumSize(250, 140)
        scroll.setWidget(detail)
        self.addWidget(scroll)
        self.setStretchFactor(0, 3)
        self.setStretchFactor(1, 2)
        return scroll

    def resizeEvent(self, event) -> None:
        orientation = Qt.Orientation.Vertical if self.width() < 780 else Qt.Orientation.Horizontal
        if self.orientation() != orientation:
            self.setOrientation(orientation)
            self.setSizes([160, 320] if orientation == Qt.Orientation.Vertical else [440, 400])
        super().resizeEvent(event)


# ---------------------------------------------------------------- banners


class Banner(QFrame):
    def __init__(self, kind: str = "info", text: str = ""):
        super().__init__()
        self.kind = kind
        self.setProperty("role", f"banner-{kind}")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 10, 14, 10)
        lay.setSpacing(10)
        self.icon = IconLabel("info", size=18)
        lay.addWidget(self.icon, 0, Qt.AlignmentFlag.AlignTop)
        self.text = label(text)
        lay.addWidget(self.text, 1)
        self.set(kind, text)

    def set(self, kind: str, text: str) -> None:
        t = theme.tokens()
        self.kind = kind
        self.setProperty("role", f"banner-{kind}")
        color = {"info": t.accent, "caution": t.caution, "stop": t.stop}[kind]
        self.icon.set({"info": "info", "caution": "warning", "stop": "error"}[kind], color)
        self.text.setText(text)
        theme.repolish(self)
        self.setVisible(bool(text))


# ---------------------------------------------------------------- route stepper


class Route(QWidget):
    """The steps of a guided flow, drawn as stops on a line."""

    def __init__(self, steps: list[str]):
        super().__init__()
        self.steps = steps
        self.current = 0
        self.setMinimumHeight(54)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setAccessibleName(_("Steps"))

    def set_current(self, index: int) -> None:
        self.current = index
        self.setAccessibleDescription(
            _("Step {n} of {total}: {name}").format(n=index + 1, total=len(self.steps), name=self.steps[index])
        )
        self.update()

    def sizeHint(self) -> QSize:
        return QSize(560, 54)

    def paintEvent(self, _event) -> None:
        t = theme.tokens()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        n = len(self.steps)
        if n == 0:
            return
        margin = 10
        width = self.width() - 2 * margin
        gap = width / max(1, n - 1) if n > 1 else 0
        y = 14
        xs = [margin + i * gap for i in range(n)] if n > 1 else [self.width() / 2]
        pen = QPen(QColor(t.rule))
        pen.setWidthF(3)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        p.drawLine(int(xs[0]), y, int(xs[-1]), y)
        if self.current > 0:
            pen.setColor(QColor(t.accent))
            p.setPen(pen)
            p.drawLine(int(xs[0]), y, int(xs[self.current]), y)
        for i, x in enumerate(xs):
            r = 7 if i == self.current else 6
            if i < self.current:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(t.accent))
                p.drawEllipse(QRectF(x - r, y - r, 2 * r, 2 * r))
                p.drawPixmap(int(x - 6), int(y - 6), icons.pixmap("check", t.accent_ink, 12))
            elif i == self.current:
                ring = QPen(QColor(t.accent))
                ring.setWidthF(3)
                p.setPen(ring)
                p.setBrush(QColor(t.paper))
                p.drawEllipse(QRectF(x - r, y - r, 2 * r, 2 * r))
            else:
                ring = QPen(QColor(t.rule))
                ring.setWidthF(2)
                p.setPen(ring)
                p.setBrush(QColor(t.canvas))
                p.drawEllipse(QRectF(x - r, y - r, 2 * r, 2 * r))
            f = theme.font(12, QFont.Weight.DemiBold if i == self.current else QFont.Weight.Normal)
            p.setFont(f)
            p.setPen(QColor(t.ink if i <= self.current else t.muted))
            text = self.steps[i]
            w = p.fontMetrics().horizontalAdvance(text)
            tx = min(max(x - w / 2, 0), self.width() - w)
            p.drawText(int(tx), y + 30, text)
        p.end()


# ---------------------------------------------------------------- capacity


class CapacityBar(QWidget):
    """How much the selection needs, against the free space."""

    def __init__(self):
        super().__init__()
        self.need = 0
        self.free: int | None = None
        self.label_text = ""
        self.setMinimumHeight(40)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def set(self, need: int, free: int | None, what_free: str) -> None:
        self.need, self.free = need, free
        if free is None:
            self.label_text = _("{need} selected").format(need=fmt.size(need) or "0 B")
        elif need > free:
            self.label_text = _(
                "{need} selected, only {free} free {where}: leave something out or choose another disk"
            ).format(need=fmt.size(need), free=fmt.size(free), where=what_free)
        else:
            self.label_text = _("{need} selected, {free} free {where}").format(
                need=fmt.size(need) or "0 B", free=fmt.size(free), where=what_free
            )
        self.setAccessibleDescription(self.label_text)
        self.update()

    @property
    def overflow(self) -> bool:
        return self.free is not None and self.need > self.free

    def paintEvent(self, _event) -> None:
        t = theme.tokens()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setFont(theme.font(13))
        p.setPen(QColor(t.stop if self.overflow else t.ink))
        p.drawText(0, 15, self.label_text)
        bar = QRectF(0, 26, self.width(), 8)
        path = QPainterPath()
        path.addRoundedRect(bar, 4, 4)
        p.fillPath(path, QColor(t.rule))
        if self.free is not None and self.free > 0:
            share = min(1.0, self.need / self.free)
            fill = QRectF(0, 26, max(6.0, self.width() * share) if self.need else 0, 8)
            fp = QPainterPath()
            fp.addRoundedRect(fill, 4, 4)
            p.fillPath(fp, QColor(t.stop if self.overflow else t.accent))
        p.end()


# ---------------------------------------------------------------- facts


class Facts(QWidget):
    """A two-column list of labels and values."""

    def __init__(self):
        super().__init__()
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setHorizontalSpacing(18)
        self.grid.setVerticalSpacing(8)
        self.grid.setColumnStretch(1, 1)
        self.rows = 0

    def clear(self) -> None:
        while self.grid.count():
            item = self.grid.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        self.rows = 0

    def add(self, name: str, value: str, mono: bool = False) -> None:
        self.grid.addWidget(label(name, "muted", wrap=False), self.rows, 0, Qt.AlignmentFlag.AlignTop)
        v = label(value, "mono" if mono else "", selectable=True)
        self.grid.addWidget(v, self.rows, 1)
        self.rows += 1


class Spinner(QWidget):
    """A small turning arc, for waiting states that answer the user's action."""

    def __init__(self, size: int = 18):
        super().__init__()
        self.setFixedSize(size, size)
        self.angle = 0
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.setInterval(40)

    def _tick(self) -> None:
        self.angle = (self.angle + 12) % 360
        self.update()

    def start(self) -> None:
        self.timer.start()
        self.show()

    def stop(self) -> None:
        self.timer.stop()
        self.hide()

    def paintEvent(self, _event) -> None:
        t = theme.tokens()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        pen = QPen(QColor(t.rule))
        pen.setWidthF(2.2)
        p.setPen(pen)
        r = QRectF(2, 2, self.width() - 4, self.height() - 4)
        p.drawEllipse(r)
        pen.setColor(QColor(t.accent))
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        p.drawArc(r, -self.angle * 16, 100 * 16)
        p.end()


class EmptyState(QWidget):
    def __init__(self, icon_name: str, title: str, text: str, action: QPushButton | None = None):
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 40, 0, 40)
        lay.setSpacing(8)
        lay.addStretch(1)
        ic = IconLabel(icon_name, theme.tokens().muted, 32)
        lay.addWidget(ic, 0, Qt.AlignmentFlag.AlignHCenter)
        t = label(title, "section")
        t.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        lay.addWidget(t)
        d = label(text, "muted")
        d.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        d.setMaximumWidth(460)
        lay.addWidget(d, 0, Qt.AlignmentFlag.AlignHCenter)
        if action is not None:
            lay.addSpacing(8)
            lay.addWidget(action, 0, Qt.AlignmentFlag.AlignHCenter)
        lay.addStretch(1)
