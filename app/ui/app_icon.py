"""
V2 (Revi): the app's icon, a white open book on a blue rounded square. `draw()` paints it for one size (the small
sizes with fewer details); `tools/make_icon.py` keeps every size in one file, `revi.ico` beside this module, which the
window, the tray, the shortcuts and the installer (round 4, part 2) all use.
"""
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QImage, QImageReader, QPainter, QPainterPath, QPen, QPixmap

from app.ui.theme import theme

ICO_PATH = Path(__file__).resolve().parent / "revi.ico"
SIZES = (16, 20, 24, 32, 40, 48, 64, 128, 256)
UNITS = 64   # the drawing's own grid: every size is this grid, scaled
_from_file: dict[int, QImage] = {}


def _page(half_gap: float, side: int) -> QPainterPath:
    """One page of the open book (`side` -1 the left one, 1 the right one): its top and bottom edges dip towards the
    spine, as an open book's pages do."""
    def x(offset: float) -> float:
        return UNITS / 2 + side * offset

    path = QPainterPath(QPointF(x(half_gap), 23))
    path.quadTo(QPointF(x(10), 17.5), QPointF(x(19), 17.5))
    path.lineTo(QPointF(x(19), 43))
    path.quadTo(QPointF(x(10), 43), QPointF(x(half_gap), 48))
    path.closeSubpath()
    return path


def draw(size: int) -> QImage:
    """The icon at `size` pixels: the blue square, the two white pages, and from 48 pixels on a few lines of text."""
    image = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.scale(size / UNITS, size / UNITS)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(theme.color("brand"))
    painter.drawRoundedRect(QRectF(2, 2, 60, 60), 14, 14)
    # The gap between the pages stays at least about half a pixel wide at the small sizes.
    half_gap = max(1.0, 0.55 * UNITS / size)
    painter.setBrush(theme.color("brand-text"))
    for side in (-1, 1):
        painter.drawPath(_page(half_gap, side))
    if size >= 48:
        lines = QColor(theme.color("brand"))
        lines.setAlphaF(0.45)
        pen = QPen(lines, 1.7)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        for side in (-1, 1):
            for top in (25.5, 30.5, 35.5):
                # Each line follows its page's top edge (lower towards the spine).
                painter.drawLine(QPointF(UNITS / 2 + side * 15.5, top - 1.6), QPointF(UNITS / 2 + side * 5, top))
    painter.end()
    return image


def image(size: int) -> QImage:
    """The icon at one of `SIZES`, as revi.ico holds it (drawn now if the file is missing or lacks that size)."""
    if not _from_file and ICO_PATH.exists():
        reader = QImageReader(str(ICO_PATH))
        for _number in range(max(1, reader.imageCount())):
            found = reader.read()
            if not found.isNull():
                _from_file[found.width()] = found
            if not reader.jumpToNextImage():
                break
    found = _from_file.get(size)
    return found.copy() if found is not None else draw(size)


def icon() -> QIcon:
    """The app's icon with every size, for the window (Windows picks the size of the taskbar, Alt+Tab…)."""
    made = QIcon()
    for size in SIZES:
        made.addPixmap(QPixmap.fromImage(image(size)))
    return made
