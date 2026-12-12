"""List rows with a hierarchy: a title, secondary lines, and a path in monospace."""

from __future__ import annotations

from PySide6.QtCore import QModelIndex, QRect, QSize, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics, QIcon, QPainter, QPainterPath
from PySide6.QtWidgets import QListWidget, QListWidgetItem, QStyle, QStyledItemDelegate, QStyleOptionViewItem

from distrohopper.gui import theme

TITLE = Qt.ItemDataRole.UserRole + 10
LINES = Qt.ItemDataRole.UserRole + 11  # list of (text, role): role is "muted", "mono", "caution" or "stop"

_PAD_X, _PAD_Y, _ICON, _GAP = 12, 10, 22, 12


class RichDelegate(QStyledItemDelegate):
    def _fonts(self) -> tuple[QFont, QFont, QFont]:
        return theme.font(13, QFont.Weight.DemiBold), theme.font(12), theme.font(12, mono=True)

    def sizeHint(self, option: QStyleOptionViewItem, index: QModelIndex) -> QSize:
        title = index.data(TITLE)
        if title is None:
            return super().sizeHint(option, index)
        f_title, f_line, f_mono = self._fonts()
        h = QFontMetrics(f_title).height()
        for _text, role in index.data(LINES) or []:
            h += 3 + QFontMetrics(f_mono if role == "mono" else f_line).height()
        return QSize(option.rect.width(), h + 2 * _PAD_Y)

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index: QModelIndex) -> None:
        title = index.data(TITLE)
        if title is None:
            super().paint(painter, option, index)
            return
        t = theme.tokens()
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = option.rect.adjusted(2, 1, -2, -1)
        enabled = bool(index.flags() & Qt.ItemFlag.ItemIsEnabled)
        if option.state & QStyle.StateFlag.State_Selected:
            path = QPainterPath()
            path.addRoundedRect(rect, 6, 6)
            painter.fillPath(path, QColor(t.accent_soft))
            bar = QRect(rect.left(), rect.top() + 6, 3, rect.height() - 12)
            painter.fillRect(bar, QColor(t.accent))
        elif option.state & QStyle.StateFlag.State_MouseOver and enabled:
            path = QPainterPath()
            path.addRoundedRect(rect, 6, 6)
            painter.fillPath(path, QColor(t.raised))
        icon = index.data(Qt.ItemDataRole.DecorationRole)
        x = rect.left() + _PAD_X
        if isinstance(icon, QIcon) and not icon.isNull():
            icon.paint(
                painter,
                QRect(x, rect.top() + _PAD_Y, _ICON, _ICON),
                mode=QIcon.Mode.Normal if enabled else QIcon.Mode.Disabled,
            )
            x += _ICON + _GAP
        width = rect.right() - x - _PAD_X
        f_title, f_line, f_mono = self._fonts()
        y = rect.top() + _PAD_Y
        painter.setFont(f_title)
        painter.setPen(QColor(t.ink if enabled else t.muted))
        fm = QFontMetrics(f_title)
        painter.drawText(
            QRect(x, y, width, fm.height()),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            fm.elidedText(title, Qt.TextElideMode.ElideRight, width),
        )
        y += fm.height()
        colors = {"muted": t.muted, "mono": t.muted, "caution": t.caution, "stop": t.stop}
        for text, role in index.data(LINES) or []:
            f = f_mono if role == "mono" else f_line
            fm = QFontMetrics(f)
            y += 3
            painter.setFont(f)
            painter.setPen(QColor(colors.get(role, t.muted)))
            elide = Qt.TextElideMode.ElideMiddle if role == "mono" else Qt.TextElideMode.ElideRight
            painter.drawText(
                QRect(x, y, width, fm.height()),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                fm.elidedText(text, elide, width),
            )
            y += fm.height()
        painter.restore()


def rich_list(name: str) -> QListWidget:
    lst = QListWidget()
    lst.setItemDelegate(RichDelegate(lst))
    lst.setMouseTracking(True)
    lst.setAccessibleName(name)
    lst.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
    lst.setSpacing(1)
    return lst


def rich_item(icon: QIcon | None, title: str, lines: list[tuple[str, str]]) -> QListWidgetItem:
    item = QListWidgetItem(title)
    if icon is not None:
        item.setIcon(icon)
    item.setData(TITLE, title)
    item.setData(LINES, lines)
    item.setToolTip("\n".join([title, *(text for text, _r in lines)]))
    return item
