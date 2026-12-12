"""The DistroHOPper mark inside the application: window icon, side panel, About."""

from __future__ import annotations

from functools import lru_cache
from importlib import resources

from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

# Below 28 px the inner white border would blur the hop: small sizes drop it.
_SMALL = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">'
    '<rect width="64" height="64" rx="14" fill="#0D6B47"/>'
    '<rect x="8" y="44" width="18" height="7" rx="3.5" fill="#fff"/>'
    '<rect x="38" y="44" width="18" height="7" rx="3.5" fill="#fff"/>'
    '<path d="M17 38C19 7 45 7 47 37" fill="none" stroke="#fff" stroke-width="6" stroke-linecap="round"/>'
    '<path d="M40.5 31 47 38 52.5 30.5" fill="none" stroke="#fff" stroke-width="6" stroke-linecap="round" '
    'stroke-linejoin="round"/></svg>'
)


def svg_bytes() -> bytes:
    return (resources.files("distrohopper.data") / "distrohopper.svg").read_bytes()


@lru_cache(maxsize=32)
def pixmap(size: int, ratio: float = 2.0) -> QPixmap:
    data = _SMALL.encode() if size < 28 else svg_bytes()
    renderer = QSvgRenderer(QByteArray(data))
    pm = QPixmap(int(size * ratio), int(size * ratio))
    pm.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pm)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    renderer.render(painter, QRectF(0, 0, size * ratio, size * ratio))
    painter.end()
    pm.setDevicePixelRatio(ratio)
    return pm


def app_icon() -> QIcon:
    icon = QIcon()
    for size in (16, 22, 24, 32, 48, 64, 128, 256):
        icon.addPixmap(pixmap(size, 1.0))
    return icon
